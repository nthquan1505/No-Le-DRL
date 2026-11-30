"""Unit tests for SQLite Behavior & Profile Store (`src/recommendation/profile_store.py`).

All tests strictly operate on isolated temporary SQLite databases via `tmp_path`
and never touch the real `drl_database.db`.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3

import pytest

from src.recommendation.profile_store import (
    RecProfileStore,
    compute_declared_signature,
)
from src.recommendation.user_profile import (
    AttributionEntry,
    BehaviorSignal,
    OnboardingInput,
    UserProfileManager,
)
from src.schemas import ScoringWeights


class _StubEmbedder:
    """Fast deterministic 384d embedder for offline store tests."""

    def encode_query(self, text: str) -> list[float]:
        vec = [0.0] * 384
        h = sum(ord(ch) for ch in text)
        vec[h % 384] = 1.0
        vec[(h * 7 + 3) % 384] = 0.5
        return vec

    def encode_queries(self, texts: list[str]) -> list[list[float]]:
        return [self.encode_query(t) for t in texts]


def test_schema_creates_exactly_two_tables_without_fk(tmp_path: Path) -> None:
    db_file = tmp_path / "rec_store_test.db"
    RecProfileStore(db_file)

    conn = sqlite3.connect(str(db_file))
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert tables == {"rec_user_profile", "rec_behavior_log"}
        assert "rec_explanation_feedback" not in tables

        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert "idx_rec_behavior_log_user_time" in indexes

        # Must have zero foreign keys (D-P8-6: no FK to users)
        for tbl in ("rec_user_profile", "rec_behavior_log"):
            fks = conn.execute(f"PRAGMA foreign_key_list({tbl})").fetchall()
            assert fks == []
    finally:
        conn.close()


def test_save_and_load_state_roundtrip_and_missing_user(tmp_path: Path) -> None:
    db_file = tmp_path / "profiles.db"
    store = RecProfileStore(db_file)
    manager = UserProfileManager(embedder=_StubEmbedder())

    assert store.load_state("nonexistent_user") is None

    state = manager.create_cold_start_profile(
        OnboardingInput(
            user_id="sv_store_1",
            interest_chips=["ai_tech", "soft_skills"],
            free_text="thich thi CTF va nghien cuu AI",
            weight_preset="balanced",
            cohort="K23",
            faculty="Khoa CNTT",
            home_campus="cs1_nvc",
        )
    )
    manager.record_behavior(
        state,
        BehaviorSignal(
            event_id="ev_far_1",
            action="dismiss",
            dismiss_reason="too_far",
            event_title="Hội thảo tại Thủ Đức",
            score_components={"gain": 0.5, "interest": 0.6, "fit": 0.2, "urgency": 0.4},
        ),
    )
    sig = compute_declared_signature(
        weight_preset="balanced",
        interest_chips=["soft_skills", "ai_tech"],
        free_text="  thich thi CTF va nghien cuu AI ",
    )
    store.save_state(state, sig)

    loaded = store.load_state("sv_store_1")
    assert loaded is not None
    restored, restored_sig = loaded
    assert restored_sig == sig
    assert restored.profile.user_id == "sv_store_1"
    assert restored.weight_preset == "balanced"
    assert restored.free_text == "thich thi CTF va nghien cuu AI"
    assert restored.u_free_text is not None and len(restored.u_free_text) == 384
    assert restored.profile.hidden_event_ids == ["ev_far_1"]
    assert "dismiss:too_far" in restored.weight_attribution
    assert isinstance(restored.weight_attribution["dismiss:too_far"], AttributionEntry)
    assert restored.weight_attribution["dismiss:too_far"].count == 1
    assert restored.weight_attribution["dismiss:too_far"].last_example_event_id == "ev_far_1"
    assert restored.weight_attribution["dismiss:too_far"].last_example_title == "Hội thảo tại Thủ Đức"
    assert restored.profile.weights.w3_fit == pytest.approx(state.profile.weights.w3_fit, abs=1e-9)

    # Verify UTC+7 ISO-8601 timestamps persisted in rec_user_profile
    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT created_at, updated_at FROM rec_user_profile WHERE user_id = ?",
            ("sv_store_1",),
        ).fetchone()
        assert row is not None
        for ts in row:
            assert ts.endswith("+07:00")
            parsed = datetime.fromisoformat(ts)
            assert parsed.utcoffset() is not None
            assert parsed.utcoffset().total_seconds() == 7 * 3600
    finally:
        conn.close()


def test_append_and_list_behaviors(tmp_path: Path) -> None:
    db_file = tmp_path / "behaviors.db"
    store = RecProfileStore(db_file)

    w0 = ScoringWeights(0.40, 0.25, 0.20, 0.15).to_dict()
    w1 = ScoringWeights(0.38, 0.24, 0.25, 0.13).to_dict()
    w2 = ScoringWeights(0.41, 0.23, 0.23, 0.13).to_dict()

    id1 = store.append_behavior(
        user_id="sv_b1",
        event_id="ev_1",
        action="dismiss",
        dismiss_reason="too_far",
        score_components=None,
        weights_before=w0,
        weights_after=w1,
    )
    id2 = store.append_behavior(
        user_id="sv_b1",
        event_id="ev_2",
        action="joined",
        dismiss_reason=None,
        score_components={"gain": 0.9, "interest": 0.6, "fit": 0.5, "urgency": 0.3},
        weights_before=w1,
        weights_after=w2,
    )
    store.append_behavior(
        user_id="sv_other",
        event_id="ev_99",
        action="click",
        dismiss_reason=None,
        score_components={"gain": 0.4, "interest": 0.5, "fit": 0.6, "urgency": 0.2},
        weights_before=w0,
        weights_after=w0,
    )

    assert id2 > id1

    rows = store.list_behaviors("sv_b1", limit=10)
    assert len(rows) == 2
    # Newest first
    assert rows[0]["log_id"] == id2
    assert rows[0]["event_id"] == "ev_2"
    assert rows[0]["action"] == "joined"
    assert rows[0]["dismiss_reason"] is None
    assert rows[0]["score_components"] == {
        "gain": 0.9,
        "interest": 0.6,
        "fit": 0.5,
        "urgency": 0.3,
    }
    assert rows[0]["weights_after"] == w2
    assert rows[0]["created_at"].endswith("+07:00")

    assert rows[1]["log_id"] == id1
    assert rows[1]["action"] == "dismiss"
    assert rows[1]["dismiss_reason"] == "too_far"
    assert rows[1]["score_components"] is None
    assert rows[1]["weights_before"] == w0
    assert rows[1]["weights_after"] == w1

    # Limit works
    limited = store.list_behaviors("sv_b1", limit=1)
    assert len(limited) == 1
    assert limited[0]["log_id"] == id2

    # Invalid action rejected
    with pytest.raises(ValueError):
        store.append_behavior(
            user_id="sv_b1",
            event_id="ev_bad",
            action="invalid_action",
            dismiss_reason=None,
            score_components=None,
            weights_before=w0,
            weights_after=w0,
        )


def test_declared_signature_and_full_reset_semantics(tmp_path: Path) -> None:
    db_file = tmp_path / "sig_reset.db"
    store = RecProfileStore(db_file)
    manager = UserProfileManager(embedder=_StubEmbedder())

    sig_a = compute_declared_signature("balanced", ["ai_tech", "soft_skills"], "AI club")
    sig_a_reordered = compute_declared_signature(
        " balanced ", [" soft_skills ", "ai_tech", "ai_tech"], "  AI club  "
    )
    assert sig_a == sig_a_reordered

    sig_diff_preset = compute_declared_signature("exam_week", ["ai_tech", "soft_skills"], "AI club")
    sig_diff_chips = compute_declared_signature("balanced", ["ai_tech"], "AI club")
    sig_diff_text = compute_declared_signature("balanced", ["ai_tech", "soft_skills"], "Music")
    assert len({sig_a, sig_diff_preset, sig_diff_chips, sig_diff_text}) == 4

    # 1. Create initial profile and accumulate learned behaviors
    state1 = manager.create_cold_start_profile(
        OnboardingInput(
            user_id="sv_sig",
            interest_chips=["ai_tech", "soft_skills"],
            free_text="AI club",
            weight_preset="balanced",
        )
    )
    ev_vec = _StubEmbedder().encode_query("Hội thảo AI")
    manager.record_behavior(
        state1,
        BehaviorSignal(
            event_id="ev_save_1",
            action="save",
            event_vector=ev_vec,
            score_components={"gain": 0.8, "interest": 0.9, "fit": 0.5, "urgency": 0.2},
            event_title="Hội thảo AI",
        ),
    )
    manager.record_behavior(
        state1,
        BehaviorSignal(
            event_id="ev_join_1",
            action="joined",
            event_vector=ev_vec,
            score_components={"gain": 0.9, "interest": 0.7, "fit": 0.6, "urgency": 0.4},
        ),
    )
    manager.record_behavior(
        state1,
        BehaviorSignal(
            event_id="ev_hide_1",
            action="dismiss",
            dismiss_reason="too_far",
        ),
    )
    store.save_state(state1, sig_a)

    loaded1 = store.load_state("sv_sig")
    assert loaded1 is not None
    saved_state, saved_sig = loaded1
    assert saved_sig == sig_a
    assert saved_state.behavior_count == 3
    assert len(saved_state.weight_attribution) > 0
    assert saved_state.u_learned is not None
    assert saved_state.profile.saved_event_ids == ["ev_save_1"]
    assert saved_state.profile.participated_event_ids == ["ev_join_1"]
    assert saved_state.profile.hidden_event_ids == ["ev_hide_1"]

    # 2. User changes weight_preset -> declared_signature mismatches -> full reset (D-P8-11)
    assert saved_sig != sig_diff_preset
    fresh_state = manager.create_cold_start_profile(
        OnboardingInput(
            user_id="sv_sig",
            interest_chips=["ai_tech", "soft_skills"],
            free_text="AI club",
            weight_preset="exam_week",
        )
    )
    store.save_state(fresh_state, sig_diff_preset)

    loaded2 = store.load_state("sv_sig")
    assert loaded2 is not None
    reset_state, reset_sig = loaded2
    assert reset_sig == sig_diff_preset
    assert reset_state.weight_preset == "exam_week"
    assert reset_state.behavior_count == 0
    assert reset_state.weight_update_count == 0
    assert reset_state.weight_attribution == {}
    assert reset_state.u_learned is None
    assert reset_state.profile.saved_event_ids == []
    assert reset_state.profile.hidden_event_ids == []
    assert reset_state.profile.participated_event_ids == []
    assert reset_state.profile.weights.w3_fit == pytest.approx(0.45, abs=1e-6)
