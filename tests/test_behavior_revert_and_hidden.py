"""Tests for P4 behavior revert (unhide / unfollow / unregister) & `/api/client/hidden`."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from server import app
from src.model import User, require_current_user
from src.prototype_service import PrototypeService
from src.recommendation.config import load_recommendation_config
from src.recommendation.filter import RecommendationCandidateInput
from src.recommendation.profile_store import RecProfileStore, compute_declared_signature
from src.recommendation.user_profile import OnboardingInput, UserProfileManager
from src.schemas import EventNormalized


class _StubEmbedder:
    """Fast deterministic 384d embedder for offline tests."""

    def encode_query(self, text: str) -> list[float]:
        vec = [0.0] * 384
        h = sum(ord(ch) for ch in text)
        vec[h % 384] = 1.0
        vec[(h * 7 + 3) % 384] = 0.5
        return vec

    def encode_queries(self, texts: list[str]) -> list[list[float]]:
        return [self.encode_query(t) for t in texts]


def _unit_vec(idx: int) -> list[float]:
    v = [0.0] * 384
    v[idx % 384] = 1.0
    return v


def _make_lightweight_service(tmp_path: Path) -> PrototypeService:
    svc = PrototypeService.__new__(PrototypeService)
    cfg = load_recommendation_config()
    svc.rec_config = cfg
    svc.profile_manager = UserProfileManager(embedder=_StubEmbedder(), config=cfg)
    svc.profile_store = RecProfileStore(tmp_path / "store.db")
    svc.rec_candidates = [
        RecommendationCandidateInput(
            event=EventNormalized(event_id="db_101", title="Hội thảo AI"),
            classification={"status": "PREDICTED", "predicted_group_id": "C1"},
            event_vec=_unit_vec(10),
        ),
        RecommendationCandidateInput(
            event=EventNormalized(event_id="db_102", title="Chạy bộ vì cộng đồng"),
            classification={"status": "PREDICTED", "predicted_group_id": "C4"},
            event_vec=_unit_vec(20),
        ),
        RecommendationCandidateInput(
            event=EventNormalized(event_id="db_103", title="Workshop Kỹ năng mềm"),
            classification={"status": "PREDICTED", "predicted_group_id": "C3"},
            event_vec=_unit_vec(30),
        ),
    ]
    onboarding = OnboardingInput(
        user_id="sv_test",
        interest_chips=["ai_tech"],
        weight_preset="balanced",
    )
    state = svc.profile_manager.create_cold_start_profile(onboarding)
    sig = compute_declared_signature("balanced", ["ai_tech"], None)
    svc.profile_store.save_state(state, sig)
    return svc


def test_revert_dismiss_restores_declared_weights_and_clears_hidden(tmp_path: Path) -> None:
    svc = _make_lightweight_service(tmp_path)
    loaded_0 = svc.profile_store.load_state("sv_test")
    assert loaded_0 is not None
    declared_w = loaded_0[0].declared_weights.to_dict()

    res_dis = svc.record_recommendation_behavior(
        {
            "user_id": "sv_test",
            "event_id": "db_102",
            "action": "dismiss",
            "dismiss_reason": "too_far",
            "score_components": {"gain": 0.4, "interest": 0.3, "fit": 0.2, "urgency": 0.5},
            "dedup": True,
        }
    )
    assert res_dis["weights_changed"] is True
    assert res_dis["profile_learning"]["current_weights"] != declared_w

    rev = svc.revert_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_102", "action": "dismiss"}
    )
    assert rev["reverted_count"] == 1
    assert rev["weights_changed"] is True
    assert rev["hidden_event_ids"] == []
    assert rev["profile_learning"]["behavior_count"] == 0
    for k, val in declared_w.items():
        assert rev["profile_learning"]["current_weights"][k] == pytest.approx(val, abs=1e-7)

    loaded_after = svc.profile_store.load_state("sv_test")
    assert loaded_after is not None
    assert loaded_after[0].u_learned is None


def test_revert_save_and_joined_restores_declared_weights(tmp_path: Path) -> None:
    svc = _make_lightweight_service(tmp_path)
    loaded_0 = svc.profile_store.load_state("sv_test")
    assert loaded_0 is not None
    declared_w = loaded_0[0].declared_weights.to_dict()

    svc.record_recommendation_behavior(
        {
            "user_id": "sv_test",
            "event_id": "db_101",
            "action": "save",
            "score_components": {"gain": 0.9, "interest": 0.8, "fit": 0.7, "urgency": 0.3},
            "dedup": True,
        }
    )
    svc.record_recommendation_behavior(
        {
            "user_id": "sv_test",
            "event_id": "db_101",
            "action": "joined",
            "score_components": {"gain": 0.9, "interest": 0.8, "fit": 0.7, "urgency": 0.3},
            "dedup": True,
        }
    )

    rev = svc.revert_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_101", "actions": ["save", "joined"]}
    )
    assert rev["reverted_count"] == 2
    assert rev["saved_event_ids"] == []
    assert rev["participated_event_ids"] == []
    assert rev["profile_learning"]["behavior_count"] == 0
    for k, val in declared_w.items():
        assert rev["profile_learning"]["current_weights"][k] == pytest.approx(val, abs=1e-7)


def test_revert_middle_behavior_matches_fresh_replay_exactly(tmp_path: Path) -> None:
    svc_a = _make_lightweight_service(tmp_path / "a")
    svc_b = _make_lightweight_service(tmp_path / "b")

    sc1 = {"gain": 0.8, "interest": 0.9, "fit": 0.5, "urgency": 0.4}
    sc2 = {"gain": 0.3, "interest": 0.2, "fit": 0.1, "urgency": 0.7}
    sc3 = {"gain": 0.6, "interest": 0.7, "fit": 0.9, "urgency": 0.8}

    svc_a.record_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_101", "action": "save", "score_components": sc1}
    )
    svc_a.record_recommendation_behavior(
        {
            "user_id": "sv_test",
            "event_id": "db_102",
            "action": "dismiss",
            "dismiss_reason": "too_far",
            "score_components": sc2,
        }
    )
    svc_a.record_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_103", "action": "joined", "score_components": sc3}
    )
    rev_a = svc_a.revert_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_102", "action": "dismiss"}
    )

    svc_b.record_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_101", "action": "save", "score_components": sc1}
    )
    res_b = svc_b.record_recommendation_behavior(
        {"user_id": "sv_test", "event_id": "db_103", "action": "joined", "score_components": sc3}
    )

    for k, val in res_b["profile_learning"]["current_weights"].items():
        assert rev_a["profile_learning"]["current_weights"][k] == pytest.approx(val, abs=1e-9)

    st_a = svc_a.profile_store.load_state("sv_test")
    st_b = svc_b.profile_store.load_state("sv_test")
    assert st_a is not None and st_b is not None
    assert st_a[0].u_learned is not None and st_b[0].u_learned is not None
    for x, y in zip(st_a[0].u_learned, st_b[0].u_learned):
        assert x == pytest.approx(y, abs=1e-9)


def test_hidden_page_and_revert_api_routes(tmp_path: Path) -> None:
    svc = _make_lightweight_service(tmp_path)
    svc.record_recommendation_behavior(
        {
            "user_id": "sv_test",
            "event_id": "db_102",
            "action": "dismiss",
            "dismiss_reason": "not_interested",
            "score_components": {"gain": 0.4, "interest": 0.2, "fit": 0.6, "urgency": 0.5},
        }
    )
    dummy_user = User(user_id="sv_test", username="sv_test")
    client = TestClient(app)

    with patch("src.backend.page_controller.get_current_user_optional", return_value=dummy_user):
        page_resp = client.get("/client/hidden")
        assert page_resp.status_code == 200
        assert 'id="discoverSubTabHidden"' in page_resp.text
        assert 'id="hiddenFeedList"' in page_resp.text

    fake_db = SimpleNamespace(
        fetch_all=lambda q, params=(), **kw: (
            [
                {
                    "event_id": 102,
                    "title": "Chạy bộ vì cộng đồng",
                    "description": "Sự kiện thể thao",
                    "is_online": 0,
                    "category": 4,
                    "min_credit": 4,
                }
            ]
            if "FROM events" in q
            else []
        ),
        fetch_one=lambda q, params=(), **kw: (
            {
                "user_id": "sv_test",
                "username": "sv_test",
                "school_id": None,
                "credits": "[0,0,0,0,0]",
                "weights": "[0.25,0.25,0.25,0.25]",
                "preferred_topics": "[]",
                "preferred_formats": "[]",
            }
            if "FROM users" in q
            else (
                {
                    "event_id": 102,
                    "title": "Chạy bộ vì cộng đồng",
                    "description": "Sự kiện thể thao",
                    "is_online": 0,
                    "category": 4,
                    "min_credit": 4,
                    "registration_url": "https://example.com/reg",
                }
                if "FROM events WHERE event_id = ?" in q and params and int(params[0]) == 102
                else None
            )
        ),
        delete_records=lambda *a, **kw: None,
    )

    app.dependency_overrides[require_current_user] = lambda: dummy_user
    try:
        with patch("src.backend.recommendation_controller.get_prototype_service", return_value=svc), \
             patch("src.backend.client_controller.get_prototype_service", return_value=svc), \
             patch("src.backend.client_controller.get_drl_db", return_value=fake_db):
            hid_resp = client.get("/api/client/hidden")
            assert hid_resp.status_code == 200
            hid_data = hid_resp.json()
            assert hid_data["count"] == 1
            assert hid_data["events"][0]["event_id"] == 102
            assert hid_data["events"][0]["dismiss_reason"] == "not_interested"

            rev_resp = client.post(
                "/api/client/behavior/revert",
                json={"event_id": "db_102", "action": "dismiss"},
            )
            assert rev_resp.status_code == 200
            rev_data = rev_resp.json()
            assert rev_data["ok"] is True
            assert rev_data["hidden_event_ids"] == []
            assert rev_data["profile_learning"]["behavior_count"] == 0

            # Also verify DELETE /api/client/subscriptions/{id} reverts save/joined
            svc.record_recommendation_behavior(
                {
                    "user_id": "sv_test",
                    "event_id": "db_101",
                    "action": "joined",
                    "score_components": {"gain": 0.9, "interest": 0.8, "fit": 0.7, "urgency": 0.3},
                }
            )
            del_resp = client.delete("/api/client/subscriptions/101")
            assert del_resp.status_code == 200
            prof_after = svc.get_recommendation_profile("sv_test")
            assert prof_after["participated_event_ids"] == []
            assert prof_after["profile_learning"]["behavior_count"] == 0

            # Verify GET /api/client/events/{event_id} returns full event detail & 404 on unknown
            ev_resp = client.get("/api/client/events/102")
            assert ev_resp.status_code == 200
            ev_data = ev_resp.json()
            assert ev_data["event"]["event_id"] == 102
            assert ev_data["event"]["registration_url"] == "https://example.com/reg"
            assert ev_data["event"]["description"] == "Sự kiện thể thao"
            miss_resp = client.get("/api/client/events/999999")
            assert miss_resp.status_code == 404
    finally:
        app.dependency_overrides.pop(require_current_user, None)
