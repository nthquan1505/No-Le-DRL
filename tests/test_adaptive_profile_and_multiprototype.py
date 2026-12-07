"""Tests for 9-chip ontology, neutral cold-start, dynamic beta(M) + recency decay, Mức 2 Multi-Prototype Max-Sim, and `/api/client/*` learning hooks."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from configs.model_config import EMBEDDING_DIMENSION
from database import DRLDatabaseManager
from src.backend import client_controller as client_ctrl
from src.backend import recommendation_controller as rec_ctrl
from src.embedder import BaseEmbedder
from src.model import User, require_current_user
from src.prototype_service import PrototypeService
from src.recommendation import (
    BehaviorSignal,
    DemoCreditProvider,
    DemoScheduleProvider,
    HardConstraintFilter,
    MultiCriteriaScorer,
    OnboardingInput,
    RecommendationCandidateInput,
    UserProfileManager,
    load_recommendation_config,
)
from src.recommendation.demo_profile import DemoUserProfile
from src.recommendation.pipeline import map_db_preferences_to_chips
from src.recommendation.profile_store import RecProfileStore
from src.recommendation.user_profile import resolve_format_chip_id, resolve_interest_chip_id
from src.schemas import EventNormalized, ScoringWeights


def _axis_unit_vec(axis_weights: Dict[int, float]) -> List[float]:
    v = [0.0] * EMBEDDING_DIMENSION
    for idx, w in axis_weights.items():
        v[idx] = float(w)
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


class _SemanticTopicStubEmbedder(BaseEmbedder):
    """Deterministic 384d embedder separating AI, Sports, and Languages on orthogonal axes."""

    model_version = "stub-topic-384d"

    def _encode_one(self, text: str) -> List[float]:
        low = str(text or "").lower()
        weights: Dict[int, float] = {0: 0.20}
        if any(k in low for k in ("ai", "lập trình", "agentic", "ctf", "hackathon", "it_ai", "công nghệ")):
            weights[1] = 1.0
        if any(k in low for k in ("thể thao", "bóng đá", "esports", "chạy bộ", "lunix", "kéo co")):
            weights[2] = 1.0
        if any(k in low for k in ("toeic", "ielts", "tiếng anh", "ngoại ngữ", "asean")):
            weights[3] = 1.0
        if any(k in low for k in ("tình nguyện", "hiến máu", "thiện nguyện", "mùa hè xanh")):
            weights[4] = 1.0
        if any(k in low for k in ("workshop", "tập huấn", "hội thảo", "online")):
            weights[5] = 0.5
        if len(weights) == 1:
            weights[6] = 1.0
        return _axis_unit_vec(weights)

    def encode_query(self, text: str) -> List[float]:
        return self._encode_one(text)

    def encode_passage(self, text: str) -> List[float]:
        return self._encode_one(text)

    def encode_queries(self, texts: List[str]) -> List[List[float]]:
        return [self._encode_one(t) for t in texts]

    def encode_passages(self, texts: List[str]) -> List[List[float]]:
        return [self._encode_one(t) for t in texts]


def test_nine_chip_aliases_and_neutral_cold_start() -> None:
    cfg = load_recommendation_config()
    chips = cfg.get("interest_chips") or {}
    assert set(chips.keys()) == {
        "it_ai",
        "natural_sci",
        "academic_nckh",
        "career_startup",
        "volunteer_health",
        "arts_culture",
        "sports_games",
        "language_global",
        "civic_union",
    }

    assert resolve_interest_chip_id("ai_tech", cfg) == "it_ai"
    assert resolve_interest_chip_id("AI & Công nghệ", cfg) == "it_ai"
    assert resolve_interest_chip_id("CNTT, AI & Công nghệ số", cfg) == "it_ai"
    assert resolve_interest_chip_id("soft_skills", cfg) == "career_startup"
    assert resolve_format_chip_id("Workshop / Tập huấn", cfg) == "fmt_workshop"

    faculty, mapped_topics, mapped_fmts, free_text = map_db_preferences_to_chips(
        ["Khoa Công nghệ Thông tin", "CNTT, AI & Công nghệ số", "Văn nghệ & Thể thao", "robotics"],
        ["Workshop / Tập huấn", "Cuộc thi lập trình"],
        config=cfg,
    )
    assert faculty == "Khoa Công nghệ Thông tin"
    assert mapped_topics == ["it_ai", "arts_culture"]
    assert mapped_fmts == ["fmt_workshop"]
    assert free_text is not None and "robotics" in free_text and "Cuộc thi lập trình" in free_text

    # Step D neutral cold-start when student skips onboarding (no chips/formats/free_text)
    mgr = UserProfileManager(embedder=_SemanticTopicStubEmbedder(), config=cfg)
    neutral = mgr.create_cold_start_profile(OnboardingInput(user_id="sv_skip"))
    assert neutral.u_declared is None
    assert neutral.profile.user_vec is None


def test_dynamic_blend_decay_and_recency_decay() -> None:
    cfg = load_recommendation_config()
    emb = _SemanticTopicStubEmbedder()
    mgr = UserProfileManager(embedder=emb, config=cfg)

    state = mgr.create_cold_start_profile(
        OnboardingInput(user_id="sv_dyn", interest_chips=["it_ai"])
    )
    beta_0 = mgr.compute_effective_blend_weight(state.u_learned_accum)
    assert beta_0 == 0.70

    v_sports = emb.encode_query("Giải bóng đá thể thao")
    betas: List[float] = []
    for idx in range(15):
        mgr.record_behavior(
            state,
            BehaviorSignal(event_id=f"sp_{idx}", action="joined", event_vector=v_sports),
        )
        betas.append(mgr.compute_effective_blend_weight(state.u_learned_accum))

    assert betas[0] < beta_0
    assert betas[-1] < betas[0]
    assert betas[-1] >= 0.20 - 1e-6
    # With recency decay gamma=0.92 and joined alpha=1.5, norm converges <= 1.5 / (1 - 0.92) = 18.75
    assert state.u_learned_accum is not None
    assert math.sqrt(sum(x * x for x in state.u_learned_accum)) <= (1.5 / (1.0 - 0.92)) + 1e-4


def test_multi_prototype_max_sim_prevents_centroid_dilution() -> None:
    cfg = load_recommendation_config()
    emb = _SemanticTopicStubEmbedder()
    mgr = UserProfileManager(embedder=emb, config=cfg)
    state = mgr.create_cold_start_profile(
        OnboardingInput(user_id="sv_multi", interest_chips=["it_ai", "sports_games"])
    )
    assert state.u_declared is not None

    ev_ai = EventNormalized(
        event_id="ev_ai",
        title="Cuộc thi AI & Lập trình",
        description="Agentic AI",
        start_datetime="2026-12-20T09:00:00+07:00",
        end_datetime="2026-12-20T11:00:00+07:00",
        online_mode="offline",
        location="Cơ sở 1",
    )
    ev_sp = EventNormalized(
        event_id="ev_sp",
        title="Giải bóng đá & Esports",
        description="Thể thao kéo co",
        start_datetime="2026-12-20T14:00:00+07:00",
        end_datetime="2026-12-20T16:00:00+07:00",
        online_mode="offline",
        location="Cơ sở 1",
    )
    ev_lang = EventNormalized(
        event_id="ev_lang",
        title="Thi thử TOEIC IELTS",
        description="Ngoại ngữ ASEAN",
        start_datetime="2026-12-22T09:00:00+07:00",
        end_datetime="2026-12-22T11:00:00+07:00",
        online_mode="offline",
        location="Cơ sở 1",
    )
    cands = [
        RecommendationCandidateInput(
            event=ev,
            classification={"status": "PREDICTED", "predicted_group_id": "C1", "predicted_criterion_ref": "1.9"},
            event_vec=emb.encode_passage(f"{ev.title} {ev.description}"),
        )
        for ev in (ev_ai, ev_sp, ev_lang)
    ]
    sample_embs = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in cands])

    profile = DemoUserProfile(
        user_id="sv_multi",
        interest_chips=["it_ai", "sports_games"],
        user_vec=state.profile.user_vec,
        reference_now="2026-12-01T08:00:00+07:00",
    )
    sched = DemoScheduleProvider.from_preset("light_schedule", config=cfg)
    cred = DemoCreditProvider()
    ledger = cred.build_ledger_from_group_totals(profile.current_by_group, target_total=85.0)
    shortfall = cred.compute_group_shortfall(ledger)
    elig = HardConstraintFilter(config=cfg).filter_candidates(
        cands, profile=profile, schedule_provider=sched, credit_provider=cred, ledger=ledger
    )

    scorer = MultiCriteriaScorer(config=cfg)
    scored, _ = scorer.score_candidates(
        elig.eligible,
        profile=profile,
        schedule_provider=sched,
        credit_provider=cred,
        shortfall=shortfall,
        sample_embeddings=sample_embs,
        chip_vec_cache=dict(mgr._chip_vec_cache),
        u_declared=state.u_declared,
        blend_beta=mgr.compute_effective_blend_weight(state.u_learned_accum),
    )
    by_id = {sc.scored_event.event_id: sc for sc in scored}
    assert by_id["ev_ai"].scored_event.interest > by_id["ev_lang"].scored_event.interest
    assert by_id["ev_sp"].scored_event.interest > by_id["ev_lang"].scored_event.interest
    assert by_id["ev_ai"].scored_event.interest >= 0.90
    assert by_id["ev_sp"].scored_event.interest >= 0.90


def test_profile_store_has_behavior_and_client_learning_lifecycle(tmp_path: Path) -> None:
    DRLDatabaseManager.reset_instance()
    db_path = tmp_path / "client_learn.db"
    db = DRLDatabaseManager(db_path=db_path)
    db.initialize_schema()

    db.insert_record("rubric", {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]})
    db.insert_record(
        "users",
        {
            "user_id": "U_ADAPT",
            "username": "sv_adapt",
            "school_id": 1,
            "start_year": 2025,
            "default_coordinate": "10.7629, 106.6822",
            "weights": [0.40, 0.20, 0.25, 0.15],
            "credits": [5, 0, 0, 0, 0],
            "preferred_topics": ["Khoa Công nghệ Thông tin", "CNTT, AI & Công nghệ số"],
            "preferred_formats": ["Workshop / Tập huấn"],
        },
        raise_on_error=True,
    )
    eid1 = db.insert_record(
        "events",
        {
            "title": "Hội thảo Agentic AI",
            "description": "Lập trình AI cho sinh viên CNTT",
            "category": 1,
            "min_credit": 5,
            "is_online": False,
            "is_cancelled": False,
            "topic": ["AI", "lập trình"],
            "format": ["workshop", "offline"],
            "event_start_datetime": "2026-12-20T09:00:00+07:00",
            "event_end_datetime": "2026-12-20T11:30:00+07:00",
            "registration_url": "https://forms.gle/test-ai",
        },
        raise_on_error=True,
    )
    eid2 = db.insert_record(
        "events",
        {
            "title": "Giải chạy bộ Thủ Đức",
            "description": "Thể thao xa cơ sở 1",
            "category": 3,
            "min_credit": 4,
            "is_online": False,
            "is_cancelled": False,
            "topic": ["thể thao cá nhân"],
            "format": ["giải chạy", "offline"],
            "event_start_datetime": "2026-12-22T06:00:00+07:00",
            "event_end_datetime": "2026-12-22T09:00:00+07:00",
            "location": "Cơ sở 2 Linh Trung",
        },
        raise_on_error=True,
    )
    assert eid1 is not None and eid2 is not None

    emb = _SemanticTopicStubEmbedder()
    cfg = load_recommendation_config()
    store = RecProfileStore(db=db)
    mgr = UserProfileManager(embedder=emb, config=cfg)

    svc = PrototypeService.__new__(PrototypeService)
    svc.db = db
    svc.db_path = db_path
    svc.embedder = emb
    svc.rec_config = cfg
    svc.profile_store = store
    svc.profile_manager = mgr
    svc.rec_chip_vec_cache = {}
    svc.explainer = None
    svc.credit_calculator = None
    svc.dual_assets = None

    from src.credit_calculation.credit_calculator import CreditCalculator

    svc.credit_calculator = CreditCalculator(db=db)

    def _build_cand(eid: int, title: str, desc: str, cat: int, start_iso: str, end_iso: str, reg_url: Any = None, loc: str = "Cơ sở 1") -> RecommendationCandidateInput:
        ev = EventNormalized(
            event_id=f"db_{eid}",
            title=title,
            description=desc,
            start_datetime=start_iso,
            end_datetime=end_iso,
            online_mode="offline",
            location=loc,
            registration_url=reg_url,
        )
        ref = "1.9" if cat == 1 else "3.5"
        grp = f"C{cat}"
        return RecommendationCandidateInput(
            event=ev,
            classification={"status": "PREDICTED", "predicted_group_id": grp, "predicted_criterion_ref": ref},
            event_vec=emb.encode_passage(f"{title} {desc}"),
        )

    svc.rec_candidates = [
        _build_cand(int(eid1), "Hội thảo Agentic AI", "Lập trình AI", 1, "2026-12-20T09:00:00+07:00", "2026-12-20T11:30:00+07:00", "https://forms.gle/test-ai"),
        _build_cand(int(eid2), "Giải chạy bộ Thủ Đức", "Thể thao xa cơ sở 1", 3, "2026-12-22T06:00:00+07:00", "2026-12-22T09:00:00+07:00", None, "Cơ sở 2 Linh Trung"),
    ]
    svc._sample_embeddings = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in svc.rec_candidates])
    svc._ensure_fresh_pool = lambda: None  # type: ignore[method-assign]

    app = FastAPI()
    app.include_router(client_ctrl.router)
    app.include_router(rec_ctrl.router)
    active_user = User(user_id="U_ADAPT", username="sv_adapt", school_id=1)
    app.dependency_overrides[require_current_user] = lambda: active_user

    with (
        patch.object(client_ctrl, "get_drl_db", return_value=db),
        patch.object(client_ctrl, "get_prototype_service", return_value=svc),
        patch.object(rec_ctrl, "get_prototype_service", return_value=svc),
    ):
        with TestClient(app) as client:
            # 1. Discover binds logged-in user and creates adaptive profile from DB
            r_disc = client.post("/api/client/discover", json={"reference_now": "2026-12-10T08:00:00+07:00"})
            assert r_disc.status_code == 200
            d_body = r_disc.json()
            assert d_body["count"] == 2
            assert d_body["profile_learning"]["user_id"] == "U_ADAPT"

            # 2. Silent click deduplicates on repeated clicks
            r_c1 = client.post("/api/client/behavior", json={"event_id": f"db_{eid1}", "action": "click", "score_components": {"gain": 0.6, "interest": 0.9, "fit": 0.7, "urgency": 0.3}})
            assert r_c1.status_code == 200
            assert r_c1.json()["profile_learning"]["behavior_count"] == 1
            r_c2 = client.post("/api/client/behavior", json={"event_id": f"db_{eid1}", "action": "click"})
            assert r_c2.status_code == 200
            assert r_c2.json().get("deduplicated") is True
            assert store.has_behavior("U_ADAPT", f"db_{eid1}", "click") is True

            # 3. Subscribe triggers automatic `save` learning
            r_sub = client.post("/api/client/subscriptions", json={"event_id": int(eid1), "gain": 0.7, "fit": 0.8, "interested": 0.95, "urgency": 0.4})
            assert r_sub.status_code == 200
            assert r_sub.json()["subscription_status"] == "interested"

            # 4. Partial profile edit (changing preferred_topics) preserves behavior_count & u_learned!
            r_prof = client.patch("/api/client/profile", json={"preferred_topics": ["Khoa Công nghệ Thông tin", "CNTT, AI & Công nghệ số", "Thể thao, Esports & Giải trí"]})
            assert r_prof.status_code == 200
            loaded_after_edit = store.load_state("U_ADAPT")
            assert loaded_after_edit is not None
            assert loaded_after_edit[0].behavior_count == 2
            assert loaded_after_edit[0].u_learned is not None

            # 5. Dismiss event 2 -> hidden in next /api/client/discover
            r_dis = client.post("/api/client/behavior", json={"event_id": f"db_{eid2}", "action": "dismiss", "dismiss_reason": "too_far"})
            assert r_dis.status_code == 200
            r_disc2 = client.post("/api/client/discover", json={"reference_now": "2026-12-10T08:00:00+07:00"})
            assert r_disc2.status_code == 200
            vis_ids = {int(e["event_id"]) for e in r_disc2.json()["events"]}
            assert int(eid2) not in vis_ids

            # 6. Reset clears learned weights and un-hides dismissed events
            r_rst = client.post("/api/client/profile/reset", json={})
            assert r_rst.status_code == 200
            assert r_rst.json()["profile_learning"]["behavior_count"] == 0
            r_disc3 = client.post("/api/client/discover", json={"reference_now": "2026-12-10T08:00:00+07:00"})
            assert {int(e["event_id"]) for e in r_disc3.json()["events"]} == {int(eid1), int(eid2)}

    DRLDatabaseManager.reset_instance()


def test_target_score_persistence_validation_and_sync(tmp_path: Path) -> None:
    from src.recommendation.pipeline import _serialize_db_user_record

    DRLDatabaseManager.reset_instance()
    db = DRLDatabaseManager(db_path=tmp_path / "target_score.db")
    db.initialize_schema()

    db.insert_record("rubric", {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]})
    db.insert_record(
        "users",
        {
            "user_id": "U_TARGET",
            "username": "sv_target",
            "school_id": 1,
            "start_year": 2025,
            "credits": [10, 5, 0, 0, 0],
            "weights": [0.4, 0.2, 0.25, 0.15],
        },
        raise_on_error=True,
    )

    cfg = load_recommendation_config()
    emb = _SemanticTopicStubEmbedder()
    store = RecProfileStore(db=db)
    svc = object.__new__(PrototypeService)
    svc.db = db
    svc.db_path = db.db_path
    svc.rec_config = cfg
    svc.embedder = emb
    svc.profile_store = store
    svc.profile_manager = UserProfileManager(embedder=emb, config=cfg)

    app = FastAPI()
    app.include_router(client_ctrl.router)
    active_user = User(user_id="U_TARGET", username="sv_target", school_id=1)
    app.dependency_overrides[require_current_user] = lambda: active_user

    with (
        patch.object(client_ctrl, "get_drl_db", return_value=db),
        patch.object(client_ctrl, "get_prototype_service", return_value=svc),
    ):
        with TestClient(app) as client:
            r_save = client.patch("/api/client/profile", json={"target_score": 85})
            assert r_save.status_code == 200
            dash = r_save.json()
            assert dash["user"]["target_score"] == 85
            assert dash["summary"]["target_score"] == 85
            assert dash["summary"]["points_to_target"] == 70

            row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", ("U_TARGET",), table="users")
            assert row is not None and row["target_score"] == 85
            assert _serialize_db_user_record(row, db=db, config=cfg)["target_total"] == pytest.approx(85.0)
            loaded = store.load_state("U_TARGET")
            assert loaded is not None
            assert loaded[0].profile.target_total == pytest.approx(85.0)

            for bad_val in (120, -5, "abc", True):
                r_bad = client.patch("/api/client/profile", json={"target_score": bad_val})
                assert r_bad.status_code == 400

            r_null = client.patch("/api/client/profile", json={"target_score": None})
            assert r_null.status_code == 200
            dash_null = r_null.json()
            assert dash_null["user"]["target_score"] is None
            assert dash_null["summary"]["target_score"] == 90

            # Custom DB-order weights [gain, fit, interest, urgency] map accurately to P4 ScoringWeights
            r_w = client.patch("/api/client/profile", json={"weights": [0.35, 0.25, 0.30, 0.10]})
            assert r_w.status_code == 200
            loaded_w = store.load_state("U_TARGET")
            assert loaded_w is not None
            cw = loaded_w[0].profile.weights
            assert cw.w1_gain == pytest.approx(0.35)
            assert cw.w3_fit == pytest.approx(0.25)
            assert cw.w2_interest == pytest.approx(0.30)
            assert cw.w4_urgency == pytest.approx(0.10)

    DRLDatabaseManager.reset_instance()
