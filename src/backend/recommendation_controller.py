"""Unified Classification, Schedule (`SCH`), Credit (`CRD`), & Recommendation (`RCM`) Controller.

Merges the standalone `app.py` (`PrototypeService`) into the single FastAPI server (`server.py` :8000):
- Shares ONE `intfloat/multilingual-e5-small` (`384d` L2) embedder in RAM across server `[CLF]` and client `[RCM]`.
- Works seamlessly against either `DRL_DATABASE_URL` (PostgreSQL) or local `drl_database.db` (SQLite).
- Exposes session-authenticated `/api/client/*` endpoints for `client.html` (preserving browser-local `.ics`/Calendar privacy).
- Exposes `/prototype` and `/api/classify`, `/api/dual-branch/*`, `/api/recommendation/*` on the same port (`:8000`).
"""

from __future__ import annotations

import asyncio
import csv
from dataclasses import asdict
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
import numpy as np

from configs.model_config import MODEL_DEVICE, MODEL_ID, PROJECT_ROOT
from database import DRLDatabaseManager, get_drl_db
from events import ingest_email_message
from src.backend.runtime import manager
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
from src.credit_calculation import (
    AttributeExtractor,
    CreditCalculator,
    RubricCreditEngine,
    connect_classifier_to_credit,
    update_missing_min_credits,
)
from src.db_event_adapter import fetch_events_from_db
from src.embedder import BaseEmbedder, EmbedderStatus, create_embedder
from src.model import (
    EmailIngestRequest,
    User,
    get_current_user_optional,
    require_current_user,
)
from src.recommendation import (
    REC_EMBEDDING_FIELDS,
    DemoCreditProvider,
    DemoScheduleProvider,
    MMRConfig,
    available_db_user_personas,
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
from src.signals import (
    ClassificationCompletedSignal,
    CreditCompletedSignal,
    ExtractionCompletedSignal,
    SIGNAL_CLASSIFICATION_COMPLETED,
    SIGNAL_CREDIT_COMPLETED,
    SIGNAL_EXTRACTION_COMPLETED,
    signal_bus,
)
from src.vector_ops import l2_norm, l2_normalize

PROTOTYPE_DIR = PROJECT_ROOT / "prototype"
CLASSIFICATION_CONFIG_PATH = PROJECT_ROOT / "configs" / "classification_config.yaml"
BENCHMARK_RUNS_DIR = PROJECT_ROOT / "outputs" / "benchmark_3x3_v2" / "runs"

_EMBEDDER_LOCK = threading.Lock()
_SHARED_EMBEDDER: Optional[BaseEmbedder] = None
_SHARED_EMBEDDER_STATUS: Optional[EmbedderStatus] = None

_SERVICE_LOCK = threading.Lock()
_SHARED_PROTOTYPE_SERVICE: Optional["PrototypeService"] = None


def get_shared_embedder() -> Tuple[BaseEmbedder, EmbedderStatus]:
    """Load `intfloat/multilingual-e5-small` at most once per server process."""
    global _SHARED_EMBEDDER, _SHARED_EMBEDDER_STATUS
    if _SHARED_EMBEDDER is not None and _SHARED_EMBEDDER_STATUS is not None:
        return _SHARED_EMBEDDER, _SHARED_EMBEDDER_STATUS
    with _EMBEDDER_LOCK:
        if _SHARED_EMBEDDER is None or _SHARED_EMBEDDER_STATUS is None:
            _SHARED_EMBEDDER, _SHARED_EMBEDDER_STATUS = create_embedder(
                model_id=MODEL_ID,
                device=MODEL_DEVICE,
            )
    return _SHARED_EMBEDDER, _SHARED_EMBEDDER_STATUS


class SharedLazyEmbedder(BaseEmbedder):
    """Lazy proxy delegating to the process-wide E5 singleton on first encode call."""

    @property
    def dimension(self) -> int:
        return 384

    def encode_query(self, text: str) -> List[float]:
        emb, _ = get_shared_embedder()
        return emb.encode_query(text)

    def encode_queries(self, texts: Sequence[str]) -> List[List[float]]:
        emb, _ = get_shared_embedder()
        return emb.encode_queries(texts)

    def encode_passage(self, text: str) -> List[float]:
        emb, _ = get_shared_embedder()
        return emb.encode_passage(text)

    def encode_passages(self, texts: Sequence[str]) -> List[List[float]]:
        emb, _ = get_shared_embedder()
        return emb.encode_passages(texts)


class PrototypeService:
    """Unified backend service for DB-backed Classification, Schedule (`SCH`), Credit (`CRD`), Scoring & MMR."""

    def __init__(
        self,
        *,
        db: Optional[DRLDatabaseManager] = None,
        db_path: Optional[Path] = None,
        embedder: Optional[BaseEmbedder] = None,
        embedder_status: Optional[EmbedderStatus] = None,
        write_back_db: bool = False,
        write_output_files: bool = False,
    ) -> None:
        # 1. Unified shared E5 embedder (384d L2-normalized)
        if embedder is not None and embedder_status is not None:
            self.embedder = embedder
            self.embedder_status = embedder_status
        else:
            self.embedder, self.embedder_status = get_shared_embedder()

        # 2. Bind to central database (`DRL_DATABASE_URL` PostgreSQL or local `drl_database.db` SQLite)
        self.db: DRLDatabaseManager = (
            db
            if db is not None
            else (get_drl_db(db_path=db_path) if db_path is not None else get_drl_db())
        )
        self.dual_branch_config_path = CLASSIFICATION_CONFIG_PATH
        self.dual_assets = load_all_assets(
            self.dual_branch_config_path,
            project_root=PROJECT_ROOT,
            input_source_override="database",
            db=self.db,
        )
        validate_loaded_assets(self.dual_assets)
        paths_cfg = self.dual_assets.config.get("paths") or {}
        raw_db = Path(str(paths_cfg.get("db_path", "drl_database.db")))
        default_prod_db = raw_db if raw_db.is_absolute() else PROJECT_ROOT / raw_db
        self.db_path = db_path if db_path is not None else default_prod_db
        is_isolated_db = self.db_path.resolve() != default_prod_db.resolve()
        self.rec_embeddings_path = (
            self.db_path.parent / "events_rec_embeddings.npy" if is_isolated_db else DEFAULT_REC_EMB_PATH
        )
        self.rec_metadata_path = (
            self.db_path.parent / "events_rec_metadata.json" if is_isolated_db else DEFAULT_REC_META_PATH
        )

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

        # 3. Credit Engine & Rubric lookup (`data/raw/rubric.yaml` & `configs/drl_scoring_rules.yaml`)
        self.drl_scoring_rules = load_scoring_rules()
        self.attribute_extractor = AttributeExtractor()
        self.credit_engine = RubricCreditEngine(attribute_extractor=self.attribute_extractor)
        self.rubric_name_by_id: Dict[str, str] = {
            str(spec["ref"]): str(spec["name"])
            for spec in self.credit_engine.rubric["items"].values()
        }

        # 4. Recommendation Subsystem (`SCH` + `CRD` + `RCM` P5/P6/P7)
        self.rec_config = load_recommendation_config()
        pen_cfg = (self.rec_config.get("scoring") or {}).get("penalty_mandatory") or {}
        self.credit_calculator = CreditCalculator(
            db=self.db,
            db_path=self.db_path,
            rules=self.drl_scoring_rules,
            enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False)),
        )
        self.demo_credit_provider = DemoCreditProvider(
            credit_engine=self.credit_engine,
            enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False)),
        )
        self.rec_chip_vec_cache: Dict[str, List[float]] = {}

        # 5. Load & embed active events from central DB
        self.dual_batch_events: List[Dict[str, Any]] = []
        self.dual_classification_by_post_id: Dict[str, Dict[str, Any]] = {}
        self.dual_classification_by_event_id: Dict[int, Dict[str, Any]] = {}
        self.dual_query_vectors_by_post_id: Dict[str, List[float]] = {}
        self.dual_multi_vectors_by_post_id: Dict[str, Dict[str, List[float]]] = {}
        self.dual_last_vector_routing: Dict[str, str] = {}
        self.dual_embeddings_reused: bool = False
        self.rec_candidates: List[Any] = []
        self._pool_dirty: bool = False

        self._load_dual_branch_batch_from_db(
            write_back_db=write_back_db,
            write_output_files=write_output_files,
        )

        # Keep candidate pool synchronized in-process when EXT/CLF/CRD mutate the DB
        self._unsubscribe_cls_signal = signal_bus.subscribe(
            SIGNAL_CLASSIFICATION_COMPLETED,
            self._on_downstream_db_mutated,
        )
        self._unsubscribe_crd_signal = signal_bus.subscribe(
            SIGNAL_CREDIT_COMPLETED,
            self._on_downstream_db_mutated,
        )
        self._unsubscribe_credit_bridge = connect_classifier_to_credit(db=self.db, bus=signal_bus)

    def close(self) -> None:
        """Unsubscribe signal bus listeners registered by this service instance."""
        for unsub_name in (
            "_unsubscribe_cls_signal",
            "_unsubscribe_crd_signal",
            "_unsubscribe_credit_bridge",
        ):
            unsub = getattr(self, unsub_name, None)
            if callable(unsub):
                try:
                    unsub()
                except Exception:
                    pass
                setattr(self, unsub_name, None)

    def _on_downstream_db_mutated(
        self, sig: Optional[ClassificationCompletedSignal | CreditCompletedSignal] = None
    ) -> None:
        if sig is not None and getattr(sig, "db", None) is not None and sig.db is not self.db:
            return
        self._pool_dirty = True

    def _ensure_fresh_pool(self) -> None:
        if self._pool_dirty:
            self._pool_dirty = False
            self._reload_recommendation_pool_from_db()

    def _handle_extraction_signal(self, sig: Optional[ExtractionCompletedSignal] = None) -> Dict[str, Any]:
        """Re-query central DB, classify unclassified/active events, update `min_credit`, and refresh Rec pool."""
        return self._load_dual_branch_batch_from_db(
            only_unclassified=False,
            write_back_db=True,
            write_output_files=True,
        )

    def _reload_recommendation_pool_from_db(self) -> None:
        """Build Recommendation candidate pool from central DB using 4-field passage embeddings."""
        self.rec_candidates = load_recommendation_candidate_pool_from_db(
            db=self.db,
            db_path=self.db_path,
            embedder=self.embedder,
            classification_by_event_id=self.dual_classification_by_event_id,
            exclude_cancelled=True,
            rec_embeddings_path=self.rec_embeddings_path,
            rec_metadata_path=self.rec_metadata_path,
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
            db=self.db,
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

        if write_back_db:
            update_missing_min_credits(db=self.db)

        self._pool_dirty = False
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
        db_label = "postgresql" if self.db.is_postgres else self.db_path.name
        return {
            "enabled": True,
            "source_mode": "database",
            "db_path": db_label,
            "algorithm": self.dual_algorithm_name,
            "registered_algorithms": self.dual_registry.list_algorithms(),
            "parameter_status": "provisional_not_evaluated",
            "sample_reference_count": self.dual_sample_retriever.eligible_count,
            "rubric_stage1_count": len(self.dual_rubric_retriever.eligible_stage1_groups),
            "rubric_total_prototypes": int(len(self.dual_assets.rubric_branch.metadata)),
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
        self._ensure_fresh_pool()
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
        """Re-run 3-vector ClassificationPipeline directly on central DB and refresh Rec pool."""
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
            "all_checks_passed": bool(result.get("asset_validation_passed", True)),
            "dual_branch_events": self.get_dual_branch_events(),
        }

    def run_dual_branch_pipeline_from_db(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        res = self.run_dual_branch_pipeline(payload)
        res["events"] = list(self.dual_batch_events)
        return res

    def inspect_classify(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Run Dual-Branch Hierarchical 2-Stage kNN + Stage-wise Fusion + Module 6 estimation."""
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
        credit_est = self.credit_engine.estimate_event_credit(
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

        return {
            "embedder_status": asdict(self.embedder_status),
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
        self._ensure_fresh_pool()
        return {
            "embedder_status": asdict(self.embedder_status),
            "dual_branch_summary": self._dual_branch_summary(),
            "dual_branch_events": self.get_dual_branch_events(),
        }

    def _build_reference_now_presets(self) -> List[Dict[str, str]]:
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

    def get_recommendation_bootstrap(self, *, preferred_user_id: Optional[str] = None) -> Dict[str, Any]:
        """Bootstrap metadata powering Client Dashboard (`DSH`) and Tab 3 / Tab 4."""
        self._ensure_fresh_pool()
        chips_raw = self.rec_config.get("interest_chips") or {}
        interest_chips = [
            {"id": str(k), "label": str(v["label"]), "text": str(v["text"])}
            for k, v in chips_raw.items()
        ]
        summary = self._dual_branch_summary()
        status_counts = summary.get("status_counts") or {}
        db_rows = fetch_events_from_db(db=self.db, exclude_cancelled=True)
        db_users = available_db_user_personas(db=self.db, config=self.rec_config)
        default_user = None
        if preferred_user_id:
            default_user = next((u for u in db_users if u["id"] == preferred_user_id), None)
        if default_user is None and db_users:
            default_user = db_users[0]

        active_group_caps = (
            dict(default_user["group_caps"])
            if default_user and default_user.get("group_caps")
            else self.demo_credit_provider.group_caps
        )
        db_label = "postgresql" if self.db.is_postgres else self.db_path.name
        return {
            "data_source": "database",
            "db_path": db_label,
            "active_user": default_user,
            "interest_chips": interest_chips,
            "db_users": db_users,
            "default_user_id": default_user["id"] if default_user else "balanced_cs1",
            "personas": [*db_users, *available_demo_personas()],
            "weight_presets": dict(self.rec_config.get("weight_presets") or {}),
            "schedule_presets": DemoScheduleProvider.available_presets(),
            "credit_presets": DemoCreditProvider.available_presets(),
            "group_caps": active_group_caps,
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

    def run_recommendation(self, payload: Dict[str, Any], *, calendar_token: Optional[Path] = None) -> Dict[str, Any]:
        """Execute `SCH(U) -> CRD(U) -> RCM(U)` pipeline strictly on the central DB."""
        req = dict(payload or {})
        if bool(req.get("refresh_db", False)):
            self._load_dual_branch_batch_from_db(write_back_db=True, write_output_files=True)
        else:
            self._ensure_fresh_pool()

        result = run_recommendation_demo(
            req,
            candidates=self.rec_candidates,
            sample_embeddings=self.dual_assets.sample_branch.embeddings,
            embedder=self.embedder,
            credit_provider=self.credit_calculator,
            config=self.rec_config,
            chip_vec_cache=self.rec_chip_vec_cache,
            db=self.db,
            calendar_token=calendar_token,
        )
        result["pipeline_summary"]["data_source"] = "database"
        result["pipeline_summary"]["db_path"] = "postgresql" if self.db.is_postgres else self.db_path.name
        return result

    def run_mmr_selection(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Dedicated P7 MMR Selector execution on the central DB."""
        req = dict(payload or {})
        mmr_cfg = dict(req.get("mmr") or {})
        mmr_cfg["enabled"] = True
        req["mmr"] = mmr_cfg
        return self.run_recommendation(req)

    # ------------------------------------------------------------------
    # Benchmark 3x3 & DRL Scoring Rules Inspector API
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

        excl_rows = self._read_csv_dicts(
            run_dir / "cohort_exclusion_report.csv",
            string_cols=("record_id", "Ma_Muc", "exclusion_reason"),
        )
        excl_by_reason: Dict[str, int] = {}
        for er in excl_rows:
            rsn = str(er.get("exclusion_reason") or "unknown")
            excl_by_reason[rsn] = excl_by_reason.get(rsn, 0) + 1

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


def get_prototype_service() -> PrototypeService:
    """Thread-safe lazy singleton returning the unified `PrototypeService`."""
    global _SHARED_PROTOTYPE_SERVICE
    if _SHARED_PROTOTYPE_SERVICE is not None:
        return _SHARED_PROTOTYPE_SERVICE
    with _SERVICE_LOCK:
        if _SHARED_PROTOTYPE_SERVICE is None:
            _SHARED_PROTOTYPE_SERVICE = PrototypeService()
    return _SHARED_PROTOTYPE_SERVICE


def reset_prototype_service() -> None:
    """Reset cached `PrototypeService` singleton (used by isolated database unit tests)."""
    global _SHARED_PROTOTYPE_SERVICE
    with _SERVICE_LOCK:
        if _SHARED_PROTOTYPE_SERVICE is not None:
            _SHARED_PROTOTYPE_SERVICE.close()
        _SHARED_PROTOTYPE_SERVICE = None


# =========================================================================
# FastAPI Router (Client `U` Session Routes + Prototype Inspector Routes)
# =========================================================================

router = APIRouter(tags=["recommendation-and-client"])


def _serve_prototype_asset(filename: str, media_type: str) -> FileResponse:
    target = PROTOTYPE_DIR / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Prototype asset not found: {filename}")
    return FileResponse(target, media_type=media_type)


@router.get("/prototype", include_in_schema=False)
@router.get("/prototype/", include_in_schema=False)
@router.get("/prototype/index.html", include_in_schema=False)
def serve_prototype_index():
    """Serve the 4-tab Classification, Scoring & MMR Inspector on the unified server."""
    return _serve_prototype_asset("index.html", "text/html; charset=utf-8")


@router.get("/styles.css", include_in_schema=False)
@router.get("/prototype/styles.css", include_in_schema=False)
def serve_prototype_css():
    return _serve_prototype_asset("styles.css", "text/css; charset=utf-8")


@router.get("/app.js", include_in_schema=False)
@router.get("/prototype/app.js", include_in_schema=False)
def serve_prototype_js():
    return _serve_prototype_asset("app.js", "application/javascript; charset=utf-8")


# --- Authenticated Student / Client (`U`) Endpoints (`/api/client/*`) ---


@router.get("/api/client/bootstrap")
async def api_client_bootstrap(user: User = Depends(require_current_user)):
    """Bootstrap recommendation & rubric metadata bound to the logged-in user (`rss_user_session`)."""
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_recommendation_bootstrap, preferred_user_id=user.user_id)


@router.post("/api/client/recommend")
async def api_client_recommend(
    request: Request,
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Run `SCH(U) -> CRD(U) -> RCM(U)` in-memory for the logged-in user (never persists `.ics`/calendar)."""
    req = dict(payload or {})
    req["use_db_user"] = True
    req["user_id"] = user.user_id
    req.pop("persona_id", None)
    if "mmr" not in req:
        req["mmr"] = {"enabled": True}
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        from src.backend.google_web import credential

        token = credential(request)
        if token is not None:
            return await asyncio.to_thread(svc.run_recommendation, req, calendar_token=token)
        return await asyncio.to_thread(svc.run_recommendation, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/client/mmr")
async def api_client_mmr(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Run dedicated `P7 MMR` selection bound to the logged-in user."""
    req = dict(payload or {})
    req["use_db_user"] = True
    req["user_id"] = user.user_id
    req.pop("persona_id", None)
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_mmr_selection, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/client/inbox")
async def api_client_forward_email(
    body: EmailIngestRequest,
    user: User = Depends(require_current_user),
):
    """Allow an authenticated student to forward an event-related email (`ING(S)` shallow dedup -> `EXT(S)`)."""
    if not body.content or not body.content.strip():
        raise HTTPException(status_code=400, detail="Email content must not be empty.")

    result = await asyncio.to_thread(
        ingest_email_message,
        content=body.content,
        subject=body.subject,
        client_id=user.username or user.user_id,
        message_id=body.message_id,
        sender=body.sender or user.email,
        received_at=body.received_at,
        media_urls=body.media_urls,
    )
    await manager.broadcast_to_all({"event": "inbox_updated", "result": result, "refresh_tree": True})
    if result.get("is_updated") and result.get("event"):
        await manager.broadcast_event_updated(result["event"], result.get("changes"))
    return result


# --- Unified Classification & Recommendation Endpoints (`/api/*`) ---


@router.get("/api/bootstrap")
async def api_prototype_bootstrap():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.bootstrap_payload)


@router.get("/api/dual-branch/events")
async def api_dual_branch_events():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_dual_branch_events)


@router.get("/api/recommendation/bootstrap")
async def api_recommendation_bootstrap(request: Request):
    user = get_current_user_optional(request)
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(
        svc.get_recommendation_bootstrap,
        preferred_user_id=user.user_id if user else None,
    )


@router.post("/api/classify")
async def api_inspect_classify(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.inspect_classify, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/dual-branch/run")
async def api_run_dual_branch(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_dual_branch_pipeline, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/dual-branch/run-db")
async def api_run_dual_branch_db(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_dual_branch_pipeline_from_db, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/signals/extraction-completed")
async def api_signal_extraction_completed(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    res = await asyncio.to_thread(
        svc.run_dual_branch_pipeline_from_db,
        {"write_back_db": True, "write_output_files": True},
    )
    return {"status": "ok", "signal_received": SIGNAL_EXTRACTION_COMPLETED, "result": res}


@router.post("/api/recommendation/run")
async def api_recommendation_run(request: Request, body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        from src.backend.google_web import credential

        user = get_current_user_optional(request)
        if (user and body.get("user_id") in (None, "", user.user_id)
                and body.get("persona_id") in (None, "", user.user_id)):
            token = credential(request)
            if token is not None:
                req = {**body, "user_id": user.user_id, "use_db_user": True}
                return await asyncio.to_thread(svc.run_recommendation, req, calendar_token=token)
        return await asyncio.to_thread(svc.run_recommendation, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/recommendation/mmr")
async def api_recommendation_mmr(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_mmr_selection, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/benchmark/runs")
async def api_benchmark_runs():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.list_benchmark_runs)


@router.get("/api/benchmark/run")
async def api_benchmark_run_detail(run_id: Optional[str] = Query(default=None)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.get_benchmark_run_detail, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/scoring/rules")
async def api_scoring_rules():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_scoring_rules_summary)


@router.post("/api/scoring/event")
async def api_score_event(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.score_event, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/scoring/complete")
async def api_complete_event_subscription(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.complete_event_subscription, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
