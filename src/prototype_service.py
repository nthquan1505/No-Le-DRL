"""Unified FastAPI-free backend service for No-Le-DRL (`CLF`, `SCH`, `CRD`, `RCM`, `P7 Planner`, `P8 Explain`).

Shared by both:
- `src/backend/recommendation_controller.py` (unified FastAPI server `server.py` on `:8000`)
- `app.py` (lightweight HTTP handler `make_handler` & backward-compatible facade)
"""

from __future__ import annotations

import csv
from dataclasses import asdict
import json
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from configs.model_config import MODEL_DEVICE, MODEL_ID, PROJECT_ROOT
from database import DRLDatabaseManager, get_drl_db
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
from src.db_event_adapter import fetch_events_from_db, fetch_user_from_db
from src.embedder import BaseEmbedder, EmbedderStatus, create_embedder
from src.recommendation import (
    DEMO_PERSONAS,
    HAS_ORTOOLS,
    REC_EMBEDDING_FIELDS,
    VALID_PLANNER_MODES,
    BehaviorSignal,
    DemoCreditProvider,
    DemoScheduleProvider,
    Explainer,
    MMRConfig,
    OnboardingInput,
    PlannerConfig,
    RecProfileStore,
    UserProfileManager,
    UserProfileState,
    available_db_user_personas,
    available_demo_personas,
    compute_declared_signature,
    load_recommendation_candidate_pool_from_db,
    load_recommendation_config,
    parse_reference_now,
    resolve_effective_deadline,
    run_recommendation_demo,
    run_weekly_planner,
)
from src.recommendation.pipeline import (
    DEFAULT_REC_EMB_PATH,
    DEFAULT_REC_META_PATH,
    _serialize_db_user_record,
)
from src.recommendation.user_profile import VALID_BEHAVIOR_ACTIONS, resolve_interest_chip_id
from src.schemas import EventNormalized, ScoringWeights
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
    signal_bus,
)
from src.vector_ops import l2_norm, l2_normalize
import threading

PROTOTYPE_DIR = PROJECT_ROOT / "prototype"
CLASSIFICATION_CONFIG_PATH = PROJECT_ROOT / "configs" / "classification_config.yaml"
BENCHMARK_RUNS_DIR = PROJECT_ROOT / "outputs" / "benchmark_3x3_v2" / "runs"

_EMBEDDER_LOCK = threading.Lock()
_SHARED_EMBEDDER: Optional[BaseEmbedder] = None
_SHARED_EMBEDDER_STATUS: Optional[EmbedderStatus] = None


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
    """Unified backend service for DB-backed Classification, Schedule (`SCH`), Credit (`CRD`), Scoring, MMR, Planner & Explain."""

    def __init__(
        self,
        *,
        db: Optional[DRLDatabaseManager] = None,
        db_path: Optional[Union[str, Path]] = None,
        embedder: Optional[BaseEmbedder] = None,
        embedder_status: Optional[EmbedderStatus] = None,
        write_back_db: bool = False,
        write_output_files: bool = False,
        profile_db_path: Optional[Union[str, Path]] = None,
        profile_store: Optional[RecProfileStore] = None,
    ) -> None:
        # 1. Unified shared E5 embedder (384d L2-normalized)
        if embedder is not None and embedder_status is not None:
            self.embedder = embedder
            self.embedder_status = embedder_status
        else:
            self.embedder, self.embedder_status = get_shared_embedder()

        # 2. Bind to central database (`DRL_DATABASE_URL` PostgreSQL or local `drl_database.db` SQLite)
        resolved_init_db_path = Path(db_path) if db_path is not None else None
        self.db: Optional[DRLDatabaseManager] = (
            db
            if db is not None
            else (
                get_drl_db(db_path=resolved_init_db_path)
                if resolved_init_db_path is not None
                else get_drl_db()
            )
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
        self.db_path = resolved_init_db_path if resolved_init_db_path is not None else default_prod_db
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

        # 4. Recommendation Subsystem (`SCH` + `CRD` + `RCM` P4/P5/P6/P7 MMR & Planner + P8 EXPLAIN)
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
        self._sample_embeddings: np.ndarray = self.dual_assets.sample_branch.embeddings
        self.profile_manager = UserProfileManager(embedder=self.embedder, config=self.rec_config)
        self.profile_store = (
            profile_store
            if profile_store is not None
            else (
                RecProfileStore(profile_db_path)
                if profile_db_path is not None
                else RecProfileStore(db_path=self.db_path, db=self.db)
            )
        )
        explain_cfg = self.rec_config.get("explain") or {}
        self.explainer: Optional[Explainer] = (
            Explainer(explain_config=explain_cfg)
            if bool(explain_cfg.get("enabled", True))
            else None
        )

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

    @classmethod
    def from_recommendation_components(
        cls,
        *,
        embedder: Any,
        rec_candidates: List[Any],
        sample_embeddings: np.ndarray,
        profile_store: RecProfileStore,
        rec_config: Optional[Dict[str, Any]] = None,
        credit_provider: Optional[DemoCreditProvider] = None,
        explainer: Optional[Explainer] = None,
        db_path: Optional[Union[str, Path]] = None,
    ) -> "PrototypeService":
        """Build an isolated recommendation-only service (e.g. for fast unit/E2E tests)."""
        svc = cls.__new__(cls)
        svc.db = None
        svc._pool_dirty = False
        svc.embedder = embedder
        svc.rec_config = rec_config if rec_config is not None else load_recommendation_config()
        pen_cfg = (svc.rec_config.get("scoring") or {}).get("penalty_mandatory") or {}
        svc.demo_credit_provider = (
            credit_provider
            if credit_provider is not None
            else DemoCreditProvider(
                enable_item_2_2_penalty_link=bool(pen_cfg.get("enable_item_2_2_penalty_link", False))
            )
        )
        svc.credit_calculator = svc.demo_credit_provider
        svc.rec_chip_vec_cache = {}
        svc.rec_candidates = list(rec_candidates)
        svc._sample_embeddings = sample_embeddings
        svc.profile_manager = UserProfileManager(embedder=svc.embedder, config=svc.rec_config)
        svc.profile_store = profile_store
        explain_cfg = svc.rec_config.get("explain") or {}
        if explainer is not None:
            svc.explainer = explainer
        elif bool(explain_cfg.get("enabled", True)):
            svc.explainer = Explainer(explain_config=explain_cfg)
        else:
            svc.explainer = None
        svc.db_path = Path(db_path) if db_path is not None else profile_store.db_path
        return svc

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
        if getattr(self, "_pool_dirty", False):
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
        db_label = "postgresql" if (self.db is not None and self.db.is_postgres) else self.db_path.name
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
        """Bootstrap metadata powering Client Dashboard (`DSH`), Tab 3/4, and Planner P7."""
        has_full_db = (
            hasattr(self, "dual_assets")
            and hasattr(self, "dual_batch_events")
            and getattr(self, "db", None) is not None
        )
        if has_full_db:
            self._ensure_fresh_pool()

        chips_raw = self.rec_config.get("interest_chips") or {}
        interest_chips = [
            {"id": str(k), "label": str(v["label"]), "text": str(v["text"])}
            for k, v in chips_raw.items()
        ]

        if has_full_db:
            summary = self._dual_branch_summary()
            status_counts = summary.get("status_counts") or {}
            sample_emb_count = int(self.dual_assets.sample_branch.embeddings.shape[0])
            db_rows = fetch_events_from_db(db=self.db, exclude_cancelled=True)
            db_active_count = len(db_rows)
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
        else:
            status_counts = {}
            for cand in self.rec_candidates:
                st = str((cand.classification or {}).get("status") or "")
                status_counts[st] = status_counts.get(st, 0) + 1
            sample_emb_count = (
                int(self._sample_embeddings.shape[0])
                if getattr(self, "_sample_embeddings", None) is not None
                else 0
            )
            db_active_count = len(self.rec_candidates)
            db_users = []
            default_user = None
            active_group_caps = self.demo_credit_provider.group_caps
            db_label = self.db_path.name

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
            "planner_defaults": PlannerConfig.from_config(self.rec_config).to_dict(),
            "planner_modes": list(VALID_PLANNER_MODES),
            "planner_has_ortools": bool(HAS_ORTOOLS),
            "pool_stats": {
                "total_events": len(self.rec_candidates),
                "predicted_count": int(status_counts.get("PREDICTED", 0)),
                "needs_review_count": int(status_counts.get("NEEDS_REVIEW", 0)),
                "no_match_count": int(status_counts.get("NO_MATCH", 0)),
                "sample_embeddings_count": sample_emb_count,
                "db_active_events_count": db_active_count,
            },
        }

    def _resolve_declared_onboarding(
        self,
        req: Dict[str, Any],
    ) -> Tuple[str, str, List[str], Optional[str], OnboardingInput]:
        """Resolve preset-only cold-start onboarding fields and signature inputs (D-P8-11)."""
        persona_id = str(req.get("persona_id") or "").strip()
        base = dict(DEMO_PERSONAS[persona_id]) if persona_id in DEMO_PERSONAS else {}

        def _pick(key: str, default: Any) -> Any:
            if key in req and req[key] is not None:
                return req[key]
            if key in base:
                return base[key]
            return default

        user_id = str(_pick("user_id", persona_id or "demo_sv_01")).strip() or "demo_sv_01"

        presets_cfg = self.rec_config.get("weight_presets") or {}
        raw_preset = str(_pick("weight_preset", "balanced")).strip()
        if raw_preset in presets_cfg:
            resolved_preset = raw_preset
        elif "balanced" in presets_cfg:
            resolved_preset = "balanced"
        else:
            resolved_preset = next(iter(presets_cfg.keys()), "balanced")

        chips_cfg = self.rec_config.get("interest_chips") or {}
        raw_chips = list(_pick("interest_chips", ["it_ai", "academic_nckh"]))
        valid_chips: List[str] = []
        for raw_c in raw_chips:
            clean_c = str(raw_c).strip()
            if not clean_c:
                continue
            canon_c = resolve_interest_chip_id(clean_c, self.rec_config)
            target_c = canon_c if canon_c and canon_c in chips_cfg else (clean_c if clean_c in chips_cfg else None)
            if target_c and target_c not in valid_chips:
                valid_chips.append(target_c)

        raw_free = _pick("free_text", "")
        clean_free = str(raw_free or "").strip() or None

        max_budget_raw = (
            req["max_budget_vnd"] if "max_budget_vnd" in req else _pick("max_budget_vnd", 30000)
        )
        max_budget_vnd = None if max_budget_raw in ("", None) else max(0, int(max_budget_raw))
        max_travel_raw = _pick("max_travel_min", 45)
        max_travel_min = None if max_travel_raw in ("", None) else max(0, int(max_travel_raw))
        target_total = float(_pick("target_total", 85.0))
        target_by_group_raw = _pick("target_by_group", {}) or {}
        target_by_group = {
            str(k): max(0.0, float(v))
            for k, v in dict(target_by_group_raw).items()
            if v is not None
        }

        onboarding = OnboardingInput(
            user_id=user_id,
            interest_chips=valid_chips,
            free_text=clean_free,
            weight_preset=resolved_preset,
            custom_weights=None,
            target_total=target_total,
            target_by_group=target_by_group,
            cohort=str(_pick("cohort", "")).strip() or None,
            faculty=str(_pick("faculty", "")).strip() or None,
            class_id=str(_pick("class_id", "")).strip() or None,
            home_campus=str(_pick("home_campus", "cs1_nvc")).strip() or None,
            max_budget_vnd=max_budget_vnd,
            max_travel_min=max_travel_min,
        )
        return user_id, resolved_preset, valid_chips, clean_free, onboarding

    def _format_profile_learning(
        self,
        state: UserProfileState,
        *,
        profile_reset_reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Serialize `profile_learning` summary per §7 (C3b: `attribution_summary`)."""
        ordered_buckets = sorted(
            state.weight_attribution.items(),
            key=lambda kv: (
                kv[0] in ("adjust", "manual_override"),
                -max((abs(x) for x in kv[1].acc), default=0.0),
                kv[0],
            ),
        )
        attribution_summary = [
            {
                "bucket": str(bucket),
                "count": int(entry.count),
                "acc": [round(float(x), 6) for x in entry.acc],
                "last_example_event_id": entry.last_example_event_id,
                "last_example_title": entry.last_example_title,
            }
            for bucket, entry in ordered_buckets
        ]
        return {
            "user_id": state.profile.user_id,
            "current_weights": state.profile.weights.to_dict(),
            "declared_weights": state.declared_weights.to_dict(),
            "weight_preset": state.weight_preset,
            "behavior_count": int(state.behavior_count),
            "declared_blend_beta": round(
                self.profile_manager.compute_effective_blend_weight(state.u_learned_accum),
                4,
            ),
            "attribution_summary": attribution_summary,
            "profile_reset_reason": profile_reset_reason,
        }

    def sync_db_user_profile(
        self,
        user_id: str,
        *,
        reset_current_weights: bool = False,
    ) -> Optional[UserProfileState]:
        """Initialize or selectively refresh a DB student's P4 profile while preserving learned behavior."""
        uid = str(user_id or "").strip()
        if not uid:
            return None
        db_handle = getattr(self, "db", None)
        u_row = fetch_user_from_db(uid, db=db_handle, db_path=self.db_path)
        if u_row is None:
            return None

        serialized = _serialize_db_user_record(
            u_row,
            db=db_handle,
            db_path=self.db_path,
            config=self.rec_config,
        )
        chips = list(serialized.get("interest_chips") or [])
        fmt_chips = list(serialized.get("format_chips") or [])
        free_text = serialized.get("free_text")
        decl_weights = ScoringWeights(**serialized["weights"])
        declared_sig = compute_declared_signature("custom", chips + fmt_chips, free_text)

        loaded = self.profile_store.load_state(uid)
        if loaded is None:
            onboarding = OnboardingInput(
                user_id=uid,
                interest_chips=chips,
                format_chips=fmt_chips,
                free_text=free_text,
                weight_preset="custom",
                custom_weights=decl_weights,
                target_total=float(serialized.get("target_total") or 80.0),
                target_by_group=dict(serialized.get("target_by_group") or {}),
                cohort=serialized.get("cohort"),
                faculty=serialized.get("faculty"),
                home_campus=serialized.get("home_campus"),
                max_budget_vnd=serialized.get("max_budget_vnd"),
                max_travel_min=serialized.get("max_travel_min"),
            )
            state = self.profile_manager.create_cold_start_profile(onboarding)
        else:
            state = loaded[0]
            self.profile_manager.update_declared_preferences(
                state,
                interest_chips=chips,
                format_chips=fmt_chips,
                free_text=free_text or "",
                declared_weights=decl_weights,
                weight_preset="custom",
                reset_current_weights=reset_current_weights,
                target_total=float(serialized.get("target_total") or 80.0),
                cohort=serialized.get("cohort"),
                faculty=serialized.get("faculty"),
                home_campus=serialized.get("home_campus"),
            )

        self.profile_store.save_state(state, declared_sig)
        return state

    def run_recommendation(
        self,
        payload: Dict[str, Any],
        *,
        calendar_token: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Execute `SCH(U) -> CRD(U) -> RCM(U)` pipeline (P4/P5/P6/P7 MMR/P8 EXPLAIN)."""
        req = dict(payload or {})
        if bool(req.get("refresh_db", False)) and hasattr(self, "dual_assets"):
            self._load_dual_branch_batch_from_db(write_back_db=True, write_output_files=True)
        elif getattr(self, "db", None) is not None:
            self._ensure_fresh_pool()

        default_use_learned = not bool(req.get("use_db_user", False))
        use_learned = bool(req.get("use_learned_profile", default_use_learned))
        profile_state: Optional[UserProfileState] = None
        profile_reset_reason: Optional[str] = None

        if use_learned:
            if bool(req.get("use_db_user", False)) and req.get("user_id"):
                uid = str(req["user_id"]).strip()
                loaded = self.profile_store.load_state(uid)
                if loaded is None:
                    profile_state = self.sync_db_user_profile(uid)
                    profile_reset_reason = "created" if profile_state is not None else None
                else:
                    profile_state = loaded[0]
                    profile_reset_reason = None
            else:
                user_id, resolved_preset, valid_chips, clean_free, onboarding = (
                    self._resolve_declared_onboarding(req)
                )
                declared_sig = compute_declared_signature(resolved_preset, valid_chips, clean_free)
                loaded = self.profile_store.load_state(user_id)
                if loaded is None:
                    profile_state = self.profile_manager.create_cold_start_profile(onboarding)
                    self.profile_store.save_state(profile_state, declared_sig)
                    profile_reset_reason = "created"
                elif loaded[1] != declared_sig:
                    # D-P8-11: declared preset/chips/free_text changed -> full profile reset
                    profile_state = self.profile_manager.create_cold_start_profile(onboarding)
                    self.profile_store.save_state(profile_state, declared_sig)
                    profile_reset_reason = "declared_changed"
                else:
                    profile_state = loaded[0]
                    profile_reset_reason = None

            if profile_state is not None:
                req["user_id"] = profile_state.profile.user_id
                req["weight_preset"] = profile_state.weight_preset

        demo_kwargs: Dict[str, Any] = {
            "candidates": self.rec_candidates,
            "sample_embeddings": self._sample_embeddings,
            "embedder": self.embedder,
            "credit_provider": self.credit_calculator,
            "config": self.rec_config,
            "chip_vec_cache": self.rec_chip_vec_cache,
            "calendar_token": calendar_token,
            "profile_state": profile_state,
            "explainer": self.explainer,
        }
        if getattr(self, "db", None) is not None:
            demo_kwargs["db"] = self.db

        result = run_recommendation_demo(req, **demo_kwargs)
        result["pipeline_summary"]["data_source"] = "database"
        result["pipeline_summary"]["db_path"] = (
            "postgresql"
            if (getattr(self, "db", None) is not None and self.db.is_postgres)
            else self.db_path.name
        )
        if profile_state is not None:
            result["profile_learning"] = self._format_profile_learning(
                profile_state,
                profile_reset_reason=profile_reset_reason,
            )
        else:
            p_used = result["profile_used"]
            result["profile_learning"] = {
                "user_id": p_used["user_id"],
                "current_weights": dict(p_used["weights"]),
                "declared_weights": dict(p_used["weights"]),
                "weight_preset": p_used["weight_preset"],
                "behavior_count": 0,
                "attribution_summary": [],
                "profile_reset_reason": None,
            }
        return result

    def run_mmr_selection(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Dedicated P7 MMR Selector endpoint (`POST /api/recommendation/mmr`)."""
        req = dict(payload or {})
        mmr_cfg = dict(req.get("mmr") or {})
        mmr_cfg["enabled"] = True
        req["mmr"] = mmr_cfg
        return self.run_recommendation(req)

    def run_weekly_plan(
        self,
        payload: Dict[str, Any],
        *,
        calendar_token: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Dedicated P7 Weekly Schedule Planner endpoint (`POST /api/recommendation/plan` & `/api/client/plan`).

        Reads P4 profile state from `RecProfileStore` by `user_id` (matching `/run` & `/mmr`),
        hydrates real DB user profile & `event_subscription` (`registered`/`in_progress` -> `C_user`,
        `done` -> `participated_event_ids`), and runs `P4 -> SCH(U)/M4 -> CRD(U)/M6 -> P5 -> P6 -> P7 Planner`
        without MMR or P8 Explain (`D-P7P-16`). Raises `PlannerValidationError` on invalid planner inputs.
        """
        req = dict(payload or {})
        if bool(req.get("refresh_db", False)) and hasattr(self, "dual_assets"):
            self._load_dual_branch_batch_from_db(write_back_db=True, write_output_files=True)
        elif getattr(self, "db", None) is not None:
            self._ensure_fresh_pool()

        default_use_learned = not bool(req.get("use_db_user", False))
        use_learned = bool(req.get("use_learned_profile", default_use_learned))
        profile_state: Optional[UserProfileState] = None
        profile_reset_reason: Optional[str] = None

        if use_learned:
            if bool(req.get("use_db_user", False)) and req.get("user_id"):
                uid = str(req["user_id"]).strip()
                loaded = self.profile_store.load_state(uid)
                if loaded is None:
                    profile_state = self.sync_db_user_profile(uid)
                    profile_reset_reason = "created" if profile_state is not None else None
                else:
                    profile_state = loaded[0]
                    profile_reset_reason = None
            else:
                user_id, resolved_preset, valid_chips, clean_free, onboarding = (
                    self._resolve_declared_onboarding(req)
                )
                loaded = self.profile_store.load_state(user_id)
                has_declared_fields = any(
                    req.get(k) not in (None, "")
                    for k in ("weight_preset", "interest_chips", "free_text", "persona_id")
                )
                if loaded is None:
                    declared_sig = compute_declared_signature(
                        resolved_preset, valid_chips, clean_free
                    )
                    profile_state = self.profile_manager.create_cold_start_profile(onboarding)
                    self.profile_store.save_state(profile_state, declared_sig)
                    profile_reset_reason = "created"
                elif not has_declared_fields:
                    # Reuse persisted learned profile directly when caller only passes user_id
                    profile_state = loaded[0]
                    profile_reset_reason = None
                else:
                    declared_sig = compute_declared_signature(
                        resolved_preset, valid_chips, clean_free
                    )
                    if loaded[1] != declared_sig:
                        profile_state = self.profile_manager.create_cold_start_profile(onboarding)
                        self.profile_store.save_state(profile_state, declared_sig)
                        profile_reset_reason = "declared_changed"
                    else:
                        profile_state = loaded[0]
                        profile_reset_reason = None

            if profile_state is not None:
                req["user_id"] = profile_state.profile.user_id
                req["weight_preset"] = profile_state.weight_preset

        result = run_weekly_planner(
            req,
            candidates=self.rec_candidates,
            sample_embeddings=self._sample_embeddings,
            embedder=self.embedder,
            credit_provider=self.credit_calculator,
            config=self.rec_config,
            chip_vec_cache=self.rec_chip_vec_cache,
            profile_state=profile_state,
            db=getattr(self, "db", None),
            db_path=self.db_path,
            calendar_token=calendar_token,
        )
        result["pipeline_summary"]["data_source"] = "database"
        result["pipeline_summary"]["db_path"] = (
            "postgresql"
            if (getattr(self, "db", None) is not None and self.db.is_postgres)
            else self.db_path.name
        )
        if profile_state is not None:
            result["profile_learning"] = self._format_profile_learning(
                profile_state,
                profile_reset_reason=profile_reset_reason,
            )
        else:
            p_used = result["profile_used"]
            result["profile_learning"] = {
                "user_id": p_used["user_id"],
                "current_weights": dict(p_used["weights"]),
                "declared_weights": dict(p_used["weights"]),
                "weight_preset": p_used["weight_preset"],
                "behavior_count": 0,
                "attribution_summary": [],
                "profile_reset_reason": None,
            }
        return result

    def record_recommendation_behavior(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Record one user interaction (`POST /api/recommendation/behavior`) per §7."""
        req = dict(payload or {})
        user_id = str(req.get("user_id") or "").strip()
        if not user_id:
            raise ValueError("Thiếu user_id.")
        loaded = self.profile_store.load_state(user_id)
        if loaded is None and getattr(self, "db", None) is not None:
            synced = self.sync_db_user_profile(user_id)
            if synced is not None:
                loaded = self.profile_store.load_state(user_id)
        if loaded is None:
            raise ValueError(
                f"Chưa khởi tạo hồ sơ user_id='{user_id}'; hãy chạy đề xuất trước."
            )
        state, declared_sig = loaded

        event_id = str(req.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("Thiếu event_id.")
        if event_id.isdigit():
            db_prefixed = f"db_{event_id}"
            if any(str(c.event.event_id) == db_prefixed for c in self.rec_candidates):
                event_id = db_prefixed

        action = str(req.get("action") or "").strip()
        if action not in VALID_BEHAVIOR_ACTIONS:
            raise ValueError(
                f"Hành vi không hợp lệ '{action}'. Hợp lệ: {list(VALID_BEHAVIOR_ACTIONS)}."
            )

        if bool(req.get("dedup", False)):
            already_recorded = (
                (action == "save" and event_id in state.profile.saved_event_ids)
                or (action == "joined" and event_id in state.profile.participated_event_ids)
                or (action == "dismiss" and event_id in state.profile.hidden_event_ids)
                or (
                    action == "click"
                    and state.behavior_count > 0
                    and self.profile_store.has_behavior(user_id, event_id, "click")
                )
            )
            if already_recorded:
                return {
                    "profile_learning": self._format_profile_learning(state, profile_reset_reason=None),
                    "weights_changed": False,
                    "deduplicated": True,
                    "log_id": None,
                }

        raw_reason = req.get("dismiss_reason")
        clean_reason = str(raw_reason).strip() if raw_reason not in (None, "") else None
        boosts_map = (
            ((self.rec_config.get("profile") or {}).get("weight_adaptation") or {}).get(
                "dismiss_reason_boosts"
            )
            or {}
        )
        valid_reasons = set(boosts_map.keys())
        if clean_reason is not None and clean_reason not in valid_reasons:
            raise ValueError(
                f"dismiss_reason không hợp lệ '{clean_reason}'. "
                f"Hợp lệ: {sorted(valid_reasons)}."
            )

        raw_sc = req.get("score_components")
        score_components: Optional[Dict[str, float]] = None
        if raw_sc is not None:
            if not isinstance(raw_sc, dict):
                raise ValueError("score_components phải là object hoặc null.")
            score_components = {str(k): float(v) for k, v in raw_sc.items()}

        event_vec: Optional[List[float]] = None
        fallback_title: Optional[str] = None
        for cand in self.rec_candidates:
            if str(cand.event.event_id) == event_id:
                event_vec = cand.event_vec
                fallback_title = cand.event.title
                break
        event_title = str(req.get("event_title") or "").strip() or fallback_title

        weights_before = state.profile.weights.to_dict()
        updates_before = state.weight_update_count

        signal = BehaviorSignal(
            event_id=event_id,
            action=action,
            event_vector=event_vec,
            score_components=score_components,
            dismiss_reason=clean_reason,
            event_title=event_title,
        )
        self.profile_manager.record_behavior(state, signal)

        weights_after = state.profile.weights.to_dict()
        weights_changed = state.weight_update_count > updates_before

        self.profile_store.save_state(state, declared_sig)
        log_id = self.profile_store.append_behavior(
            user_id=user_id,
            event_id=event_id,
            action=action,
            dismiss_reason=clean_reason,
            score_components=score_components,
            weights_before=weights_before,
            weights_after=weights_after,
        )
        return {
            "profile_learning": self._format_profile_learning(state, profile_reset_reason=None),
            "weights_changed": weights_changed,
            "log_id": log_id,
        }

    def reset_recommendation_profile(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Reset learned behavior back to declared weights (`POST /api/recommendation/profile/reset`)."""
        req = dict(payload or {})
        user_id = str(req.get("user_id") or "").strip()
        if not user_id:
            raise ValueError("Thiếu user_id.")
        loaded = self.profile_store.load_state(user_id)
        if loaded is None:
            raise ValueError(
                f"Chưa khởi tạo hồ sơ user_id='{user_id}'; hãy chạy đề xuất trước."
            )
        state, declared_sig = loaded
        self.profile_manager.reset_learned_behavior(state)
        self.profile_store.clear_behaviors(user_id)
        self.profile_store.save_state(state, declared_sig)
        return {
            "profile_learning": self._format_profile_learning(state, profile_reset_reason=None),
        }

    def revert_recommendation_behavior(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Revert behavior(s) for `(user_id, event_id)` and replay remaining logs from declared baseline."""
        req = dict(payload or {})
        user_id = str(req.get("user_id") or "").strip()
        if not user_id:
            raise ValueError("Thiếu user_id.")

        raw_eid = str(req.get("event_id") or "").strip()
        if not raw_eid:
            raise ValueError("Thiếu event_id.")

        raw_actions = req.get("actions")
        if raw_actions is None:
            single_action = str(req.get("action") or "").strip()
            actions_list = [single_action] if single_action else []
        elif isinstance(raw_actions, (list, tuple, set)):
            actions_list = [str(a).strip() for a in raw_actions if str(a).strip()]
        else:
            raise ValueError("actions phải là danh sách chuỗi hành vi hợp lệ.")

        if not actions_list:
            raise ValueError("Thiếu action hoặc actions cần hoàn tác.")
        for act in actions_list:
            if act not in VALID_BEHAVIOR_ACTIONS:
                raise ValueError(
                    f"Hành vi không hợp lệ '{act}'. Hợp lệ: {list(VALID_BEHAVIOR_ACTIONS)}."
                )

        loaded = self.profile_store.load_state(user_id)
        if loaded is None:
            return {
                "ok": True,
                "reverted_count": 0,
                "weights_changed": False,
                "profile_learning": None,
                "hidden_event_ids": [],
                "saved_event_ids": [],
                "participated_event_ids": [],
            }

        state, declared_sig = loaded

        candidate_ids_to_match = {raw_eid}
        if raw_eid.isdigit():
            candidate_ids_to_match.add(f"db_{raw_eid}")
        elif raw_eid.startswith("db_") and raw_eid[3:].isdigit():
            candidate_ids_to_match.add(raw_eid[3:])

        weights_before = state.profile.weights.to_dict()

        deleted_count = 0
        for match_eid in sorted(candidate_ids_to_match):
            deleted_count += self.profile_store.delete_behaviors(
                user_id, match_eid, actions_list
            )

        action_set = set(actions_list)
        preserved_hidden = [
            eid
            for eid in state.profile.hidden_event_ids
            if not ("dismiss" in action_set and eid in candidate_ids_to_match)
        ]
        preserved_saved = [
            eid
            for eid in state.profile.saved_event_ids
            if not ("save" in action_set and eid in candidate_ids_to_match)
        ]
        preserved_participated = [
            eid
            for eid in state.profile.participated_event_ids
            if not ("joined" in action_set and eid in candidate_ids_to_match)
        ]

        # Also remove from state lists even if no log row existed (e.g. legacy profiles)
        self.profile_manager.reset_learned_behavior(state)
        state.profile.hidden_event_ids = preserved_hidden
        state.profile.saved_event_ids = preserved_saved
        state.profile.participated_event_ids = preserved_participated

        cand_by_id: Dict[str, Tuple[Optional[List[float]], Optional[str]]] = {
            str(c.event.event_id): (c.event_vec, c.event.title)
            for c in self.rec_candidates
        }

        remaining_logs = self.profile_store.list_behaviors_chronological(user_id)
        for row in remaining_logs:
            r_eid = str(row["event_id"])
            ev_vec, ev_title = cand_by_id.get(r_eid, (None, None))
            sig = BehaviorSignal(
                event_id=r_eid,
                action=str(row["action"]),
                event_vector=ev_vec,
                score_components=row.get("score_components"),
                dismiss_reason=row.get("dismiss_reason"),
                event_title=ev_title,
            )
            self.profile_manager.record_behavior(state, sig)

        self.profile_store.save_state(state, declared_sig)
        weights_after = state.profile.weights.to_dict()
        weights_changed = any(
            abs(float(weights_after[k]) - float(weights_before[k])) > 1e-9
            for k in weights_before
        )
        return {
            "ok": True,
            "reverted_count": deleted_count,
            "weights_changed": weights_changed,
            "profile_learning": self._format_profile_learning(state, profile_reset_reason=None),
            "hidden_event_ids": list(state.profile.hidden_event_ids),
            "saved_event_ids": list(state.profile.saved_event_ids),
            "participated_event_ids": list(state.profile.participated_event_ids),
        }

    def get_recommendation_profile(self, user_id: str) -> Dict[str, Any]:
        """Return persisted P4 profile summary (`GET /api/recommendation/profile?user_id=...`)."""
        uid = str(user_id or "").strip()
        if not uid:
            raise ValueError("Thiếu tham số user_id.")
        loaded = self.profile_store.load_state(uid)
        if loaded is None:
            return {
                "exists": False,
                "profile_learning": None,
                "saved_event_ids": [],
                "hidden_event_ids": [],
                "participated_event_ids": [],
            }
        state, _sig = loaded
        return {
            "exists": True,
            "profile_learning": self._format_profile_learning(state, profile_reset_reason=None),
            "saved_event_ids": list(state.profile.saved_event_ids),
            "hidden_event_ids": list(state.profile.hidden_event_ids),
            "participated_event_ids": list(state.profile.participated_event_ids),
        }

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
            repo = DefaultEventRepository(db=getattr(self, "db", None), db_path=self.db_path)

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


__all__ = [
    "BENCHMARK_RUNS_DIR",
    "CLASSIFICATION_CONFIG_PATH",
    "PROTOTYPE_DIR",
    "PrototypeService",
    "SharedLazyEmbedder",
    "get_shared_embedder",
]
