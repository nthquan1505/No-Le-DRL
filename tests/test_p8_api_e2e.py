"""Isolated End-to-End Backend & HTTP API tests for P8 EXPLAIN v3.1 (§9.2).

Strictly uses temporary SQLite files (`tmp_path`), synthetic candidates, and a
deterministic stub embedder. NEVER opens or writes to real `drl_database.db`.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pytest

from app import PrototypeService, make_handler
from src.recommendation import (
    AttributionEntry,
    EventExplanation,
    Explainer,
    ExplainSmoother,
    ListExplanation,
    ProfileBanner,
    ReasonItem,
    RecProfileStore,
    RecommendationCandidateInput,
    ScoreTrace,
    SmoothConfig,
    SmoothResult,
    TextSmootherProvider,
    WarningItem,
    WhyNotExplanation,
    WhyNotItem,
    build_score_traces,
    compute_declared_signature,
    load_templates_config,
    validate_templates_config,
)
from src.schemas import EventNormalized
from src.vector_ops import l2_normalize


class _TopicStubEmbedder:
    """Deterministic 384d embedder separating AI, volunteering, arts/sports, and skills."""

    @staticmethod
    def _vec(text: str) -> List[float]:
        low = text.lower()
        v = [0.02] * 384
        if any(k in low for k in ("ai", "ctf", "hackathon", "machine learning", "lập trình", "cntt")):
            for i in range(0, 48):
                v[i] = 1.0
        if any(k in low for k in ("tình nguyện", "hiến máu", "cộng đồng", "mùa hè xanh")):
            for i in range(48, 96):
                v[i] = 1.0
        if any(k in low for k in ("thể thao", "bóng đá", "chạy bộ", "văn nghệ", "âm nhạc")):
            for i in range(96, 144):
                v[i] = 1.0
        if any(k in low for k in ("kỹ năng", "cv", "phỏng vấn", "hướng nghiệp", "workshop")):
            for i in range(144, 192):
                v[i] = 1.0
        if any(k in low for k in ("học thuật", "nckh", "nghiên cứu", "seminar", "toán")):
            for i in range(192, 240):
                v[i] = 1.0
        if any(k in low for k in ("khởi nghiệp", "startup", "doanh nghiệp")):
            for i in range(240, 288):
                v[i] = 1.0
        if any(k in low for k in ("toeic", "tiếng anh", "ngoại ngữ", "english")):
            for i in range(288, 336):
                v[i] = 1.0
        # Slight text-specific hash perturbation so vectors aren't identical
        h = sum(ord(c) for c in low) % 48
        v[336 + h] = 0.25
        return l2_normalize(v)

    def encode_query(self, text: str) -> List[float]:
        return self._vec(text)

    def encode_queries(self, texts: List[str]) -> List[List[float]]:
        return [self._vec(t) for t in texts]

    def encode_passage(self, text: str) -> List[float]:
        return self._vec(text)


def _build_synthetic_pool(embedder: _TopicStubEmbedder) -> List[RecommendationCandidateInput]:
    specs = [
        (
            "ev_ai_1",
            "Hội thảo AI & Machine Learning HCMUS",
            "Chia sẻ chuyên sâu về AI và lập trình ứng dụng tại Cơ sở 1. Cộng 5 điểm rèn luyện.",
            "C1",
            "1.2",
            "2026-04-06T09:00:00+07:00",
            "2026-04-06T11:00:00+07:00",
            "2026-04-04T23:59:00+07:00",
            "offline",
            "Cơ sở 1 Nguyễn Văn Cừ",
            0,
        ),
        (
            "ev_vol_1",
            "Chiến dịch tình nguyện hiến máu cộng đồng",
            "Hoạt động tình nguyện hiến máu nhân đạo vì cộng đồng. Cộng 6 điểm ĐRL.",
            "C3",
            "3.1",
            "2026-04-08T08:00:00+07:00",
            "2026-04-08T11:00:00+07:00",
            "2026-04-05T17:00:00+07:00",
            "offline",
            "Cơ sở 1 Nguyễn Văn Cừ",
            0,
        ),
        (
            "ev_vol_2",
            "Ngày hội tình nguyện Mùa Hè Xanh vì cộng đồng",
            "Chiến dịch tình nguyện Mùa Hè Xanh hỗ trợ cộng đồng địa phương. Cộng 5 điểm ĐRL.",
            "C3",
            "3.1",
            "2026-04-10T09:00:00+07:00",
            "2026-04-10T11:30:00+07:00",
            "2026-04-07T23:59:00+07:00",
            "online",
            "Zoom Online",
            0,
        ),
        (
            "ev_skill_1",
            "Workshop kỹ năng viết CV và phỏng vấn online",
            "Workshop kỹ năng mềm hướng nghiệp trực tuyến cho sinh viên. Cộng 4 điểm ĐRL.",
            "C4",
            "4.1",
            "2026-04-09T19:00:00+07:00",
            "2026-04-09T20:30:00+07:00",
            "2026-04-03T20:00:00+07:00",
            "online",
            "Google Meet",
            0,
        ),
        (
            "ev_sport_1",
            "Giải chạy bộ thể thao sinh viên khỏe CS2",
            "Hội thao chạy bộ rèn luyện sức khỏe tại Cơ sở 2 Linh Trung Thủ Đức. Cộng 4 điểm ĐRL.",
            "C3",
            "3.2",
            "2026-04-12T08:00:00+07:00",
            "2026-04-12T10:30:00+07:00",
            "2026-04-09T17:00:00+07:00",
            "offline",
            "Cơ sở 2 Linh Trung Thủ Đức",
            0,
        ),
        (
            "ev_eng_1",
            "Thi thử TOEIC tiếng Anh hội nhập quốc tế",
            "Kỳ thi thử TOEIC nâng cao ngoại ngữ cho sinh viên. Cộng 4 điểm ĐRL.",
            "C4",
            "4.2",
            "2026-04-14T14:00:00+07:00",
            "2026-04-14T16:00:00+07:00",
            "2026-04-11T17:00:00+07:00",
            "offline",
            "Cơ sở 1 Nguyễn Văn Cừ",
            0,
        ),
        (
            "ev_startup_1",
            "Cuộc thi ý tưởng khởi nghiệp đổi mới sáng tạo",
            "Kết nối doanh nghiệp và khởi nghiệp sinh viên. Cộng 5 điểm ĐRL.",
            "C1",
            "1.3",
            "2026-04-15T09:00:00+07:00",
            "2026-04-15T11:00:00+07:00",
            "2026-04-12T17:00:00+07:00",
            "online",
            "MS Teams",
            0,
        ),
        (
            "ev_expensive_drop",
            "Gala doanh nghiệp phí tham dự cao",
            "Sự kiện có phí 200000 VND nên bị P5 lọc ngân sách.",
            "C4",
            "4.1",
            "2026-04-16T09:00:00+07:00",
            "2026-04-16T11:00:00+07:00",
            "2026-04-13T17:00:00+07:00",
            "offline",
            "Cơ sở 1 Nguyễn Văn Cừ",
            200000,
        ),
    ]

    pool: List[RecommendationCandidateInput] = []
    for (
        eid,
        title,
        desc,
        grp,
        ref,
        start_dt,
        end_dt,
        reg_end,
        mode,
        loc,
        fee,
    ) in specs:
        ev = EventNormalized(
            event_id=eid,
            title=title,
            description=desc,
            organizer="Đoàn - Hội HCMUS",
            start_datetime=start_dt,
            end_datetime=end_dt,
            reg_end_datetime=reg_end,
            online_mode=mode,
            is_online=(mode == "online"),
            location=loc,
            fee_vnd=fee,
        )
        cls_obj = {
            "status": "PREDICTED",
            "predicted_group_id": grp,
            "predicted_criterion_ref": ref,
            "predicted_criterion_name": f"Tiêu chí {ref}",
        }
        pool.append(
            RecommendationCandidateInput(
                event=ev,
                classification=cls_obj,
                event_vec=embedder.encode_passage(f"{title} {desc}"),
            )
        )
    return pool


def _build_isolated_service(tmp_path: Path) -> Tuple[PrototypeService, RecProfileStore]:
    embedder = _TopicStubEmbedder()
    pool = _build_synthetic_pool(embedder)
    sample_embs = np.asarray(
        [c.event_vec for c in pool if c.event_vec is not None],
        dtype=np.float32,
    )
    store = RecProfileStore(tmp_path / "p8_e2e_store.db")
    service = PrototypeService.from_recommendation_components(
        embedder=embedder,
        rec_candidates=pool,
        sample_embeddings=sample_embs,
        profile_store=store,
    )
    return service, store


def _http_json(
    base_url: str,
    method: str,
    path: str,
    body: Dict[str, Any] | None = None,
) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw}
        return err.code, payload


@pytest.fixture()
def live_server(tmp_path: Path):
    service, store = _build_isolated_service(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", service, store
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_p8_api_e2e_four_scenarios_over_http(live_server) -> None:
    base_url, _service, store = live_server

    # Scenario 1 (§9.2 #1): Initial POST /api/recommendation/mmr -> BANNER.DECLARED
    st, res1 = _http_json(
        base_url,
        "POST",
        "/api/recommendation/mmr",
        {
            "user_id": "balanced_cs1",
            "weight_preset": "balanced",
            "interest_chips": ["ai_tech", "academic_nckh"],
            "reference_now": "2026-04-01T08:00:00+07:00",
            "max_budget_vnd": 30000,
            "max_travel_min": 60,
        },
    )
    assert st == 200
    assert res1["profile_learning"]["profile_reset_reason"] == "created"
    assert res1["profile_learning"]["weight_preset"] == "balanced"
    assert "attribution_summary" in res1["profile_learning"]
    assert "ledger_summary" not in res1["profile_learning"]

    banner1 = res1["explanation"]["banner"]
    assert "DECLARED" in banner1["code"]
    assert banner1["show_reset_button"] is False

    assert len(res1["selected_events"]) > 0
    for item in res1["selected_events"]:
        assert "reasoning" in item  # D-P8-3: legacy reasoning intact
        assert "score_trace" in item
        assert "explanation" in item
        expl = item["explanation"]
        assert expl["primary"]["text"]
        assert expl["summary_text"]
        # D-P8-1: zero rank-comparison phrases
        assert "hạng #" not in expl["summary_text"].lower()
        assert "được đẩy từ" not in expl["summary_text"].lower()

    # Dropped event (over budget) carries Vietnamese why_not diagnostics
    dropped_ids = {d["event_id"]: d for d in res1["dropped_events"]}
    assert "ev_expensive_drop" in dropped_ids
    assert len(dropped_ids["ev_expensive_drop"]["why_not"]) >= 1
    assert dropped_ids["ev_expensive_drop"]["why_not"][0]["code"] == "over_budget"
    assert res1["why_not_summary"] is None

    # Scenario 2 (§9.2 #2): 3x dismiss(too_far) -> SHIFT_UP.DISMISS on fit + behavior logs persisted
    for idx, eid in enumerate(["ev_sport_1", "ev_eng_1", "ev_startup_1"], start=1):
        st_b, res_b = _http_json(
            base_url,
            "POST",
            "/api/recommendation/behavior",
            {
                "user_id": "balanced_cs1",
                "event_id": eid,
                "action": "dismiss",
                "dismiss_reason": "too_far",
            },
        )
        assert st_b == 200
        assert res_b["weights_changed"] is True
        assert res_b["profile_learning"]["behavior_count"] == idx

    st2, res2 = _http_json(
        base_url,
        "POST",
        "/api/recommendation/mmr",
        {
            "user_id": "balanced_cs1",
            "weight_preset": "balanced",
            "interest_chips": ["ai_tech", "academic_nckh"],
            "reference_now": "2026-04-01T08:00:00+07:00",
            "max_budget_vnd": 30000,
            "max_travel_min": 60,
        },
    )
    assert st2 == 200
    assert res2["profile_learning"]["profile_reset_reason"] is None
    assert res2["profile_learning"]["current_weights"]["w3_fit"] > 0.25
    buckets = {b["bucket"]: b for b in res2["profile_learning"]["attribution_summary"]}
    assert "dismiss:too_far" in buckets
    assert buckets["dismiss:too_far"]["count"] == 3

    banner2 = res2["explanation"]["banner"]
    assert "SHIFT_UP.DISMISS" in banner2["code"]
    assert "thuận tiện" in banner2["text"].lower()
    assert banner2["show_reset_button"] is True

    # Dismissed events are hidden in subsequent recommendations
    selected_ids_2 = {e["event_id"] for e in res2["selected_events"]}
    assert "ev_sport_1" not in selected_ids_2
    assert "ev_eng_1" not in selected_ids_2

    # Behavior logs exist in SQLite rec_behavior_log
    logs = store.list_behaviors("balanced_cs1", limit=10)
    assert len(logs) == 3
    assert all(row["action"] == "dismiss" and row["dismiss_reason"] == "too_far" for row in logs)

    # GET /api/recommendation/profile returns persisted lists and attribution
    st_g, prof_res = _http_json(
        base_url,
        "GET",
        "/api/recommendation/profile?user_id=balanced_cs1",
    )
    assert st_g == 200
    assert prof_res["exists"] is True
    assert set(prof_res["hidden_event_ids"]) == {"ev_sport_1", "ev_eng_1", "ev_startup_1"}
    assert prof_res["profile_learning"]["behavior_count"] == 3

    # Scenario 3 (§9.2 #3): POST /api/recommendation/profile/reset -> weights restored & DECLARED
    st_r, reset_res = _http_json(
        base_url,
        "POST",
        "/api/recommendation/profile/reset",
        {"user_id": "balanced_cs1"},
    )
    assert st_r == 200
    w_reset = reset_res["profile_learning"]["current_weights"]
    assert w_reset["w1_gain"] == pytest.approx(0.40, abs=1e-6)
    assert w_reset["w2_interest"] == pytest.approx(0.25, abs=1e-6)
    assert w_reset["w3_fit"] == pytest.approx(0.20, abs=1e-6)
    assert w_reset["w4_urgency"] == pytest.approx(0.15, abs=1e-6)
    assert reset_res["profile_learning"]["attribution_summary"] == []

    st3, res3 = _http_json(
        base_url,
        "POST",
        "/api/recommendation/mmr",
        {
            "user_id": "balanced_cs1",
            "weight_preset": "balanced",
            "interest_chips": ["ai_tech", "academic_nckh"],
            "reference_now": "2026-04-01T08:00:00+07:00",
            "max_budget_vnd": 30000,
            "max_travel_min": 60,
        },
    )
    assert st3 == 200
    assert "DECLARED" in res3["explanation"]["banner"]["code"]
    assert res3["explanation"]["banner"]["show_reset_button"] is False

    # Add a joined behavior so we can verify Scenario 4 wipes even participated_event_ids (D-P8-11)
    st_j, _ = _http_json(
        base_url,
        "POST",
        "/api/recommendation/behavior",
        {
            "user_id": "balanced_cs1",
            "event_id": "ev_vol_1",
            "action": "joined",
            "score_components": {"gain": 0.9, "interest": 0.5, "fit": 0.6, "urgency": 0.3},
        },
    )
    assert st_j == 200

    # Scenario 4 (§9.2 #4): Change weight_preset -> full reset with declared_changed
    st4, res4 = _http_json(
        base_url,
        "POST",
        "/api/recommendation/mmr",
        {
            "user_id": "balanced_cs1",
            "weight_preset": "exam_week",
            "interest_chips": ["ai_tech", "academic_nckh"],
            "reference_now": "2026-04-01T08:00:00+07:00",
            "max_budget_vnd": 30000,
            "max_travel_min": 60,
        },
    )
    assert st4 == 200
    pl4 = res4["profile_learning"]
    assert pl4["profile_reset_reason"] == "declared_changed"
    assert pl4["weight_preset"] == "exam_week"
    assert pl4["behavior_count"] == 0
    assert pl4["attribution_summary"] == []
    assert pl4["current_weights"]["w3_fit"] == pytest.approx(0.45, abs=1e-6)

    st_g4, prof_after_reset = _http_json(
        base_url,
        "GET",
        "/api/recommendation/profile?user_id=balanced_cs1",
    )
    assert st_g4 == 200
    assert prof_after_reset["saved_event_ids"] == []
    assert prof_after_reset["hidden_event_ids"] == []
    assert prof_after_reset["participated_event_ids"] == []


def test_p8_api_validation_errors_and_constraints(live_server) -> None:
    base_url, _service, store = live_server

    # 1. GET unknown profile -> exists: False
    st, res = _http_json(base_url, "GET", "/api/recommendation/profile?user_id=nobody")
    assert st == 200
    assert res == {
        "exists": False,
        "profile_learning": None,
        "saved_event_ids": [],
        "hidden_event_ids": [],
        "participated_event_ids": [],
    }

    # 2. GET missing user_id -> HTTP 400
    st, res = _http_json(base_url, "GET", "/api/recommendation/profile")
    assert st == 400
    assert "error" in res

    # 3. POST behavior for uninitialized user_id -> HTTP 400
    st, res = _http_json(
        base_url,
        "POST",
        "/api/recommendation/behavior",
        {"user_id": "unknown_sv", "event_id": "ev_ai_1", "action": "save"},
    )
    assert st == 400
    assert "error" in res

    # 4. Initialize user, then reject deprecated dismiss_reason="schedule_conflict" with HTTP 400
    st_init, _ = _http_json(
        base_url,
        "POST",
        "/api/recommendation/run",
        {
            "user_id": "sv_val",
            "weight_preset": "custom",  # D-P8-11: preset-only onboarding falls back to balanced
            "reference_now": "2026-04-01T08:00:00+07:00",
        },
    )
    assert st_init == 200
    loaded = store.load_state("sv_val")
    assert loaded is not None
    assert loaded[0].weight_preset == "balanced"

    st_bad, res_bad = _http_json(
        base_url,
        "POST",
        "/api/recommendation/behavior",
        {
            "user_id": "sv_val",
            "event_id": "ev_ai_1",
            "action": "dismiss",
            "dismiss_reason": "schedule_conflict",
        },
    )
    assert st_bad == 400
    assert "schedule_conflict" in res_bad["error"]

    # 5. POST /api/recommendation/explanation-feedback must NOT exist (D-P8-6)
    st_fb, _ = _http_json(
        base_url,
        "POST",
        "/api/recommendation/explanation-feedback",
        {"user_id": "sv_val", "helpful": True},
    )
    assert st_fb == 404

    # 6. use_learned_profile=False does not persist profile to SQLite
    st_stateless, res_stateless = _http_json(
        base_url,
        "POST",
        "/api/recommendation/mmr",
        {
            "user_id": "sv_stateless",
            "use_learned_profile": False,
            "weight_preset": "need_points",
            "reference_now": "2026-04-01T08:00:00+07:00",
        },
    )
    assert st_stateless == 200
    assert res_stateless["profile_learning"]["profile_reset_reason"] is None
    assert store.load_state("sv_stateless") is None


def test_p8_api_why_not_summary_and_c4_similar_event(tmp_path: Path) -> None:
    service, _store = _build_isolated_service(tmp_path)

    # 1. All events expired -> eligible_after_p5 == 0 -> why_not_summary populated
    res_empty = service.run_mmr_selection(
        {
            "user_id": "sv_empty_pool",
            "weight_preset": "balanced",
            "reference_now": "2027-01-01T08:00:00+07:00",
        }
    )
    assert res_empty["pipeline_summary"]["eligible_after_p5"] == 0
    assert res_empty["why_not_summary"] is not None
    assert res_empty["why_not_summary"]["eligible_count"] == 0
    assert any(r["code"] == "expired" for r in res_empty["why_not_summary"]["top_reasons"])

    # 2. C4 similar_event across P5 boundary: user joins ev_vol_1 (filtered out by P5 next run),
    #    and ev_vol_2 (very similar volunteering event) receives MATCH_SIMILAR_EVENT referencing ev_vol_1!
    service.run_mmr_selection(
        {
            "user_id": "sv_c4",
            "weight_preset": "interest_first",
            "interest_chips": ["ai_tech"],
            "reference_now": "2026-04-01T08:00:00+07:00",
        }
    )
    service.record_recommendation_behavior(
        {
            "user_id": "sv_c4",
            "event_id": "ev_vol_1",
            "action": "joined",
            "score_components": {"gain": 0.4, "interest": 0.9, "fit": 0.6, "urgency": 0.3},
        }
    )
    res_c4 = service.run_mmr_selection(
        {
            "user_id": "sv_c4",
            "weight_preset": "interest_first",
            "interest_chips": ["ai_tech"],
            "reference_now": "2026-04-01T08:00:00+07:00",
            "mmr": {"top_n": 6},
        }
    )
    by_id = {e["event_id"]: e for e in res_c4["selected_events"]}
    assert "ev_vol_1" not in by_id  # already participated -> dropped by P5
    assert "ev_vol_2" in by_id
    int_ev = by_id["ev_vol_2"]["score_trace"]["evidence"]["interest"]
    assert int_ev["interest_source"] == "learned"
    assert int_ev["similar_event_id"] == "ev_vol_1"
    assert int_ev["similar_action"] == "joined"
    assert int_ev["similar_title"] is not None
    assert "MATCH_SIMILAR_EVENT" in by_id["ev_vol_2"]["explanation"]["primary"]["code"]


def test_public_facade_exports() -> None:
    import src.recommendation as rec_pkg
    import src.recommender as rec_facade

    expected = [
        "AttributionEntry",
        "RecProfileStore",
        "compute_declared_signature",
        "ScoreTrace",
        "build_score_traces",
        "Explainer",
        "ReasonItem",
        "WarningItem",
        "EventExplanation",
        "ProfileBanner",
        "ListExplanation",
        "WhyNotItem",
        "WhyNotExplanation",
        "ExplainSmoother",
        "SmoothConfig",
        "SmoothResult",
        "TextSmootherProvider",
        "load_templates_config",
        "validate_templates_config",
    ]
    for sym in expected:
        assert hasattr(rec_pkg, sym), f"Missing {sym} in src.recommendation"
        assert hasattr(rec_facade, sym), f"Missing {sym} in src.recommender"
    # Direct reference sanity
    assert all(
        x is not None
        for x in (
            AttributionEntry,
            RecProfileStore,
            compute_declared_signature,
            ScoreTrace,
            build_score_traces,
            Explainer,
            ReasonItem,
            WarningItem,
            EventExplanation,
            ProfileBanner,
            ListExplanation,
            WhyNotItem,
            WhyNotExplanation,
            ExplainSmoother,
            SmoothConfig,
            SmoothResult,
            TextSmootherProvider,
            load_templates_config,
            validate_templates_config,
        )
    )
