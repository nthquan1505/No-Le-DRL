"""Interactive Web Server & Service for No-Le-DRL (DB-Backed Classification, CreditCalculator M6, Scoring & MMR).

Exposes strictly the real, implemented backend modules backed by `drl_database.db`:
- Embedding: Unified `intfloat/multilingual-e5-small` (`384d` L2-normalized) via `src.embedder`.
- Classification: Dual-Branch Hierarchical 2-Stage kNN + Stage-wise Fusion (`src.classification`),
  computing 3 query vectors (`title`, `title_description`, `title_description_format`) from `drl_database.db`.
- Credit Estimation & Scoring (Module 6): Deterministic rule-based `CreditCalculator`
  (`src.utility.credit_calculator` + `configs/drl_scoring_rules.yaml`), populating `events.min_credit`,
  evaluating recommendation `gain_calc`, and finalizing real credits on completion.
- Recommendation: 4-field `passage:` event embeddings (`title + description + topic + format`)
  from `drl_database.db`, P5 Hard Filter, P6 Multi-Criteria Scoring, and separate P7 MMR Selector.

Usage:
    python3 app.py                 # Starts on http://127.0.0.1:8765
    python3 app.py --port 8080     # Custom port
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

import numpy as np

from configs.model_config import MODEL_DEVICE, MODEL_ID, PROJECT_ROOT
from src.classification.algorithms.algorithm_registry import build_default_registry
from src.classification.data.loaders import load_all_assets
from src.classification.data.validators import validate_loaded_assets
from src.classification.decision.confidence_handler import ConfidenceAndDecisionHandler
from src.classification.embeddings.event_text_builder import (
    CLASSIFICATION_VECTOR_PROFILES,
    build_all_classification_profile_texts,
    normalize_string_list_field,
)
from src.classification.pipeline.classification_pipeline import ClassificationPipeline
from src.classification.retrieval.rubric_retriever import RubricRetriever
from src.classification.retrieval.sample_retriever import SampleRetriever
from src.db_event_adapter import fetch_events_from_db
from src.embedder import create_embedder
from src.recommendation import (
    REC_EMBEDDING_FIELDS,
    DemoScheduleProvider,
    MMRConfig,
    available_demo_personas,
    load_recommendation_candidate_pool_from_db,
    load_recommendation_config,
    parse_reference_now,
    resolve_effective_deadline,
    run_recommendation_demo,
)
from src.recommendation.pipeline import DEFAULT_REC_EMB_PATH, DEFAULT_REC_META_PATH
from src.schemas import EventNormalized
from src.scoring import (
    DefaultEventRepository,
    InMemoryEventRepository,
    RuleBasedEventScorer,
    load_scoring_rules,
)
from src.utility.credit_calculator import CreditCalculator
from src.vector_ops import l2_norm, l2_normalize

PROTOTYPE_DIR = PROJECT_ROOT / "prototype"
CLASSIFICATION_CONFIG_PATH = PROJECT_ROOT / "configs" / "classification_config.yaml"
BENCHMARK_RUNS_DIR = PROJECT_ROOT / "outputs" / "benchmark_3x3_v2" / "runs"


class PrototypeService:
    """Backend service backing the No-Le-DRL DB-backed Classification, Scoring & MMR UI."""

    def __init__(self) -> None:
        # 1. Unified P2.1 Embedder (intfloat/multilingual-e5-small, 384d L2-normalized)
        self.embedder, self.embedder_status = create_embedder(
            model_id=MODEL_ID,
            device=MODEL_DEVICE,
        )

        # 2. Dual-Branch Hierarchical 2-Stage kNN System (src/classification) — DB-backed
        self.dual_branch_config_path = CLASSIFICATION_CONFIG_PATH
        self.dual_assets = load_all_assets(
            self.dual_branch_config_path,
            project_root=PROJECT_ROOT,
            input_source_override="database",
        )
        validate_loaded_assets(self.dual_assets)
        paths_cfg = self.dual_assets.config.get("paths") or {}
        raw_db = Path(str(paths_cfg.get("db_path", "drl_database.db")))
        self.db_path = raw_db if raw_db.is_absolute() else PROJECT_ROOT / raw_db

        self.dual_sample_retriever = SampleRetriever(self.dual_assets.sample_branch)
        self.dual_rubric_retriever = RubricRetriever(
            self.dual_assets.rubric_branch,
            self.dual_assets.rubric,
        )
        self.dual_registry = build_default_registry()
        alg_cfg = self.dual_assets.config.get("algorithm") or {}
        self.dual_algorithm_name = str(alg_cfg.get("name", "hierarchical_two_stage_knn"))
        self.dual_default_params = dict(alg_cfg.get("params") or {})
        self.dual_decision_cfg = dict(self.dual_assets.config.get("decision") or {})

        self.dual_decision_handler = ConfidenceAndDecisionHandler(
            rubric_retriever=self.dual_rubric_retriever,
            decision_config=self.dual_decision_cfg,
            max_suggested_candidates=int(self.dual_default_params.get("max_suggested_candidates", 5)),
        )

        # 3. Deterministic Rule-Based DRL Scoring Catalog & Module 6 CreditCalculator
        self.drl_scoring_rules = load_scoring_rules()
        self.rec_config = load_recommendation_config()
        pen_cfg = (self.rec_config.get("scoring") or {}).get("penalty_mandatory") or {}
        self.credit_calculator = CreditCalculator(
            db_path=self.db_path,
            rules=self.drl_scoring_rules,
            enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False)),
        )
        self.rubric_name_by_id: Dict[str, str] = self._build_rubric_name_map()

        # 4. Recommendation Subsystem (P4 Demo + Demo M4 + CreditCalculator M6 + P5 + P6 Scoring + P7 MMR)
        self.rec_chip_vec_cache: Dict[str, List[float]] = {}

        # 5. Load & embed ALL active events strictly from `drl_database.db` (no events.json)
        self.dual_batch_events: List[Dict[str, Any]] = []
        self.dual_classification_by_post_id: Dict[str, Dict[str, Any]] = {}
        self.dual_classification_by_event_id: Dict[int, Dict[str, Any]] = {}
        self.dual_query_vectors_by_post_id: Dict[str, List[float]] = {}
        self.dual_multi_vectors_by_post_id: Dict[str, Dict[str, List[float]]] = {}
        self.dual_last_vector_routing: Dict[str, str] = {}
        self.dual_embeddings_reused: bool = False
        self.rec_candidates: List[Any] = []

        self._load_dual_branch_batch_from_db()

    def _build_rubric_name_map(self) -> Dict[str, str]:
        """Build `criterion_ref -> Vietnamese title` map from active Rubric v2 & scoring rules."""
        names: Dict[str, str] = {}
        for ref, spec in self.drl_scoring_rules.criteria.items():
            title = str(spec.get("official_name") or spec.get("official_text") or "").strip()
            if title:
                names[str(ref)] = title
        rubric_dict = self.dual_assets.rubric or {}
        items = rubric_dict.get("items")
        if isinstance(items, dict):
            for spec in items.values():
                if isinstance(spec, dict) and spec.get("ref"):
                    title = str(spec.get("name") or spec.get("official_text") or "").strip()
                    if title:
                        names[str(spec["ref"])] = title
        criteria = rubric_dict.get("criteria")
        if isinstance(criteria, list):
            for spec in criteria:
                if isinstance(spec, dict) and spec.get("ref"):
                    title = str(spec.get("official_name") or spec.get("official_text") or "").strip()
                    if title:
                        names[str(spec["ref"])] = title
        return names

    def _reload_recommendation_pool_from_db(self) -> None:
        """Build Recommendation candidate pool strictly from `drl_database.db` using 4-field passage embeddings."""
        self.rec_candidates = load_recommendation_candidate_pool_from_db(
            db_path=self.db_path,
            embedder=self.embedder,
            classification_by_event_id=self.dual_classification_by_event_id,
            exclude_cancelled=True,
            rec_embeddings_path=DEFAULT_REC_EMB_PATH,
            rec_metadata_path=DEFAULT_REC_META_PATH,
            reuse_existing_embeddings=True,
        )

    def _load_dual_branch_batch_from_db(
        self,
        *,
        branch_vector_selection: Optional[Dict[str, Optional[str]]] = None,
        only_unclassified: bool = False,
        write_back_db: bool = True,
        write_output_files: bool = True,
    ) -> Dict[str, Any]:
        """Run 3-vector DB Classification pipeline and sync both Tab 2 and Recommendation pool."""
        pipeline = ClassificationPipeline(self.dual_branch_config_path, project_root=PROJECT_ROOT)
        result = pipeline.run_from_database(
            db_path=self.db_path,
            only_unclassified=only_unclassified,
            exclude_cancelled=True,
            branch_vector_selection=branch_vector_selection,
            write_back_db=write_back_db,
            write_output_files=write_output_files,
            embedder=self.embedder,
        )

        self.dual_batch_events = list(result.get("events") or [])
        self.dual_classification_by_post_id = {}
        self.dual_classification_by_event_id = {}
        self.dual_query_vectors_by_post_id = {}
        self.dual_multi_vectors_by_post_id = {}
        self.dual_last_vector_routing = dict(result.get("branch_vector_selection") or {})
        self.dual_embeddings_reused = bool(result.get("query_embeddings_reused", False))

        for rec in self.dual_batch_events:
            pid = str(rec.get("post_id") or "").strip()
            cls_obj = rec.get("classification")
            if pid and isinstance(cls_obj, dict):
                self.dual_classification_by_post_id[pid] = cls_obj
            if rec.get("event_id") is not None and isinstance(cls_obj, dict):
                self.dual_classification_by_event_id[int(rec["event_id"])] = cls_obj

        multi_set = result.get("multi_profile_embeddings")
        if multi_set is not None:
            for row_meta in (multi_set.metadata or {}).get("records") or []:
                pid = str(row_meta.get("post_id") or "").strip()
                r_idx = int(row_meta["embedding_row"])
                if not pid:
                    continue
                prof_map: Dict[str, List[float]] = {}
                for prof, mat in multi_set.vectors_by_profile.items():
                    if 0 <= r_idx < mat.shape[0]:
                        prof_map[prof] = [float(v) for v in mat[r_idx].tolist()]
                if prof_map:
                    self.dual_multi_vectors_by_post_id[pid] = prof_map
                    if "title_description" in prof_map:
                        self.dual_query_vectors_by_post_id[pid] = prof_map["title_description"]

        self.credit_calculator.classification_by_event_id = dict(self.dual_classification_by_event_id)
        min_credits_updated = 0
        if write_back_db:
            min_credits_updated = self.credit_calculator.update_missing_min_credits(
                classification_by_event_id=self.dual_classification_by_event_id,
            )
        result["min_credits_updated"] = min_credits_updated

        self._reload_recommendation_pool_from_db()
        return result

    def _dual_branch_summary(self) -> Dict[str, Any]:
        status_counts: Dict[str, int] = {
            "PREDICTED": 0,
            "NEEDS_REVIEW": 0,
            "NO_MATCH": 0,
            "SKIPPED_NOT_EVENT": 0,
        }
        for rec in self.dual_batch_events:
            st = str((rec.get("classification") or {}).get("status") or "")
            if st in status_counts:
                status_counts[st] += 1
        emb_cfg = self.dual_assets.config.get("embedding") or {}
        bvs = emb_cfg.get("branch_vector_selection") or {}
        active_sample = self.dual_last_vector_routing.get(
            "sample_branch", str(bvs.get("sample_branch", "title_description"))
        )
        active_rubric = self.dual_last_vector_routing.get(
            "rubric_branch", str(bvs.get("rubric_branch", "title_description"))
        )
        rubric_meta = self.dual_assets.rubric.get("meta") or {}
        rubric_version = str(rubric_meta.get("version") or "rubric-v1")
        try:
            rubric_source = self.dual_assets.rubric_path.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            rubric_source = self.dual_assets.rubric_path.as_posix()
        rm = self.dual_assets.rubric_branch.metadata
        rubric_stage2_count = int(((rm["stage"] == "criterion") & (rm["event_matchable"])).sum())
        return {
            "enabled": True,
            "source_mode": "database",
            "db_path": self.db_path.name,
            "algorithm": self.dual_algorithm_name,
            "registered_algorithms": self.dual_registry.list_algorithms(),
            "parameter_status": "provisional_not_evaluated",
            "rubric_version": rubric_version,
            "rubric_source": rubric_source,
            "sample_reference_count": self.dual_sample_retriever.eligible_count,
            "rubric_stage1_count": len(self.dual_rubric_retriever.eligible_stage1_groups),
            "rubric_stage2_count": rubric_stage2_count,
            "rubric_total_prototypes": int(len(rm)),
            "batch_events_count": len(self.dual_batch_events),
            "status_counts": status_counts,
            "classification_vector_profiles": list(CLASSIFICATION_VECTOR_PROFILES),
            "vector_routing_active": dict(self.dual_last_vector_routing),
            "default_params": {
                "stage1_top_k": int(self.dual_default_params.get("candidate_group_count", 2)),
                "k1": int(self.dual_default_params.get("k1", 10)),
                "k2": int(self.dual_default_params.get("k2", 10)),
                "beta": float(self.dual_default_params.get("stage1_fusion_beta", 0.5)),
                "alpha": float(self.dual_default_params.get("stage2_fusion_alpha", 0.5)),
                "sample_branch_vector": str(active_sample),
                "rubric_branch_vector": str(active_rubric),
            },
        }

    def get_dual_branch_events(self) -> Dict[str, Any]:
        """Return all DB-sourced batch-classified events for UI inspection."""
        items = []
        for rec in self.dual_batch_events:
            cls = rec.get("classification") or {}
            top_sugg = (cls.get("suggested_candidates") or [None])[0]
            date_val = rec.get("date")
            if not date_val and isinstance(rec.get("start_datetime"), str):
                date_val = rec["start_datetime"][:10]
            items.append(
                {
                    "event_id": rec.get("event_id"),
                    "post_id": rec.get("post_id"),
                    "title": rec.get("title") or "",
                    "description": rec.get("description") or "",
                    "topic": rec.get("topic") or [],
                    "format": rec.get("format") or [],
                    "organizer": rec.get("organizer") or "",
                    "date": date_val,
                    "status": cls.get("status"),
                    "predicted_group_id": cls.get("predicted_group_id"),
                    "predicted_criterion_ref": cls.get("predicted_criterion_ref"),
                    "predicted_criterion_name": cls.get("predicted_criterion_name"),
                    "top_suggested_ref": top_sugg.get("criterion_ref") if top_sugg else None,
                    "top_suggested_group": top_sugg.get("group_id") if top_sugg else None,
                    "top_suggested_score": top_sugg.get("fused_score") if top_sugg else None,
                    "branch_agreement": (cls.get("confidence") or {}).get("branch_agreement"),
                    "review_reasons": cls.get("review_reasons") or [],
                    "vector_routing_used": cls.get("vector_routing_used"),
                    "classification": cls,
                }
            )
        return {
            "summary": self._dual_branch_summary(),
            "events": items,
        }

    def run_dual_branch_pipeline(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Re-run 3-vector ClassificationPipeline directly on `drl_database.db` and refresh Rec pool."""
        req = dict(payload or {})
        bvs: Dict[str, Optional[str]] = {}
        for k in (
            "sample_branch",
            "rubric_branch",
            "sample_stage1",
            "sample_stage2",
            "rubric_stage1",
            "rubric_stage2",
        ):
            if req.get(k) not in (None, ""):
                bvs[k] = str(req[k]).strip()

        result = self._load_dual_branch_batch_from_db(
            branch_vector_selection=bvs or None,
            only_unclassified=bool(req.get("only_unclassified", False)),
            write_back_db=bool(req.get("write_back_db", True)),
            write_output_files=bool(req.get("write_output_files", True)),
        )
        return {
            "status": "ok",
            "source_mode": result["source_mode"],
            "db_path": result["db_path"],
            "algorithm": result["algorithm"],
            "profiles_computed": result["profiles_computed"],
            "branch_vector_selection": result["branch_vector_selection"],
            "query_embeddings_reused": bool(result.get("query_embeddings_reused", False)),
            "total_input_events": result["total_input_events"],
            "embedded_events_count": result["embedded_events_count"],
            "skipped_events_count": result["skipped_events_count"],
            "status_counts": result["status_counts"],
            "db_categories_updated": result["db_categories_updated"],
            "min_credits_updated": result.get("min_credits_updated", 0),
            "all_checks_passed": bool(result.get("asset_validation_passed", True)),
            "dual_branch_events": self.get_dual_branch_events(),
        }

    def run_dual_branch_pipeline_from_db(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Alias for DB-backed dual-branch pipeline execution (`POST /api/dual-branch/run-db`)."""
        res = self.run_dual_branch_pipeline(payload)
        res["events"] = list(self.dual_batch_events)
        return res

    def inspect_classify(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Run Dual-Branch Hierarchical 2-Stage kNN + Stage-wise Fusion + CreditCalculator M6 estimation."""
        title = str(payload.get("title") or "").strip()
        description = str(payload.get("description") or "").strip()
        organizer = str(payload.get("organizer") or "").strip()
        role = str(payload.get("role") or "participant").strip()
        post_id = str(payload.get("post_id") or "").strip()
        formats = normalize_string_list_field(payload.get("format"))

        if not title and not description:
            raise ValueError("Vui lòng nhập ít nhất tên hoạt động hoặc mô tả ngắn.")

        emb_cfg = self.dual_assets.config.get("embedding") or {}
        default_bvs = emb_cfg.get("branch_vector_selection") or {}
        sample_branch_vector = str(
            payload.get("sample_branch_vector")
            or default_bvs.get("sample_branch", "title_description")
        ).strip()
        rubric_branch_vector = str(
            payload.get("rubric_branch_vector")
            or default_bvs.get("rubric_branch", "title_description")
        ).strip()
        for bname, pval in (
            ("sample_branch_vector", sample_branch_vector),
            ("rubric_branch_vector", rubric_branch_vector),
        ):
            if pval not in CLASSIFICATION_VECTOR_PROFILES:
                raise ValueError(
                    f"Invalid {bname}={pval!r}. Expected one of {CLASSIFICATION_VECTOR_PROFILES}."
                )

        stage_overrides: Dict[str, str] = {}
        for skey in (
            "sample_stage1_vector",
            "sample_stage2_vector",
            "rubric_stage1_vector",
            "rubric_stage2_vector",
        ):
            sval = payload.get(skey)
            if sval not in (None, ""):
                sval_clean = str(sval).strip()
                if sval_clean not in CLASSIFICATION_VECTOR_PROFILES:
                    raise ValueError(
                        f"Invalid {skey}={sval_clean!r}. Expected one of {CLASSIFICATION_VECTOR_PROFILES}."
                    )
                stage_overrides[skey] = sval_clean

        stage1_top_k = max(
            1,
            min(
                4,
                int(
                    payload.get("stage1_top_k")
                    if payload.get("stage1_top_k") not in (None, "")
                    else self.dual_default_params.get("candidate_group_count", 2)
                ),
            ),
        )
        k1 = max(
            1,
            min(
                30,
                int(
                    payload.get("k1")
                    if payload.get("k1") not in (None, "")
                    else self.dual_default_params.get("k1", 10)
                ),
            ),
        )
        k2 = max(
            1,
            min(
                30,
                int(
                    payload.get("k2")
                    if payload.get("k2") not in (None, "")
                    else self.dual_default_params.get("k2", 10)
                ),
            ),
        )
        beta = max(
            0.0,
            min(
                1.0,
                float(
                    payload.get("beta")
                    if payload.get("beta") not in (None, "")
                    else self.dual_default_params.get("stage1_fusion_beta", 0.5)
                ),
            ),
        )
        alpha = max(
            0.0,
            min(
                1.0,
                float(
                    payload.get("alpha")
                    if payload.get("alpha") not in (None, "")
                    else self.dual_default_params.get("stage2_fusion_alpha", 0.5)
                ),
            ),
        )

        raw_event = {
            "is_event": True,
            "post_id": post_id or "live_inspect",
            "title": title,
            "description": description,
            "organizer": organizer,
            "format": formats,
        }
        profile_texts = build_all_classification_profile_texts(raw_event, query_prefix="query: ")
        query_text = profile_texts["title_description"]

        t0 = time.perf_counter()
        reused_query_vec = False
        vectors_by_profile: Dict[str, np.ndarray] = {}
        needed_profiles = sorted(
            {
                sample_branch_vector,
                rubric_branch_vector,
                *stage_overrides.values(),
                "title_description",
            }
        )
        cached_map = self.dual_multi_vectors_by_post_id.get(post_id) if post_id else None
        for prof in needed_profiles:
            if (
                payload.get("use_cached_query") is True
                and cached_map is not None
                and prof in cached_map
            ):
                p_vec = cached_map[prof]
                reused_query_vec = True
            else:
                ptxt = profile_texts[prof]
                pbody = ptxt[len("query: ") :] if ptxt.startswith("query: ") else ptxt
                p_vec = l2_normalize(self.embedder.encode_query(pbody))
            vectors_by_profile[prof] = np.asarray(p_vec, dtype=np.float32)

        vec = vectors_by_profile["title_description"].tolist()

        runtime_params = dict(self.dual_default_params)
        runtime_params["candidate_group_count"] = stage1_top_k
        runtime_params["k1"] = k1
        runtime_params["k2"] = k2
        runtime_params["stage1_fusion_beta"] = beta
        runtime_params["stage2_fusion_alpha"] = alpha
        runtime_params["sample_branch_vector"] = sample_branch_vector
        runtime_params["rubric_branch_vector"] = rubric_branch_vector
        for skey, sval in stage_overrides.items():
            runtime_params[skey] = sval

        algorithm = self.dual_registry.create(
            self.dual_algorithm_name,
            sample_retriever=self.dual_sample_retriever,
            rubric_retriever=self.dual_rubric_retriever,
            rubric_data=self.dual_assets.rubric,
            params=runtime_params,
        )
        shared_q_np = vectors_by_profile["title_description"]
        prediction = algorithm.classify(
            shared_q_np,
            event_context=raw_event,
            query_vectors_by_profile=vectors_by_profile,
        )
        dual_cls = self.dual_decision_handler.decide(prediction=prediction, event=raw_event)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        # Resolve rubric criterion for Demo Module 6 rule-based point estimation
        s1_fused = (dual_cls.get("scores") or {}).get("stage1", {}).get("fused") or []
        s2_fused = (dual_cls.get("scores") or {}).get("stage2", {}).get("fused") or []
        selected_groups = [g["group_id"] for g in s1_fused if g.get("selected_for_stage2")]

        status = dual_cls.get("status")
        if status == "PREDICTED" and dual_cls.get("predicted_criterion_ref"):
            m6_ref = str(dual_cls["predicted_criterion_ref"])
            m6_ref_mode = "predicted"
        elif status == "NEEDS_REVIEW" and s2_fused:
            m6_ref = str(s2_fused[0]["criterion_ref"])
            m6_ref_mode = "suggested_preview"
        else:
            m6_ref = None
            m6_ref_mode = "none"

        ev = EventNormalized(
            event_id=raw_event["post_id"],
            title=title or description,
            description=description,
            organizer=organizer,
        )
        credit_est = self.credit_calculator.estimate_event_credit(
            event=ev,
            rubric_item_id=m6_ref,
            ledger=None,
            role=role,
        )

        sample_stage2_pool = int(
            self.dual_assets.sample_branch.metadata["group_id"].isin(selected_groups).sum()
        )
        rm = self.dual_assets.rubric_branch.metadata
        rubric_stage2_pool = int(
            ((rm["stage"] == "criterion") & (rm["group_id"].isin(selected_groups)) & (rm["event_matchable"])).sum()
        )

        rubric_meta = self.dual_assets.rubric.get("meta") or {}
        try:
            rubric_source = self.dual_assets.rubric_path.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            rubric_source = self.dual_assets.rubric_path.as_posix()

        return {
            "embedder_status": asdict(self.embedder_status),
            "rubric_meta": {
                "version": str(rubric_meta.get("version") or "rubric-v1"),
                "source": rubric_source,
                "total_prototypes": int(len(rm)),
                "stage1_groups": len(self.dual_rubric_retriever.eligible_stage1_groups),
                "stage2_criteria": int(((rm["stage"] == "criterion") & (rm["event_matchable"])).sum()),
            },
            "formatted_query_text": query_text,
            "profile_query_texts": profile_texts,
            "reused_cached_query": reused_query_vec,
            "vector_dimension": len(vec),
            "vector_l2_norm": round(l2_norm(vec), 6),
            "elapsed_ms": round(elapsed_ms, 2),
            "knn_params_used": {
                "algorithm": self.dual_algorithm_name,
                "parameter_status": "provisional_not_evaluated",
                "stage1_top_k": stage1_top_k,
                "k1": k1,
                "k2": k2,
                "beta": beta,
                "alpha": alpha,
                "sample_branch_vector": sample_branch_vector,
                "rubric_branch_vector": rubric_branch_vector,
            },
            "reference_pool_sizes": {
                "sample_stage1_total": self.dual_sample_retriever.eligible_count,
                "sample_stage2_filtered": sample_stage2_pool,
                "rubric_stage1_total": len(self.dual_rubric_retriever.eligible_stage1_groups),
                "rubric_stage2_filtered": rubric_stage2_pool,
            },
            "dual_branch": dual_cls,
            "module6_credit_estimate": credit_est.to_dict(),
            "module6_ref_mode": m6_ref_mode,
            "rubric_item_name": self.rubric_name_by_id.get(credit_est.rubric_item_id or "", ""),
        }

    def bootstrap_payload(self) -> Dict[str, Any]:
        """Initial payload powering Tab 1 & Tab 2 (Classification & DB Events Browser)."""
        return {
            "embedder_status": asdict(self.embedder_status),
            "dual_branch_summary": self._dual_branch_summary(),
            "dual_branch_events": self.get_dual_branch_events(),
        }

    def _build_reference_now_presets(self) -> List[Dict[str, str]]:
        """Compute live PREDICTED upcoming counts for reference_now quick presets on DB pool."""
        preset_specs = [
            ("2026-10-01T08:00:00+07:00", "01/10/2026"),
            ("2026-11-01T08:00:00+07:00", "01/11/2026"),
            ("2026-04-01T08:00:00+07:00", "01/04/2026"),
        ]
        predicted_cands = [
            c for c in self.rec_candidates
            if str((c.classification or {}).get("status") or "") == "PREDICTED"
        ]
        out: List[Dict[str, str]] = []
        for iso_val, date_label in preset_specs:
            ref_dt = parse_reference_now(iso_val)
            upcoming = 0
            for c in predicted_cands:
                dl = resolve_effective_deadline(c.event)
                if dl is None or dl >= ref_dt:
                    upcoming += 1
            out.append({"value": iso_val, "label": f"{date_label} ({upcoming} PREDICTED)"})
        return out

    def get_recommendation_bootstrap(self) -> Dict[str, Any]:
        """Bootstrap metadata powering Tab 3 (Scoring P5–P6) & Tab 4 (MMR Selector P7)."""
        chips_raw = self.rec_config.get("interest_chips") or {}
        interest_chips = [
            {"id": str(k), "label": str(v["label"]), "text": str(v["text"])}
            for k, v in chips_raw.items()
        ]
        summary = self._dual_branch_summary()
        status_counts = summary.get("status_counts") or {}
        db_rows = fetch_events_from_db(db_path=self.db_path, exclude_cancelled=True)
        return {
            "data_source": "database",
            "db_path": self.db_path.name,
            "interest_chips": interest_chips,
            "personas": available_demo_personas(),
            "weight_presets": dict(self.rec_config.get("weight_presets") or {}),
            "schedule_presets": DemoScheduleProvider.available_presets(),
            "credit_presets": CreditCalculator.available_presets(),
            "group_caps": self.credit_calculator.group_caps,
            "module6_provider": "CreditCalculator",
            "module6_rule_version": self.credit_calculator.rule_version,
            "reference_now_presets": self._build_reference_now_presets(),
            "rec_embedding_fields": list(REC_EMBEDDING_FIELDS),
            "mmr_defaults": MMRConfig.from_config(self.rec_config).to_dict(),
            "pool_stats": {
                "total_events": len(self.rec_candidates),
                "predicted_count": int(status_counts.get("PREDICTED", 0)),
                "needs_review_count": int(status_counts.get("NEEDS_REVIEW", 0)),
                "no_match_count": int(status_counts.get("NO_MATCH", 0)),
                "sample_embeddings_count": int(self.dual_assets.sample_branch.embeddings.shape[0]),
                "db_active_events_count": len(db_rows),
            },
        }

    def run_recommendation(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute Recommendation pipeline on `drl_database.db` (Demo M4 + CreditCalculator M6 + P5/P6/P7)."""
        req = dict(payload or {})
        if bool(req.get("refresh_db", False)):
            self._load_dual_branch_batch_from_db(write_back_db=True, write_output_files=True)

        result = run_recommendation_demo(
            req,
            candidates=self.rec_candidates,
            sample_embeddings=self.dual_assets.sample_branch.embeddings,
            embedder=self.embedder,
            credit_provider=self.credit_calculator,
            db_path=self.db_path,
            config=self.rec_config,
            chip_vec_cache=self.rec_chip_vec_cache,
        )
        result["pipeline_summary"]["data_source"] = "database"
        result["pipeline_summary"]["db_path"] = self.db_path.name
        return result

    def run_mmr_selection(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Dedicated P7 MMR Selector endpoint (`POST /api/recommendation/mmr`) on `drl_database.db`."""
        req = dict(payload or {})
        mmr_cfg = dict(req.get("mmr") or {})
        mmr_cfg["enabled"] = True
        req["mmr"] = mmr_cfg
        return self.run_recommendation(req)

    # ------------------------------------------------------------------
    # Benchmark 3x3 Read-Only Reporting API
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_scalar_cell(value: str) -> Any:
        s = (value or "").strip()
        if s == "":
            return None
        if re.fullmatch(r"-?\d+", s):
            try:
                return int(s)
            except ValueError:
                return s
        if re.fullmatch(r"-?\d+\.\d+", s):
            try:
                return float(s)
            except ValueError:
                return s
        return s

    @staticmethod
    def _read_csv_dicts(path: Path, *, string_cols: tuple[str, ...] = ()) -> List[Dict[str, Any]]:
        if not path.is_file():
            return []
        str_set = set(string_cols)
        rows: List[Dict[str, Any]] = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for raw in reader:
                row: Dict[str, Any] = {}
                for k, v in raw.items():
                    if k is None:
                        continue
                    row[k] = (v or "").strip() if k in str_set else PrototypeService._parse_scalar_cell(v or "")
                rows.append(row)
        return rows

    @staticmethod
    def _read_confusion_matrix_csv(path: Path) -> Optional[Dict[str, Any]]:
        if not path.is_file():
            return None
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            rows_raw = list(csv.reader(f))
        if len(rows_raw) < 2:
            return None
        cols = [str(c).strip() for c in rows_raw[0][1:]]
        row_labels: List[str] = []
        matrix_vals: List[List[int]] = []
        for r in rows_raw[1:]:
            if not r:
                continue
            row_labels.append(str(r[0]).strip())
            vals = []
            for cell in r[1:]:
                try:
                    vals.append(int(float(cell)))
                except (ValueError, TypeError):
                    vals.append(0)
            matrix_vals.append(vals)
        return {"rows": row_labels, "cols": cols, "values": matrix_vals}

    @staticmethod
    def _read_optional_json(path: Path) -> Optional[Dict[str, Any]]:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _read_optional_text(path: Path) -> Optional[str]:
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    @staticmethod
    def _safe_benchmark_run_dir(run_id: str) -> Path:
        rid = str(run_id or "").strip()
        if not rid or "/" in rid or "\\" in rid or ".." in rid:
            raise ValueError(f"Invalid benchmark run_id: {run_id!r}")
        base = BENCHMARK_RUNS_DIR.resolve()
        candidate = (base / rid).resolve()
        if candidate.parent != base:
            raise ValueError(f"Invalid benchmark run path: {run_id!r}")
        if not candidate.is_dir():
            raise FileNotFoundError(f"Benchmark run not found: {rid!r}")
        return candidate

    def list_benchmark_runs(self) -> Dict[str, Any]:
        """List available isolated 3x3 benchmark runs newest-first (read-only)."""
        if not BENCHMARK_RUNS_DIR.is_dir():
            return {"runs_dir": str(BENCHMARK_RUNS_DIR), "runs": []}

        runs: List[Dict[str, Any]] = []
        for entry in BENCHMARK_RUNS_DIR.iterdir():
            if not entry.is_dir():
                continue
            manifest = self._read_optional_json(entry / "run_manifest.json")
            selected = self._read_optional_json(entry / "selected_configuration.json")
            integrity = self._read_optional_json(entry / "production_integrity_after.json")
            split_lock = self._read_optional_json(entry / "split_manifest_lock.json")
            report_text = self._read_optional_text(entry / "benchmark_report.md") or ""
            dev_rows = self._read_csv_dicts(
                entry / "metrics_dev_all_runs.csv",
                string_cols=("config_id", "sample_variant", "rubric_variant", "partition"),
            )
            if manifest is None and not dev_rows:
                continue

            m_status = re.search(r"-\s*\*\*Final Status:\*\*\s*`([^`]+)`", report_text)
            final_status = (
                m_status.group(1)
                if m_status
                else (
                    integrity.get("status")
                    if integrity and integrity.get("status") != "PASS"
                    else "UNKNOWN"
                )
            )
            pcounts = (split_lock or {}).get("partition_counts") or {}
            runs.append(
                {
                    "run_id": entry.name,
                    "created_at_utc": (manifest or {}).get("created_at_utc") or "",
                    "framework_version": (manifest or {}).get("framework_version") or "",
                    "selected_config_id": (selected or {}).get("config_id"),
                    "integrity_status": (integrity or {}).get("status"),
                    "final_status": final_status,
                    "train_count": pcounts.get("train"),
                    "dev_count": pcounts.get("dev"),
                    "test_count": pcounts.get("test"),
                    "dev_configs_count": len(dev_rows),
                }
            )

        runs.sort(key=lambda r: (str(r.get("created_at_utc") or ""), str(r["run_id"])), reverse=True)
        return {"runs_dir": str(BENCHMARK_RUNS_DIR), "runs": runs}

    def get_benchmark_run_detail(self, run_id: Optional[str] = None) -> Dict[str, Any]:
        """Load full read-only metrics, confusion matrices, error analysis, and audits for one benchmark run."""
        runs_listing = self.list_benchmark_runs()
        runs = runs_listing["runs"]
        if not run_id:
            if not runs:
                return {"available_runs": [], "run_id": None, "empty": True}
            target_id = runs[0]["run_id"]
        else:
            target_id = str(run_id).strip()

        run_dir = self._safe_benchmark_run_dir(target_id)
        manifest = self._read_optional_json(run_dir / "run_manifest.json")
        selected = self._read_optional_json(run_dir / "selected_configuration.json")
        test_log = self._read_optional_json(run_dir / "locked_test_access_log.json")
        split_lock = self._read_optional_json(run_dir / "split_manifest_lock.json")
        bench_cfgs = self._read_optional_json(run_dir / "benchmark_configurations.json")
        integrity_raw = self._read_optional_json(run_dir / "production_integrity_after.json")
        baseline_raw = self._read_optional_json(run_dir / "production_baseline_snapshot.json")

        integrity_summary = None
        if integrity_raw:
            tot = int(integrity_raw.get("total_checked_files") or 0)
            mismatches = list(integrity_raw.get("mismatches") or [])
            integrity_summary = {
                "status": integrity_raw.get("status"),
                "verified_at_utc": integrity_raw.get("verified_at_utc"),
                "all_protected_files_match": bool(integrity_raw.get("all_protected_files_match")),
                "git_head_unchanged": bool(integrity_raw.get("git_head_unchanged")),
                "total_checked_files": tot,
                "matched_files": max(0, tot - len(mismatches)),
                "mismatches": mismatches,
                "unexpected_git_changes": list(integrity_raw.get("unexpected_git_changes") or []),
                "git": integrity_raw.get("git") or {},
            }

        baseline_summary = None
        if baseline_raw:
            baseline_summary = {
                "captured_at_utc": baseline_raw.get("captured_at_utc"),
                "total_protected_files": baseline_raw.get("total_protected_files"),
                "git": baseline_raw.get("git") or {},
            }

        str_cols = ("partition", "config_id", "sample_variant", "rubric_variant", "criterion_ref")
        dev_metrics = self._read_csv_dicts(run_dir / "metrics_dev_all_runs.csv", string_cols=str_cols)
        test_metrics_list = self._read_csv_dicts(run_dir / "metrics_test_selected.csv", string_cols=str_cols)
        test_metrics = test_metrics_list[0] if test_metrics_list else None

        sel_id = str((selected or {}).get("config_id") or (test_metrics or {}).get("config_id") or "")
        per_crit_all = self._read_csv_dicts(run_dir / "per_criterion_metrics.csv", string_cols=str_cols)
        per_criterion_test = sorted(
            [r for r in per_crit_all if r.get("partition") == "test"],
            key=lambda r: (-int(r.get("support") or 0), str(r.get("criterion_ref") or "")),
        )
        per_criterion_dev_selected = sorted(
            [r for r in per_crit_all if r.get("partition") == "dev" and str(r.get("config_id")) == sel_id],
            key=lambda r: (-int(r.get("support") or 0), str(r.get("criterion_ref") or "")),
        )

        cm_crit = self._read_confusion_matrix_csv(run_dir / "confusion_matrices" / f"test_{sel_id}_criterion.csv") if sel_id else None
        cm_grp = self._read_confusion_matrix_csv(run_dir / "confusion_matrices" / f"test_{sel_id}_group.csv") if sel_id else None

        # Exclusion counts
        excl_rows = self._read_csv_dicts(
            run_dir / "cohort_exclusion_report.csv",
            string_cols=("record_id", "Ma_Muc", "exclusion_reason"),
        )
        excl_by_reason: Dict[str, int] = {}
        for er in excl_rows:
            rsn = str(er.get("exclusion_reason") or "unknown")
            excl_by_reason[rsn] = excl_by_reason.get(rsn, 0) + 1

        # Query field fill rates (description / format)
        query_field_stats: Dict[str, Any] = {}
        all_variants_identical = True
        for part in ("dev", "test"):
            qrows = self._read_csv_dicts(
                run_dir / f"{part}_queries.csv",
                string_cols=("record_id", "title", "description", "format", "query_text_V1", "query_text_V2", "query_text_V3"),
            )
            desc_ne = sum(1 for r in qrows if str(r.get("description") or "").strip())
            fmt_ne = sum(1 for r in qrows if str(r.get("format") or "").strip())
            v1_eq_v3 = sum(1 for r in qrows if r.get("query_text_V1") == r.get("query_text_V3"))
            if qrows and v1_eq_v3 < len(qrows):
                all_variants_identical = False
            query_field_stats[part] = {
                "count": len(qrows),
                "description_non_empty": desc_ne,
                "format_non_empty": fmt_ne,
                "v1_eq_v3_count": v1_eq_v3,
            }

        # Error analysis (focus on Locked Test; include full wrong_auto + bounded abstentions)
        err_raw = self._read_csv_dicts(
            run_dir / "error_analysis.csv",
            string_cols=(
                "partition", "config_id", "record_id", "source_stt", "event_family_id", "title",
                "gold_group_ref", "gold_criterion_ref", "status", "predicted_criterion_ref",
                "top_candidate_criterion_ref", "stage2_sample_top1", "stage2_rubric_top1",
                "error_category", "failure_stage", "review_reasons_json",
            ),
        )
        test_errors = [r for r in err_raw if r.get("partition") == "test"]
        cat_counts: Dict[str, int] = {}
        stage_counts: Dict[str, int] = {}
        confusion_counts: Dict[tuple[str, str], int] = {}
        formatted_cases: List[Dict[str, Any]] = []
        wrong_count = 0
        abstain_shown = 0

        for er in test_errors:
            ec = str(er.get("error_category") or "")
            fs = str(er.get("failure_stage") or "")
            cat_counts[ec] = cat_counts.get(ec, 0) + 1
            stage_counts[fs] = stage_counts.get(fs, 0) + 1
            if ec == "WRONG_AUTO_PREDICTION":
                pair = (str(er.get("gold_criterion_ref") or ""), str(er.get("predicted_criterion_ref") or ""))
                confusion_counts[pair] = confusion_counts.get(pair, 0) + 1
                wrong_count += 1
            elif abstain_shown >= 150:
                continue
            else:
                abstain_shown += 1

            reasons_raw = er.get("review_reasons_json") or "[]"
            try:
                reasons_list = json.loads(str(reasons_raw)) if isinstance(reasons_raw, str) else list(reasons_raw)
            except Exception:
                reasons_list = [str(reasons_raw)]

            formatted_cases.append(
                {
                    "record_id": er.get("record_id"),
                    "source_stt": er.get("source_stt"),
                    "title": er.get("title"),
                    "gold_group_ref": er.get("gold_group_ref"),
                    "gold_criterion_ref": er.get("gold_criterion_ref"),
                    "status": er.get("status"),
                    "predicted_criterion_ref": er.get("predicted_criterion_ref"),
                    "top_candidate_criterion_ref": er.get("top_candidate_criterion_ref"),
                    "stage2_sample_top1": er.get("stage2_sample_top1"),
                    "stage2_rubric_top1": er.get("stage2_rubric_top1"),
                    "branch_agreement": er.get("branch_agreement"),
                    "error_category": ec,
                    "failure_stage": fs,
                    "review_reasons": reasons_list,
                }
            )

        # Put wrong auto predictions first for immediate visibility
        formatted_cases.sort(key=lambda c: (0 if c["error_category"] == "WRONG_AUTO_PREDICTION" else 1, str(c["gold_criterion_ref"] or "")))
        top_confusions = [
            {"gold": g, "predicted": p, "count": cnt}
            for (g, p), cnt in sorted(confusion_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
        ]

        report_md = self._read_optional_text(run_dir / "benchmark_report.md")
        m_status = re.search(r"-\s*\*\*Final Status:\*\*\s*`([^`]+)`", report_md or "")
        leakage_md = self._read_optional_text(run_dir / "leakage_audit.md")
        leakage_passed = "`PASS`" in (leakage_md or "")

        return {
            "empty": False,
            "run_id": target_id,
            "available_runs": runs,
            "final_status": m_status.group(1) if m_status else (integrity_summary["status"] if integrity_summary else "UNKNOWN"),
            "leakage_passed": leakage_passed,
            "query_field_stats": query_field_stats,
            "all_variants_identical": all_variants_identical,
            "cohort_excluded_count": len(excl_rows),
            "cohort_excluded_by_reason": excl_by_reason,
            "split_lock": split_lock,
            "run_manifest": manifest,
            "selected_configuration": selected,
            "locked_test_access": test_log,
            "benchmark_configurations": bench_cfgs,
            "baseline_snapshot": baseline_summary,
            "integrity_after": integrity_summary,
            "dev_metrics": dev_metrics,
            "test_metrics": test_metrics,
            "per_criterion_test": per_criterion_test,
            "per_criterion_dev_selected": per_criterion_dev_selected,
            "confusion_matrix_test_criterion": cm_crit,
            "confusion_matrix_test_group": cm_grp,
            "error_analysis": {
                "partition": "test",
                "total_error_and_abstained": len(test_errors),
                "wrong_auto_count": wrong_count,
                "category_counts": cat_counts,
                "failure_stage_counts": stage_counts,
                "top_wrong_auto_confusions": top_confusions,
                "cases": formatted_cases,
                "truncated_abstentions": len(test_errors) > len(formatted_cases),
            },
            "markdown_docs": {
                "benchmark_report": report_md,
                "leakage_audit": leakage_md,
                "split_summary": self._read_optional_text(run_dir / "split_summary.md"),
                "query_audit": self._read_optional_text(run_dir / "query_representation_audit.md"),
                "configuration_selection": self._read_optional_text(run_dir / "configuration_selection.md"),
                "pipeline_reuse_inventory": self._read_optional_text(run_dir / "pipeline_reuse_inventory.md"),
            },
        }

    def get_scoring_rules_summary(self) -> Dict[str, Any]:
        """Return deterministic DRL rule catalog metadata (`GET /api/scoring/rules`)."""
        return {
            "rule_version": self.drl_scoring_rules.rule_version,
            "source_document": self.drl_scoring_rules.source_document,
            "defaults": self.drl_scoring_rules.defaults,
            "group_caps": self.drl_scoring_rules.group_caps(),
            "criteria_count": len(self.drl_scoring_rules.criteria),
            "criteria_by_scope": self.drl_scoring_rules.list_criteria_by_scope(),
        }

    def score_event(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate deterministic event-level DRL score from stored classification (`POST /api/scoring/event`)."""
        if "event_id" not in body or body.get("event_id") is None or str(body.get("event_id")).strip() == "":
            raise ValueError("Missing required field 'event_id'.")
        event_id = body["event_id"]
        role = body.get("role")
        user_id = body.get("user_id")
        semester_id = body.get("semester_id")
        metadata_override = body.get("metadata_override")
        counted_keys = body.get("counted_keys")

        in_mem_repo = InMemoryEventRepository(self.dual_batch_events)
        if in_mem_repo.get_event_record(event_id, user_id=user_id) is not None and user_id is None:
            repo = in_mem_repo
        else:
            repo = DefaultEventRepository(db_path=self.db_path)

        scorer = RuleBasedEventScorer(rules=self.drl_scoring_rules, repository=repo)
        res = scorer.calculate_event_score(
            event_id=event_id,
            role=role,
            user_id=user_id,
            semester_id=semester_id,
            metadata_override=metadata_override if isinstance(metadata_override, dict) else None,
            counted_keys=counted_keys if isinstance(counted_keys, list) else None,
        )
        return res.to_dict()

    def complete_event_subscription(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Complete an event participation and update user DRL credits via CreditCalculator (`POST /api/scoring/complete`)."""
        if not body.get("user_id") or body.get("event_id") is None:
            raise ValueError("Missing required fields 'user_id' and 'event_id'.")
        return self.credit_calculator.complete_and_score_subscription(
            user_id=str(body["user_id"]),
            event_id=int(body["event_id"]),
            role=str(body.get("role") or "participant"),
            other_awards=body.get("other_awards"),
        )


def make_handler(service: PrototypeService):
    """Create HTTP request handler bound to a PrototypeService instance."""

    class PrototypeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            print(f"[server] {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

        def _send_json(self, data: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path, content_type: str) -> None:
            if not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path in ("/", "/index.html"):
                self._send_file(PROTOTYPE_DIR / "index.html", "text/html; charset=utf-8")
            elif path == "/styles.css":
                self._send_file(PROTOTYPE_DIR / "styles.css", "text/css; charset=utf-8")
            elif path == "/app.js":
                self._send_file(PROTOTYPE_DIR / "app.js", "application/javascript; charset=utf-8")
            elif path == "/api/bootstrap":
                self._send_json(service.bootstrap_payload())
            elif path == "/api/dual-branch/events":
                self._send_json(service.get_dual_branch_events())
            elif path == "/api/recommendation/bootstrap":
                self._send_json(service.get_recommendation_bootstrap())
            elif path == "/api/benchmark/runs":
                self._send_json(service.list_benchmark_runs())
            elif path == "/api/scoring/rules":
                self._send_json(service.get_scoring_rules_summary())
            elif path == "/api/benchmark/run":
                qs = parse_qs(urlparse(self.path).query)
                req_run_id = (qs.get("run_id") or [None])[0]
                try:
                    self._send_json(service.get_benchmark_run_detail(req_run_id))
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            else:
                self.send_error(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
                if path == "/api/classify":
                    self._send_json(service.inspect_classify(body))
                elif path == "/api/dual-branch/run":
                    self._send_json(service.run_dual_branch_pipeline(body))
                elif path == "/api/dual-branch/run-db":
                    self._send_json(service.run_dual_branch_pipeline_from_db(body))
                elif path == "/api/recommendation/run":
                    self._send_json(service.run_recommendation(body))
                elif path == "/api/recommendation/mmr":
                    self._send_json(service.run_mmr_selection(body))
                elif path == "/api/scoring/event":
                    self._send_json(service.score_event(body))
                elif path == "/api/scoring/complete":
                    self._send_json(service.complete_event_subscription(body))
                else:
                    self.send_error(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return PrototypeHandler


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run No-Le-DRL DB-Backed Classification, Demo Module 6, Scoring & MMR UI Server."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    print("Đang khởi tạo No-Le-DRL (DB-Backed Classification + Demo M6 + Scoring + MMR)...")
    service = PrototypeService()
    st = service.embedder_status
    db = service._dual_branch_summary()
    print(f"  • Embedder    : {st.active_model} ({st.dimension}d, device={st.device})")
    print(f"  • Database    : {service.db_path} ({db['batch_events_count']} sự kiện)")
    print(
        f"  • Dual-Branch : {db['algorithm']} "
        f"(Sample={db['sample_reference_count']}, Rubric={db['rubric_total_prototypes']} "
        f"[{db['rubric_version']} · {db['rubric_source']}], "
        f"β={db['default_params']['beta']}, α={db['default_params']['alpha']}, provisional)"
    )
    print(f"  • DB Events   : {db['batch_events_count']} sự kiện -> {db['status_counts']}")
    print(f"  • URL         : http://{args.host}:{args.port}")

    server = ThreadingHTTPServer((args.host, args.port), make_handler(service))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
