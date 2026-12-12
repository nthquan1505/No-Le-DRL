"""Comprehensive unit & end-to-end tests for P7 Weekly Schedule Planner v2.0 (T1–T10).

Covers every locked specification decision (`D-P7P-1` .. `D-P7P-20`) and test group
(`T1` – `T10`) from `docs/p7_planner_design.md`:
- T1: Week window filtering, interval-based conflict model (1B: offline_buffer_min=30,
      online_buffer_min=0), Online fixed vs flexible, 2N1D vs long_campaign (>= 3 days),
      date_only_unscheduled (4A).
- T2: 2-tier caps (C1..C5 & total 100), raw_target auto-clamping to R_total,
      deterministic ordering (D-P7P-15), marginal_effective_points sums,
      timed_plan_events / flexible_events partition, and Module 6 post-verification.
- T3: Step 1 -> Step 2 branching (feasible -> optimal + Step 3; partial_target +
      tie-breaker -> optional_events == []; Target == 0 -> Core == C + Step 3;
      empty_pool).
- T4: Distinct Core Plan modes (fast, interest anti-per-event trap, balanced,
      use_profile_weights_in_balanced, and cost_epsilon > 0).
- T5: Step 3 Optional hurdle theta=0.60, soft K + K_opt ceiling, hard budget B across
      (Core U Optional) \\ C_mand, and zero interval conflict across Core U Optional.
- T6: event_subscription hydration (registered/in_progress -> C_user, done -> F1,
      interested -> I_user), P5 bypasses for confirmed_event_ids (F3/F5/F6/F8),
      preservation of (C1)+(C1') through Step 3, mandatory 6.4 occupying time while
      exempt from K and B, exclusive_with pairs, and PlannerValidationError.
- T7: 2-strategy Greedy Fallback (prefer_cpsat=False, adversarial Strategy B Max-Gain
      case, 200-candidate stress test < 1.0s) and CP-SAT tests guarded by skipif when
      `ortools` is not installed.
- T8: API E2E via PrototypeService / HTTP / run_weekly_planner on isolated temp SQLite
      DB (with seeded events & event_subscription) AND read-only real drl_database.db
      weeks (2026-11-16, 2026-11-23), RecProfileStore loading, D-P7P-14 budget
      separation, absence of MMR/P8 keys, bootstrap planner_defaults, and HTTP 400 on
      PlannerValidationError.
- T9: Google Calendar Personal Layer (2A & 3A): self-overlapping personal events,
      Free (transparent) & All-day non-blocking, C_user & 6.4 overlap kept with
      conflicts_with_personal_calendar=True.
- T10: Deadline Guard (5A: real-time reference_now for use_db_user=True,
       registration_closed) & interested Soft Priority (6A: Core multiplier 0.55,
       Optional bonus +0.25, still blocked if expired).
"""

from __future__ import annotations

import io
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np
import pytest

from app import PrototypeService, make_handler
from configs.model_config import PROJECT_ROOT
from database.drl_db_manager import SCHEMA_SQL_SQLITE
from src.credit_calculation import LedgerEntry, RubricCreditEngine, UserLedger
from src.db_event_adapter import db_row_to_event_normalized
from src.embedder import BaseEmbedder
from src.recommendation import (
    DemoCreditProvider,
    DemoScheduleProvider,
    DemoUserProfile,
    EligibleCandidate,
    HardConstraintFilter,
    MandatoryPenaltyInfo,
    PlanMetrics,
    PlannedEventItem,
    PlannerConfig,
    PlannerRequest,
    PlannerResult,
    PlannerValidationError,
    RecProfileStore,
    RecommendationCandidateInput,
    ScoredCandidate,
    WeeklySchedulePlanner,
    load_recommendation_candidate_pool_from_db,
    run_weekly_planner,
)
from src.recommendation.planner import VALID_DISPLAY_TRACKS, VALID_PLANNER_MODES
from src.recommendation.schedule_adapter import ConflictCheckResult, FitAssessment
from src.schedule.engine import BusyInterval, ScheduleContext, WeeklyBusySlot
from src.schemas import (
    CreditEstimate,
    EventNormalized,
    GroupShortfall,
    ScoredEvent,
    ScoringWeights,
)
from src.vector_ops import l2_normalize

try:
    from ortools.sat.python import cp_model as _cp_model  # noqa: F401

    HAS_ORTOOLS = True
except ImportError:
    HAS_ORTOOLS = False

TZ = timezone(timedelta(hours=7))
GROUP_CAPS: Dict[str, float] = {
    "C1": 30.0,
    "C2": 20.0,
    "C3": 25.0,
    "C4": 25.0,
    "C5": 30.0,
}
WEEK_START_STR = "2026-11-16"
WEEK_END_STR = "2026-11-23"
REF_NOW_STR = "2026-11-16T08:00:00+07:00"
REAL_DB_PATH = PROJECT_ROOT / "drl_database.db"
REAL_CLS_PATH = PROJECT_ROOT / "outputs" / "classification_events.json"


# ---------------------------------------------------------------------------
# Deterministic Stubs & Test Factories
# ---------------------------------------------------------------------------


class _DeterministicStubEmbedder(BaseEmbedder):
    """Fast offline 384d stub embedder separating major activity topics."""

    @property
    def dimension(self) -> int:
        return 384

    def encode_query(self, text: str) -> List[float]:
        low = str(text or "").lower()
        v = [0.02] * 384
        if any(k in low for k in ("ai", "ctf", "hackathon", "lập trình", "cntt", "cv", "seminar", "toán")):
            for i in range(0, 64):
                v[i] = 1.0
        if any(k in low for k in ("tình nguyện", "hiến máu", "cộng đồng", "mùa hè xanh")):
            for i in range(64, 128):
                v[i] = 1.0
        if any(k in low for k in ("văn hóa", "nghệ thuật", "âm nhạc", "ảnh", "minigame", "hội trại", "hoa")):
            for i in range(128, 192):
                v[i] = 1.0
        if any(k in low for k in ("kỹ năng", "workshop", "hướng nghiệp", "toeic", "tiếng anh")):
            for i in range(192, 256):
                v[i] = 1.0
        h = sum(ord(c) for c in low) % 64
        v[256 + h] = 0.25
        return l2_normalize(v)

    def encode_queries(self, texts: Sequence[str]) -> List[List[float]]:
        return [self.encode_query(t) for t in texts]

    def encode_passage(self, text: str) -> List[float]:
        return self.encode_query(text)

    def encode_passages(self, texts: Sequence[str]) -> List[List[float]]:
        return [self.encode_query(t) for t in texts]


def _make_shortfall(
    current_by_group: Optional[Dict[str, float]] = None,
    *,
    target_total: float = 85.0,
    remaining_cap_override: Optional[Dict[str, float]] = None,
    current_total_override: Optional[float] = None,
) -> GroupShortfall:
    curr = {
        grp: float((current_by_group or {}).get(grp, 0.0))
        for grp in ("C1", "C2", "C3", "C4", "C5")
    }
    rem = (
        dict(remaining_cap_override)
        if remaining_cap_override is not None
        else {grp: max(0.0, GROUP_CAPS[grp] - curr[grp]) for grp in GROUP_CAPS}
    )
    curr_total = (
        float(current_total_override)
        if current_total_override is not None
        else min(100.0, sum(min(curr[g], GROUP_CAPS[g]) for g in GROUP_CAPS))
    )
    gap = {grp: rem[grp] for grp in GROUP_CAPS}
    return GroupShortfall(
        current_by_group=curr,
        remaining_cap_by_group=rem,
        target_gap_by_group=gap,
        current_total=curr_total,
        target_total=float(target_total),
    )


def _make_scored_candidate(
    event_id: str,
    title: str = "",
    *,
    start_datetime: Optional[str] = "2026-11-16T08:00:00+07:00",
    end_datetime: Optional[str] = "2026-11-16T10:00:00+07:00",
    reg_start_datetime: Optional[str] = None,
    reg_end_datetime: Optional[str] = None,
    online_mode: Optional[str] = "offline",
    is_online: Optional[bool] = None,
    location: Optional[str] = "Cơ sở 1 Nguyễn Văn Cừ",
    fee_vnd: Optional[int] = 0,
    rubric_item_id: Optional[str] = "1.9",
    parent_group_id: Optional[str] = "C1",
    expected_points: float = 5.0,
    min_points: Optional[float] = None,
    max_points: Optional[float] = None,
    effective_points: Optional[float] = None,
    credit_source: str = "rule",
    is_credit_eligible: Optional[bool] = None,
    is_mandatory: bool = False,
    penalty_if_missed: Optional[float] = None,
    interest: float = 0.70,
    fit: float = 0.80,
    urgency: float = 0.50,
    gain: float = 0.50,
    penalty: float = 0.0,
    score_total: float = 0.70,
    estimated_travel_min: int = 10,
    event_vec: Optional[List[float]] = None,
) -> ScoredCandidate:
    if is_online is None and online_mode is not None:
        is_online = online_mode == "online"
    if is_credit_eligible is None:
        is_credit_eligible = not is_mandatory
    if min_points is None:
        min_points = 0.0 if is_mandatory else expected_points
    if max_points is None:
        max_points = 0.0 if is_mandatory else expected_points
    if effective_points is None:
        effective_points = 0.0 if is_mandatory else expected_points
    if is_mandatory:
        expected_points = 0.0
        min_points = 0.0
        max_points = 0.0
        effective_points = 0.0
        if penalty_if_missed is None:
            penalty_if_missed = -20.0

    ev = EventNormalized(
        event_id=event_id,
        title=title or f"Event {event_id}",
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        reg_start_datetime=reg_start_datetime,
        reg_end_datetime=reg_end_datetime,
        online_mode=online_mode,
        is_online=is_online,
        location=location,
        fee_vnd=fee_vnd,
    )
    ce = CreditEstimate(
        event_id=event_id,
        rubric_item_id=rubric_item_id,
        group_id=parent_group_id,
        is_credit_eligible=is_credit_eligible,
        expected_points=expected_points,
        min_points=min_points,
        max_points=max_points,
        effective_points=effective_points,
        source=credit_source,
    )
    mi = MandatoryPenaltyInfo(
        is_mandatory=is_mandatory,
        penalty_if_missed=penalty_if_missed,
        reason="Bắt buộc 6.4" if is_mandatory else "",
    )
    cand = EligibleCandidate(
        event=ev,
        classification={
            "status": "PREDICTED",
            "predicted_group_id": parent_group_id,
            "predicted_criterion_ref": rubric_item_id,
        },
        event_vec=event_vec,
        rubric_item_id=rubric_item_id,
        parent_group_id=parent_group_id,
        credit_estimate=ce,
        mandatory_info=mi,
        conflict_result=ConflictCheckResult(has_conflict=False),
        estimated_travel_min=0 if (online_mode == "online" or is_online is True) else estimated_travel_min,
        effective_deadline=datetime(2026, 11, 15, 23, 59, tzinfo=TZ),
    )
    se = ScoredEvent(
        event_id=event_id,
        score_total=score_total,
        gain=gain,
        interest=interest,
        fit=fit,
        urgency=urgency,
        penalty=penalty,
        weights=ScoringWeights(),
        rubric_item_id=rubric_item_id,
        parent_group_id=parent_group_id,
    )
    fit_res = FitAssessment(
        fit_score=fit,
        has_conflict=False,
        in_exam_week=False,
        estimated_travel_min=cand.estimated_travel_min,
    )
    return ScoredCandidate(
        scored_event=se,
        candidate=cand,
        fit_assessment=fit_res,
        interest_cos_raw=0.80,
        days_to_deadline=2.0,
    )


def _slot_iso(day_offset: int, hour: int, minute: int = 0) -> str:
    """Return ISO timestamp in UTC+7 relative to Monday 2026-11-16."""
    dt = datetime(2026, 11, 16, hour, minute, tzinfo=TZ) + timedelta(days=day_offset)
    return dt.isoformat()


def _assert_plan_invariants(
    result: PlannerResult,
    *,
    max_events_k: int,
    max_optional_k: int,
    max_budget_vnd: Optional[int],
    shortfall: GroupShortfall,
    mandatory_ids: Iterable[str] = (),
) -> None:
    """Verify core mathematical & structural invariants on any PlannerResult."""
    mand_set = set(mandatory_ids)
    all_items = [*result.core_events, *result.optional_events]

    # 1. No duplicate event_id across Core U Optional
    all_ids = [item.event_id for item in all_items]
    assert len(all_ids) == len(set(all_ids)), f"Duplicate events in plan: {all_ids}"

    # 2. Zero interval conflict across Core U Optional (1B)
    timed_items = [item for item in all_items if item.display_track == "fixed_schedule"]
    offline_buf = timedelta(minutes=int(result.constraints_applied.get("offline_buffer_min", 30)))
    online_buf = timedelta(minutes=int(result.constraints_applied.get("online_buffer_min", 0)))
    for i in range(len(timed_items)):
        a = timed_items[i]
        assert a.start_datetime is not None
        sa = datetime.fromisoformat(a.start_datetime)
        ea = (
            datetime.fromisoformat(a.end_datetime)
            if a.end_datetime is not None
            else sa + timedelta(minutes=a.duration_min or 120)
        )
        for j in range(i + 1, len(timed_items)):
            b = timed_items[j]
            assert b.start_datetime is not None
            sb = datetime.fromisoformat(b.start_datetime)
            eb = (
                datetime.fromisoformat(b.end_datetime)
                if b.end_datetime is not None
                else sb + timedelta(minutes=b.duration_min or 120)
            )
            both_online = (a.online_mode == "online") and (b.online_mode == "online")
            buf = online_buf if both_online else offline_buf
            assert not (sa < eb + buf and sb < ea + buf), (
                f"Interval conflict between {a.event_id} [{sa}, {ea}) and {b.event_id} [{sb}, {eb}) with buf={buf}"
            )

    # 3. K and K_opt constraints (C_mand exempt from K)
    core_non_mand = [e for e in result.core_events if e.event_id not in mand_set and e.tier != "mandatory"]
    assert len(core_non_mand) <= max_events_k
    assert len(result.optional_events) <= max_optional_k

    # 4. Budget B constraint across (Core U Optional) \ C_mand
    if max_budget_vnd is not None:
        non_mand_fee_core = sum(
            e.fee_vnd for e in result.core_events if e.event_id not in mand_set and e.tier != "mandatory"
        )
        non_mand_fee_total = sum(
            e.fee_vnd for e in all_items if e.event_id not in mand_set and e.tier != "mandatory"
        )
        assert non_mand_fee_core <= max_budget_vnd
        assert non_mand_fee_total <= max_budget_vnd

    # 5. Marginal effective points sum invariant (D-P7P-15)
    assert sum(e.marginal_effective_points for e in result.core_events) == pytest.approx(
        result.metrics_core.total_points_gained, abs=1e-4
    )
    assert sum(e.marginal_effective_points for e in all_items) == pytest.approx(
        result.metrics_total.total_points_gained, abs=1e-4
    )

    # 6. Caps invariant (C1..C5 & total 100)
    r_total = max(0.0, 100.0 - shortfall.current_total)
    for metrics in (result.metrics_core, result.metrics_total):
        assert metrics.total_points_gained <= r_total + 1e-4
        assert metrics.projected_total_score <= 100.0 + 1e-4
        for grp, rem_cap in shortfall.remaining_cap_by_group.items():
            assert metrics.points_gained_by_group.get(grp, 0.0) <= rem_cap + 1e-4

    # 7. timed_plan_events vs flexible_events partition & track invariants
    timed_ids = {item.event_id for item in result.timed_plan_events}
    flex_ids = {item.event_id for item in result.flexible_events}
    assert timed_ids | flex_ids == set(all_ids)
    assert timed_ids.isdisjoint(flex_ids), (
        f"Flexible events must not appear in timed_plan_events: {flex_ids & timed_ids}"
    )
    for item in result.timed_plan_events:
        assert item.display_track == "fixed_schedule"
    for item in result.flexible_events:
        assert item.display_track in ("online_flexible", "long_campaign", "date_only_unscheduled")
    assert result.metrics_core.timed_event_count + result.metrics_core.flexible_event_count == result.metrics_core.event_count
    assert result.metrics_total.timed_event_count + result.metrics_total.flexible_event_count == result.metrics_total.event_count


def _dispatch_http(
    handler_cls: Any,
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Invoke `PrototypeHandler` in-process (exact route/status/JSON logic, no socket needed)."""
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    h = handler_cls.__new__(handler_cls)
    h.command = method
    h.path = path
    h.headers = {
        "Content-Length": str(len(raw)),
        "Content-Type": "application/json",
    }
    h.rfile = io.BytesIO(raw)
    h.wfile = io.BytesIO()
    captured = {"status": 200}

    def _send_response(code: int, message: Optional[str] = None) -> None:
        captured["status"] = int(code)

    def _send_error(code: int, message: str = "") -> None:
        captured["status"] = int(code)
        h.wfile.write(json.dumps({"error": message}, ensure_ascii=False).encode("utf-8"))

    h.send_response = _send_response
    h.send_header = lambda _k, _v: None
    h.end_headers = lambda: None
    h.send_error = _send_error

    if method == "GET":
        h.do_GET()
    elif method == "POST":
        h.do_POST()
    else:
        raise ValueError(f"Unsupported method {method}")

    return captured["status"], json.loads(h.wfile.getvalue().decode("utf-8"))


def _seed_temp_drl_db(db_path: Path) -> List[RecommendationCandidateInput]:
    """Create an isolated temp SQLite DB with real 6-table schema, events & subscriptions.

    Uses raw `sqlite3` + `SCHEMA_SQL_SQLITE` so the global `DRLDatabaseManager` singleton
    is NEVER mutated or polluted across tests.
    """
    embedder = _DeterministicStubEmbedder()
    now_iso = "2026-11-10T08:00:00+07:00"

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA_SQL_SQLITE)
        conn.execute("PRAGMA foreign_keys = ON;")

        # Insert rubric + users
        conn.execute(
            "INSERT INTO rubric (school_id, school_name, max_credit) VALUES (?, ?, ?);",
            (1, "HCMUS", "[30, 20, 25, 25, 30]"),
        )
        conn.execute(
            """
            INSERT INTO users (
                user_id, username, email, school_id, start_year,
                weights, credits, preferred_topics, preferred_formats
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                "sv_plan_01",
                "sv_plan_01",
                "sv01@hcmus.edu.vn",
                1,
                2024,
                "[0.40, 0.20, 0.25, 0.15]",
                "[15, 15, 10, 10, 0]",
                '["AI", "Tình nguyện"]',
                '["Workshop", "Hội thảo"]',
            ),
        )
        conn.execute(
            """
            INSERT INTO users (
                user_id, username, email, school_id, start_year,
                weights, credits, preferred_topics, preferred_formats
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                "sv_conflict_01",
                "sv_conflict_01",
                "sv_conf@hcmus.edu.vn",
                1,
                2024,
                "[0.40, 0.20, 0.25, 0.15]",
                "[15, 15, 10, 10, 0]",
                '["AI"]',
                '["Workshop"]',
            ),
        )

        event_rows = [
            # 101: Free C1 seminar Mon afternoon (free in light_schedule)
            (
                101,
                "Hội thảo AI & Lập trình HCMUS",
                "Hội thảo chuyên đề AI và lập trình ứng dụng tại CS1. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-16T13:30:00+07:00",
                "2026-11-16T14:00:00+07:00",
                "2026-11-16T16:00:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "Miễn phí",
                1,
                5,
                "C1",
                "1.9",
            ),
            # 102: Registered C3 event with reg_end < ref_now, ev_end > ref_now, fee 40k (> profile 30k!)
            (
                102,
                "Workshop Văn hóa Nghệ thuật Đã Đăng Ký",
                "Workshop văn hóa nghệ thuật truyền thống. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-15T12:00:00+07:00",  # reg_end < 2026-11-16T08:00
                "2026-11-17T14:00:00+07:00",
                "2026-11-17T16:30:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "40.000 VNĐ",
                3,
                5,
                "C3",
                "3.5",
            ),
            # 103: in_progress C4 event on Wed afternoon (free in light_schedule)
            (
                103,
                "Chiến dịch Tình nguyện Cộng đồng Đang Tham Gia",
                "Hoạt động tình nguyện vì cộng đồng. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-15T18:00:00+07:00",
                "2026-11-18T14:00:00+07:00",
                "2026-11-18T16:30:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "Miễn phí",
                4,
                5,
                "C4",
                "4.3",
            ),
            # 104: status='done' C1 event (must be excluded by P5 F1!)
            (
                104,
                "Seminar Toán Tin Đã Hoàn Thành",
                "Seminar học thuật đã hoàn tất. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-19T08:00:00+07:00",
                "2026-11-19T09:00:00+07:00",
                "2026-11-19T11:00:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "Miễn phí",
                1,
                5,
                "C1",
                "1.9",
            ),
            # 105: status='interested' C3 event (NOT forced into C_user!)
            (
                105,
                "Hoạt động Quan tâm Chưa Đăng ký",
                "Sự kiện chỉ mới đánh dấu quan tâm. Cộng 3 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-19T13:00:00+07:00",
                "2026-11-19T14:00:00+07:00",
                "2026-11-19T16:30:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "Miễn phí",
                3,
                3,
                "C3",
                "3.5",
            ),
            # 106: High fee 60k C3 event (tests profile.max_budget_vnd vs planner.max_budget_vnd)
            (
                106,
                "Gala Âm nhạc Phí 60k",
                "Đêm gala âm nhạc sinh viên. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-20T18:00:00+07:00",
                "2026-11-20T18:30:00+07:00",
                "2026-11-20T21:00:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "60.000 VNĐ",
                3,
                5,
                "C3",
                "3.5",
            ),
            # 107: Mid fee 35k C4 event (passes profile 50k, tests planner budget 40k with pinned 102)
            (
                107,
                "Workshop Kỹ năng Hướng nghiệp Phí 35k",
                "Workshop kỹ năng mềm và phỏng vấn. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-21T08:00:00+07:00",
                "2026-11-21T08:30:00+07:00",
                "2026-11-21T10:30:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "35.000 VNĐ",
                4,
                5,
                "C4",
                "4.3",
            ),
            # 108: Online flexible multi-day event
            (
                108,
                "Cuộc thi ảnh Online Tri ân Thầy cô",
                "Cuộc thi ảnh trực tuyến mở tự do nhiều ngày. Cộng 5 điểm ĐRL.",
                1,
                "2026-11-01T08:00:00+07:00",
                "2026-11-22T20:00:00+07:00",
                "2026-11-18T19:00:00+07:00",
                "2026-11-22T23:59:00+07:00",
                "Online",
                "Miễn phí",
                3,
                5,
                "C3",
                "3.5",
            ),
            # 109: Overlaps Tue afternoon with 102 (used for sv_conflict_01 HTTP 400 validation)
            (
                109,
                "Workshop Trùng buổi Chiều T3",
                "Trùng giờ với sự kiện 102 để kiểm tra lỗi 400. Cộng 5 điểm ĐRL.",
                0,
                "2026-11-01T08:00:00+07:00",
                "2026-11-17T13:00:00+07:00",
                "2026-11-17T14:30:00+07:00",
                "2026-11-17T16:30:00+07:00",
                "Cơ sở 1 Nguyễn Văn Cừ",
                "Miễn phí",
                1,
                5,
                "C1",
                "1.9",
            ),
        ]

        cls_by_eid: Dict[int, Dict[str, Any]] = {}
        for row in event_rows:
            (
                eid,
                title,
                desc,
                is_online,
                reg_s,
                reg_e,
                ev_s,
                ev_e,
                loc,
                fee,
                cat,
                min_cred,
                grp,
                ref,
            ) = row
            conn.execute(
                """
                INSERT INTO events (
                    event_id, title, description, is_online, is_cancelled,
                    reg_start_datetime, reg_end_datetime,
                    event_start_datetime, event_end_datetime,
                    location, fee, created_at, updated_at, category, min_credit
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    eid,
                    title,
                    desc,
                    is_online,
                    reg_s,
                    reg_e,
                    ev_s,
                    ev_e,
                    loc,
                    fee,
                    now_iso,
                    now_iso,
                    cat,
                    min_cred,
                ),
            )
            cls_by_eid[eid] = {
                "status": "PREDICTED",
                "predicted_group_id": grp,
                "predicted_criterion_ref": ref,
                "predicted_criterion_name": f"Tiêu chí {ref}",
            }

        # Subscriptions for sv_plan_01:
        # 102=registered, 103=in_progress, 104=done, 105=interested
        for eid, st in (
            (102, "registered"),
            (103, "in_progress"),
            (104, "done"),
            (105, "interested"),
        ):
            conn.execute(
                "INSERT INTO event_subscription (user_id, event_id, role, status) VALUES (?, ?, 'participant', ?);",
                ("sv_plan_01", eid, st),
            )

        # Conflicting subscriptions for sv_conflict_01: 102 and 109 both Tue afternoon
        for eid in (102, 109):
            conn.execute(
                "INSERT INTO event_subscription (user_id, event_id, role, status) VALUES (?, ?, 'participant', 'registered');",
                ("sv_conflict_01", eid),
            )

        conn.commit()
        rows = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY event_id ASC;").fetchall()]
    finally:
        conn.close()

    pool: List[RecommendationCandidateInput] = []
    for row in rows:
        ev = db_row_to_event_normalized(row)
        eid = int(row["event_id"])
        pool.append(
            RecommendationCandidateInput(
                event=ev,
                classification=dict(cls_by_eid[eid]),
                event_vec=embedder.encode_passage(f"{ev.title} {ev.description}"),
            )
        )
    return pool


# ===========================================================================
# T1: Week Window Filtering, Online Classification & HCMUS 21-Session Mapping
# ===========================================================================


class TestT1WeekWindowAndSessions:
    def test_default_week_start_resolves_to_monday_of_reference_now(self) -> None:
        ev = _make_scored_candidate(
            "ev_thu",
            start_datetime="2026-11-19T14:00:00+07:00",
            end_datetime="2026-11-19T16:00:00+07:00",
        )
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            [ev],
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=None,
                weekly_target=5.0,
                reference_now="2026-11-19T10:30:00+07:00",  # Thursday
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.week_start.startswith("2026-11-16")
        assert res.week_end.startswith("2026-11-23")
        assert [e.event_id for e in res.core_events] == ["ev_thu"]
        assert res.core_events[0].display_track == "fixed_schedule"
        assert [e.event_id for e in res.timed_plan_events] == ["ev_thu"]
        assert res.metrics_core.timed_event_count == 1
        assert res.metrics_core.flexible_event_count == 0

    def test_week_window_boundaries_and_offline_missing_start_excluded(self) -> None:
        cands = [
            # Ends right at week_start (exclusive) -> outside
            _make_scored_candidate(
                "ev_before",
                start_datetime="2026-11-15T20:00:00+07:00",
                end_datetime="2026-11-16T00:00:00+07:00",
            ),
            # Starts right at week_end (exclusive) -> outside
            _make_scored_candidate(
                "ev_after",
                start_datetime="2026-11-23T00:00:00+07:00",
                end_datetime="2026-11-23T02:00:00+07:00",
            ),
            # Offline missing start_datetime -> missing_start_datetime
            _make_scored_candidate(
                "ev_off_nostart",
                online_mode="offline",
                start_datetime=None,
                end_datetime=None,
            ),
            # Hybrid missing start_datetime -> missing_start_datetime
            _make_scored_candidate(
                "ev_hyb_nostart",
                online_mode="hybrid",
                start_datetime=None,
                end_datetime=None,
            ),
            # Spans into week_start (Sun 20:00 -> Mon 10:00) -> INCLUDED, Mon morning j=0
            _make_scored_candidate(
                "ev_cross_start",
                start_datetime="2026-11-15T20:00:00+07:00",
                end_datetime="2026-11-16T10:00:00+07:00",
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=5.0),
            overrides={"prefer_cpsat": False},
        )
        excl = {row["event_id"]: row["reason_code"] for row in res.excluded_from_week}
        assert excl["ev_before"] == "outside_week_window"
        assert excl["ev_after"] == "outside_week_window"
        assert excl["ev_off_nostart"] == "missing_start_datetime"
        assert excl["ev_hyb_nostart"] == "missing_start_datetime"
        assert [e.event_id for e in res.core_events] == ["ev_cross_start"]
        assert res.core_events[0].display_track == "fixed_schedule"
        assert [e.event_id for e in res.timed_plan_events] == ["ev_cross_start"]

    def test_interval_conflicts_buffers_same_evening_and_missing_end_fallback(self) -> None:
        # 1B Interval conflict model:
        # (a) Two offline events on same evening (18:00-19:00 and 20:00-21:00, gap=60m >= 30m) BOTH selectable!
        # (b) Two offline events with 20m < 30m gap (Tue 09:00-10:00 and 10:20-11:20) CANNOT both be selected!
        # (c) Two online events with 0m gap (Wed 19:00-20:00 and 20:00-21:00) BOTH allowed by online_buffer_min=0!
        # (d) Missing end_datetime defaults to +120m (Thu 12:00 -> 12:00-14:00).
        cands = [
            _make_scored_candidate(
                "ev_mon_eve1",
                start_datetime=_slot_iso(0, 18, 0),
                end_datetime=_slot_iso(0, 19, 0),
                online_mode="offline",
                expected_points=3.0,
            ),
            _make_scored_candidate(
                "ev_mon_eve2",
                start_datetime=_slot_iso(0, 20, 0),
                end_datetime=_slot_iso(0, 21, 0),
                online_mode="offline",
                expected_points=3.0,
            ),
            _make_scored_candidate(
                "ev_tue_off1",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 10, 0),
                online_mode="offline",
                expected_points=3.0,
                interest=0.95,
                fit=0.95,
            ),
            _make_scored_candidate(
                "ev_tue_off2_20m_gap",
                start_datetime=_slot_iso(1, 10, 20),
                end_datetime=_slot_iso(1, 11, 20),
                online_mode="offline",
                expected_points=3.0,
                interest=0.50,
                fit=0.50,
            ),
            _make_scored_candidate(
                "ev_wed_on1",
                start_datetime=_slot_iso(2, 19, 0),
                end_datetime=_slot_iso(2, 20, 0),
                online_mode="online",
                expected_points=3.0,
            ),
            _make_scored_candidate(
                "ev_wed_on2_0m_gap",
                start_datetime=_slot_iso(2, 20, 0),
                end_datetime=_slot_iso(2, 21, 0),
                online_mode="online",
                expected_points=3.0,
            ),
            _make_scored_candidate(
                "ev_thu_1200_noend",
                start_datetime=_slot_iso(3, 12, 0),
                end_datetime=None,
                online_mode="offline",
                expected_points=3.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=18.0,
                max_events_k=6,
                max_optional_k=2,
            ),
            overrides={"prefer_cpsat": False},
        )
        all_by_id = {e.event_id: e for e in (*res.core_events, *res.optional_events)}
        # Same-evening offline events with 60m gap both selected
        assert "ev_mon_eve1" in all_by_id
        assert "ev_mon_eve2" in all_by_id
        # Offline events with 20m < 30m gap conflict -> at most 1 selected
        assert len({"ev_tue_off1", "ev_tue_off2_20m_gap"} & set(all_by_id)) == 1
        # Online events with 0m gap both allowed by online_buffer_min=0
        assert "ev_wed_on1" in all_by_id
        assert "ev_wed_on2_0m_gap" in all_by_id
        # Missing end_datetime defaults to 120 min
        assert "ev_thu_1200_noend" in all_by_id
        assert all_by_id["ev_thu_1200_noend"].duration_min == 120
        assert all_by_id["ev_thu_1200_noend"].display_track == "fixed_schedule"

    def test_2n1d_offline_blocks_sessions_while_3plus_days_is_long_campaign(self) -> None:
        # 2N1D offline: Sat 10:00 -> Sun 23:59 (diff = 1 day < 3) -> Case D blocks j=15..20
        camp_2n1d = _make_scored_candidate(
            "ev_camp_2n1d",
            start_datetime="2026-11-21T10:00:00+07:00",
            end_datetime="2026-11-22T23:59:00+07:00",
            online_mode="offline",
            expected_points=10.0,
            parent_group_id="C3",
            rubric_item_id="3.5",
            interest=0.90,
            fit=0.90,
        )
        # Conflicts with 2N1D on Sun morning (j=18)
        sun_morning = _make_scored_candidate(
            "ev_sun_clash",
            start_datetime="2026-11-22T08:30:00+07:00",
            end_datetime="2026-11-22T11:00:00+07:00",
            online_mode="offline",
            expected_points=5.0,
            parent_group_id="C1",
            rubric_item_id="1.9",
            interest=0.95,
            fit=0.95,
        )
        # >= 3 days offline campaign (Mon 08:00 -> Thu 17:00, diff=3 days) -> Case B long_campaign, a_ij=0
        long_camp = _make_scored_candidate(
            "ev_long_3d",
            start_datetime="2026-11-16T08:00:00+07:00",
            end_datetime="2026-11-19T17:00:00+07:00",
            online_mode="offline",
            expected_points=5.0,
            parent_group_id="C4",
            rubric_item_id="4.3",
            interest=0.90,
            fit=0.90,
        )
        # Normal offline event during Mon morning (same day as long_camp -> must NOT conflict!)
        mon_morn = _make_scored_candidate(
            "ev_mon_ok",
            start_datetime="2026-11-16T08:30:00+07:00",
            end_datetime="2026-11-16T10:30:00+07:00",
            online_mode="offline",
            expected_points=5.0,
            parent_group_id="C1",
            rubric_item_id="1.9",
            interest=0.90,
            fit=0.90,
        )

        planner = WeeklySchedulePlanner()
        res = planner.plan(
            [camp_2n1d, sun_morning, long_camp, mon_morn],
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=20.0,
                max_events_k=4,
                confirmed_event_ids=["ev_camp_2n1d"],
            ),
            overrides={"prefer_cpsat": False},
        )
        all_by_id = {e.event_id: e for e in (*res.core_events, *res.optional_events)}
        # 2N1D blocks [Sat 10:00, Sun 23:59) and is capped at 480 min
        assert "ev_camp_2n1d" in all_by_id
        assert all_by_id["ev_camp_2n1d"].display_track == "fixed_schedule"
        assert all_by_id["ev_camp_2n1d"].is_long_campaign is False
        assert all_by_id["ev_camp_2n1d"].duration_min == 480
        assert any(t.event_id == "ev_camp_2n1d" for t in res.timed_plan_events)
        # Sun morning event is blocked by 2N1D!
        assert "ev_sun_clash" not in all_by_id
        # Long campaign (>=3 days) is unblocked and coexists with Mon morning
        assert "ev_long_3d" in all_by_id
        assert "ev_mon_ok" in all_by_id
        lc = all_by_id["ev_long_3d"]
        assert lc.display_track == "long_campaign"
        assert lc.is_long_campaign is True
        assert lc.duration_min == 60
        assert "long_campaign_unblocked" in lc.warnings
        assert any(f.event_id == "ev_long_3d" for f in res.flexible_events)
        assert not any(t.event_id == "ev_long_3d" for t in res.timed_plan_events)

    def test_online_flexible_vs_online_fixed_blocking_offline(self) -> None:
        cands = [
            # (A1) Online start=None with valid reg window in week -> online_flexible
            _make_scored_candidate(
                "on_a1_valid",
                online_mode="online",
                start_datetime=None,
                end_datetime=None,
                reg_start_datetime="2026-11-10T00:00:00+07:00",
                reg_end_datetime="2026-11-20T23:59:00+07:00",
                expected_points=4.0,
                parent_group_id="C1",
            ),
            # (A1-out) Online start=None with reg_end <= week_start -> excluded
            _make_scored_candidate(
                "on_a1_expired_reg",
                online_mode="online",
                start_datetime=None,
                end_datetime=None,
                reg_end_datetime="2026-11-16T00:00:00+07:00",
                expected_points=4.0,
            ),
            # (A1-out2) Online start=None with reg_start >= week_end -> excluded
            _make_scored_candidate(
                "on_a1_future_reg",
                online_mode="online",
                start_datetime=None,
                end_datetime=None,
                reg_start_datetime="2026-11-23T00:00:00+07:00",
                reg_end_datetime="2026-11-28T23:59:00+07:00",
                expected_points=4.0,
            ),
            # (A2) Online start=00:00:00 & end=None (with online_mode=None, is_online=True!)
            _make_scored_candidate(
                "on_a2_midnight",
                online_mode=None,
                is_online=True,
                start_datetime="2026-11-19T00:00:00+07:00",
                end_datetime=None,
                expected_points=4.0,
                parent_group_id="C3",
            ),
            # (A3-multiday) Online multi-day (like id=21) -> online_flexible
            _make_scored_candidate(
                "on_a3_multi",
                online_mode="online",
                start_datetime="2026-11-20T19:00:00+07:00",
                end_datetime="2026-11-24T23:59:00+07:00",
                expected_points=4.0,
                parent_group_id="C3",
            ),
            # (A3-gt6h) Online same-day > 6h (08:00-15:00 = 7h) -> online_flexible
            _make_scored_candidate(
                "on_a3_gt6h",
                online_mode="online",
                start_datetime="2026-11-18T08:00:00+07:00",
                end_datetime="2026-11-18T15:00:00+07:00",
                expected_points=4.0,
                parent_group_id="C4",
            ),
            # (D-fixed) Online <= 6h same day (Thu 19:00-20:30, j=11) -> fixed_schedule
            _make_scored_candidate(
                "on_fixed_thu",
                online_mode="online",
                start_datetime="2026-11-19T19:00:00+07:00",
                end_datetime="2026-11-19T20:30:00+07:00",
                expected_points=5.0,
                parent_group_id="C1",
                interest=0.95,
                fit=0.95,
            ),
            # Offline Thu 19:00-21:00 (j=11) -> MUST conflict with on_fixed_thu!
            _make_scored_candidate(
                "off_thu_clash",
                online_mode="offline",
                start_datetime="2026-11-19T19:00:00+07:00",
                end_datetime="2026-11-19T21:00:00+07:00",
                expected_points=5.0,
                parent_group_id="C4",
                interest=0.90,
                fit=0.90,
            ),
        ]

        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=21.0,
                max_events_k=6,
                confirmed_event_ids=["on_fixed_thu"],
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )

        excl = {row["event_id"]: row["reason_code"] for row in res.excluded_from_week}
        assert excl["on_a1_expired_reg"] == "registration_closed"
        assert excl["on_a1_future_reg"] == "outside_week_window"

        all_items = {e.event_id: e for e in (*res.core_events, *res.optional_events)}
        # Online fixed blocks offline in Thu evening
        assert "on_fixed_thu" in all_items
        assert "off_thu_clash" not in all_items
        on_fix = all_items["on_fixed_thu"]
        assert on_fix.display_track == "fixed_schedule"
        assert on_fix.is_online_flexible is False
        assert any(t.event_id == "on_fixed_thu" and t.tier == "pinned" for t in res.timed_plan_events)

        # All 4 online_flexible variants kept with blocks_time=False, duration=60, in flexible_events, NOT timed_plan_events
        flex_ids = {f.event_id for f in res.flexible_events}
        timed_ids = {t.event_id for t in res.timed_plan_events}
        for fid in ("on_a1_valid", "on_a2_midnight", "on_a3_multi", "on_a3_gt6h"):
            assert fid in all_items
            item = all_items[fid]
            assert item.display_track == "online_flexible"
            assert item.is_online_flexible is True
            assert item.duration_min == 60
            assert fid in flex_ids
            assert fid not in timed_ids
        assert "online_no_fixed_time" in all_items["on_a1_valid"].warnings

    def test_offline_date_only_unscheduled_4a(self) -> None:
        # 4A: Offline start=00:00:00 & end=None on Wed -> date_only_unscheduled in flexible_events,
        # blocks_time=False (does NOT block timed offline event on same Wed morning!), warning missing_exact_time
        cands = [
            _make_scored_candidate(
                "off_date_only",
                online_mode="offline",
                start_datetime="2026-11-18T00:00:00+07:00",
                end_datetime=None,
                expected_points=3.0,
            ),
            _make_scored_candidate(
                "off_wed_timed",
                online_mode="offline",
                start_datetime="2026-11-18T08:00:00+07:00",
                end_datetime="2026-11-18T10:00:00+07:00",
                expected_points=4.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=7.0, max_events_k=4),
            overrides={"prefer_cpsat": False},
        )
        by_id = {e.event_id: e for e in res.core_events}
        assert len(by_id) == 2

        date_only = by_id["off_date_only"]
        assert date_only.display_track == "date_only_unscheduled"
        assert "missing_exact_time" in date_only.warnings
        assert any(f.event_id == "off_date_only" for f in res.flexible_events)
        assert not any(t.event_id == "off_date_only" for t in res.timed_plan_events)

        assert by_id["off_wed_timed"].display_track == "fixed_schedule"
        assert any(t.event_id == "off_wed_timed" for t in res.timed_plan_events)

    def test_unknown_fee_defaults_to_zero_with_fee_unknown_flag_and_to_dict(self) -> None:
        ev = _make_scored_candidate(
            "ev_fee_none",
            start_datetime=_slot_iso(0, 9, 0),
            end_datetime=_slot_iso(0, 11, 0),
            fee_vnd=None,
            expected_points=5.0,
        )
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            [ev],
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                max_budget_vnd=0,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        item = res.core_events[0]
        assert item.fee_vnd == 0
        assert item.fee_unknown is True
        as_dict = res.to_dict()
        assert as_dict["status"] == "optimal"
        assert as_dict["core_events"][0]["fee_unknown"] is True
        assert isinstance(as_dict["timed_plan_events"], list)
        assert isinstance(as_dict["personal_events"], list)
        assert isinstance(as_dict["flexible_events"], list)


# ===========================================================================
# T2: 2-Tier Caps, Target Auto-Clamping, Ordering, session_grid & M6 Verify
# ===========================================================================


class TestT2CapsClampingOrderingAndVerification:
    def test_group_cap_stops_excess_gain_and_redundant_event(self) -> None:
        # R_C1 = 8.0, 3 C1 events of 5.0 pts each -> max achievable = 8.0, picks only 2 events!
        shortfall = _make_shortfall({"C1": 22.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0})
        cands = [
            _make_scored_candidate(
                f"c1_{i}",
                start_datetime=_slot_iso(i, 8, 30),
                end_datetime=_slot_iso(i, 10, 30),
                parent_group_id="C1",
                rubric_item_id="1.9",
                expected_points=5.0,
                interest=0.75,
                fit=0.80,
            )
            for i in range(3)
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=15.0, max_events_k=4),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "partial_target"
        assert res.max_achievable_points == pytest.approx(8.0)
        assert res.metrics_core.points_gained_by_group["C1"] == pytest.approx(8.0)
        assert res.metrics_core.total_points_gained == pytest.approx(8.0)
        assert res.shortfall_points == pytest.approx(7.0)
        # 2 events (5+5 -> 8) already hit the C1 cap; 3rd adds 0 marginal points -> must NOT be in core
        assert len(res.core_events) == 2

    def test_total_cap_100_when_group_caps_sum_exceeds_remaining_total(self) -> None:
        # current_total = 80 -> R_total = 20, even though R_C1 = 15 and R_C3 = 15 (sum=30 > 20)
        shortfall = _make_shortfall({"C1": 15.0, "C2": 20.0, "C3": 10.0, "C4": 25.0, "C5": 10.0})
        assert shortfall.current_total == pytest.approx(80.0)
        assert shortfall.remaining_cap_by_group["C1"] == pytest.approx(15.0)
        assert shortfall.remaining_cap_by_group["C3"] == pytest.approx(15.0)

        cands = [
            _make_scored_candidate("c1_a", start_datetime=_slot_iso(0, 8, 30), end_datetime=_slot_iso(0, 10, 30), parent_group_id="C1", rubric_item_id="1.9", expected_points=8.0),
            _make_scored_candidate("c1_b", start_datetime=_slot_iso(1, 8, 30), end_datetime=_slot_iso(1, 10, 30), parent_group_id="C1", rubric_item_id="1.9", expected_points=7.0),
            _make_scored_candidate("c3_a", start_datetime=_slot_iso(2, 8, 30), end_datetime=_slot_iso(2, 10, 30), parent_group_id="C3", rubric_item_id="3.5", expected_points=8.0),
            _make_scored_candidate("c3_b", start_datetime=_slot_iso(3, 8, 30), end_datetime=_slot_iso(3, 10, 30), parent_group_id="C3", rubric_item_id="3.5", expected_points=7.0),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=25.0, max_events_k=4),
            overrides={"prefer_cpsat": False},
        )
        assert res.raw_target_points == pytest.approx(25.0)
        assert res.target_points == pytest.approx(20.0)
        assert res.target_capped_by_total is True
        assert "target_capped_by_remaining_total" in res.warnings
        assert res.status == "optimal"
        assert res.is_target_feasible is True
        assert res.metrics_core.total_points_gained == pytest.approx(20.0)
        assert res.metrics_core.projected_total_score == pytest.approx(100.0)

    def test_raw_target_clamping_at_92_pts_still_runs_step3_optional(self) -> None:
        # Student at 92/100 (R_total = 8.0), enters raw_target = 15.0 -> clamped to 8.0
        # Hitting 100/100 -> optimal + runs Step 3 Optional for a high-suitability event!
        shortfall = _make_shortfall({"C1": 20.0, "C2": 20.0, "C3": 20.0, "C4": 20.0, "C5": 12.0})
        assert shortfall.current_total == pytest.approx(92.0)

        cands = [
            _make_scored_candidate(
                "ev_core_8",
                start_datetime=_slot_iso(0, 8, 30),
                end_datetime=_slot_iso(0, 10, 30),
                parent_group_id="C1",
                expected_points=8.0,
                interest=0.70,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_opt_hot",
                start_datetime=_slot_iso(1, 14, 0),
                end_datetime=_slot_iso(1, 16, 0),
                parent_group_id="C3",
                rubric_item_id="3.5",
                expected_points=5.0,
                interest=0.95,
                fit=0.95,  # u = 0.95 > theta=0.60 even with deltaG=0!
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=15.0, max_events_k=1, max_optional_k=2),
            overrides={"prefer_cpsat": False},
        )
        assert res.raw_target_points == pytest.approx(15.0)
        assert res.target_points == pytest.approx(8.0)
        assert res.target_capped_by_total is True
        assert "target_capped_by_remaining_total" in res.warnings
        assert res.status == "optimal"
        assert res.is_target_feasible is True
        assert res.metrics_core.projected_total_score == pytest.approx(100.0)
        assert [e.event_id for e in res.core_events] == ["ev_core_8"]
        assert [e.event_id for e in res.optional_events] == ["ev_opt_hot"]
        assert res.optional_events[0].marginal_effective_points == pytest.approx(0.0)

    def test_rule_fallback_conservative_p_i_formula(self) -> None:
        # p_i = 0.7 * min_points + 0.3 * expected_points = 0.7 * 3.0 + 0.3 * 5.0 = 3.6
        ev = _make_scored_candidate(
            "ev_fb",
            start_datetime=_slot_iso(0, 8, 30),
            end_datetime=_slot_iso(0, 10, 30),
            expected_points=5.0,
            min_points=3.0,
            max_points=10.0,
            credit_source="rule_fallback",
        )
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            [ev],
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=3.5, max_events_k=2),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert res.core_events[0].expected_points == pytest.approx(3.6, abs=1e-4)
        assert res.metrics_core.total_points_gained == pytest.approx(3.6, abs=0.01)

    def test_deterministic_ordering_session_grid_and_module6_post_verification(self) -> None:
        # Mix mandatory -> pinned -> core (early, late, flexible) + 2 optional items
        # R_C1 = 7.0, R_C3 = 15.0, R_C4 = 2.0, R_total = 29.0 (so ev_core_late's 3 pts in C1
        # are strictly required alongside pinned(4)+early(5)+flex(5) to hit Target=17 with K=4!)
        shortfall = _make_shortfall({"C1": 23.0, "C2": 15.0, "C3": 10.0, "C4": 23.0, "C5": 0.0})
        cands = [
            _make_scored_candidate(
                "ev_mand",
                title="Tuần SHCD 6.4",
                start_datetime=_slot_iso(4, 14, 0),  # Fri afternoon (late date, but tier=mandatory comes FIRST!)
                end_datetime=_slot_iso(4, 16, 0),
                parent_group_id="P",
                rubric_item_id="6.4",
                is_mandatory=True,
            ),
            _make_scored_candidate(
                "ev_pinned",
                title="Pinned Thu",
                start_datetime=_slot_iso(3, 14, 0),  # Thu afternoon (tier=pinned comes SECOND!)
                end_datetime=_slot_iso(3, 16, 0),
                parent_group_id="C1",
                rubric_item_id="1.9",
                expected_points=4.0,
                interest=0.70,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_core_late",
                title="Core Wed",
                start_datetime=_slot_iso(2, 9, 0),
                end_datetime=_slot_iso(2, 11, 0),
                parent_group_id="C1",
                rubric_item_id="1.9",
                expected_points=5.0,  # marginal = 3.0 since pinned took 4.0 of R_C1=7.0!
                interest=0.85,
                fit=0.85,
            ),
            _make_scored_candidate(
                "ev_core_early",
                title="Core Mon",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                parent_group_id="C3",
                rubric_item_id="3.5",
                expected_points=5.0,
                interest=0.85,
                fit=0.85,
            ),
            _make_scored_candidate(
                "ev_core_flex",
                title="Core Online Flex",
                online_mode="online",
                start_datetime=None,
                end_datetime=None,
                reg_end_datetime="2026-11-21T23:59:00+07:00",
                parent_group_id="C3",
                rubric_item_id="3.5",
                expected_points=5.0,
                interest=0.85,
                fit=0.90,
            ),
            _make_scored_candidate(
                "ev_opt_low",
                title="Optional Lower Util",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                parent_group_id="C4",
                rubric_item_id="4.3",
                expected_points=1.0,
                interest=0.80,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_opt_high",
                title="Optional Higher Util",
                start_datetime=_slot_iso(5, 9, 0),
                end_datetime=_slot_iso(5, 11, 0),
                parent_group_id="C4",
                rubric_item_id="4.3",
                expected_points=2.0,
                interest=0.95,
                fit=0.95,
            ),
        ]

        engine = RubricCreditEngine()
        planner = WeeklySchedulePlanner(credit_engine=engine)
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=17.0,
                max_events_k=4,
                max_optional_k=2,
                confirmed_event_ids=["ev_pinned"],
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )

        assert res.status == "optimal"
        # D-P7P-15 core order: mandatory -> pinned -> core (start asc, flexible last)
        assert [e.event_id for e in res.core_events] == [
            "ev_mand",
            "ev_pinned",
            "ev_core_early",
            "ev_core_late",
            "ev_core_flex",
        ]
        assert [e.tier for e in res.core_events] == ["mandatory", "pinned", "core", "core", "core"]
        # Sequential marginal_effective_points: mand=0, pinned=4, early=5, late=3 (C1 capped at 7!), flex=5
        assert [round(e.marginal_effective_points, 4) for e in res.core_events] == [0.0, 4.0, 5.0, 3.0, 5.0]
        assert sum(e.marginal_effective_points for e in res.core_events) == pytest.approx(
            res.metrics_core.total_points_gained
        )

        # D-P7P-15 optional order: optional_net_utility desc
        assert [e.event_id for e in res.optional_events] == ["ev_opt_high", "ev_opt_low"]
        assert (res.optional_events[0].optional_net_utility or 0.0) > (
            res.optional_events[1].optional_net_utility or 0.0
        )

        # Verify timed_plan_events (sorted chronologically) & flexible_events partition
        assert [t.event_id for t in res.timed_plan_events] == [
            "ev_core_early",
            "ev_opt_low",
            "ev_core_late",
            "ev_pinned",
            "ev_mand",
            "ev_opt_high",
        ]
        assert [t.tier for t in res.timed_plan_events] == [
            "core",
            "optional",
            "core",
            "pinned",
            "mandatory",
            "optional",
        ]
        assert [f.event_id for f in res.flexible_events] == ["ev_core_flex"]
        assert res.metrics_core.timed_event_count == 4
        assert res.metrics_core.flexible_event_count == 1
        assert res.metrics_total.timed_event_count == 6
        assert res.metrics_total.flexible_event_count == 1

        _assert_plan_invariants(
            res,
            max_events_k=4,
            max_optional_k=2,
            max_budget_vnd=None,
            shortfall=shortfall,
            mandatory_ids=["ev_mand"],
        )

        # Post-verification independently against Module 6 RubricCreditEngine
        provider = DemoCreditProvider(credit_engine=engine)
        base_ledger = provider.build_ledger_from_group_totals(shortfall.current_by_group, target_total=85.0)
        base_eval = engine.evaluate_ledger(base_ledger)

        for items, metrics in (
            (res.core_events, res.metrics_core),
            ([*res.core_events, *res.optional_events], res.metrics_total),
        ):
            entries = list(base_ledger.entries)
            for item in items:
                if item.expected_points > 0 and item.rubric_item_id:
                    entries.append(
                        LedgerEntry(
                            rubric_item_id=item.rubric_item_id,
                            points=item.expected_points,
                            source="planner_verify",
                        )
                    )
            eval_after = engine.evaluate_ledger(
                UserLedger(entries=entries, use_default_compliance_baseline=False, target_total=85.0)
            )
            m6_gain = eval_after.total_score - base_eval.total_score
            assert abs(metrics.total_points_gained - m6_gain) <= 0.01
            assert abs(metrics.projected_total_score - eval_after.total_score) <= 0.01


# ===========================================================================
# T3: Step 1 -> Step 2 Branching (feasible, partial_target, Target==0, empty)
# ===========================================================================


class TestT3StepBranching:
    def test_feasible_runs_step3_and_returns_optimal(self) -> None:
        cands = [
            _make_scored_candidate("ev_1", start_datetime=_slot_iso(0, 8, 30), end_datetime=_slot_iso(0, 10, 30), expected_points=6.0, interest=0.80, fit=0.85),
            _make_scored_candidate("ev_2", start_datetime=_slot_iso(1, 8, 30), end_datetime=_slot_iso(1, 10, 30), expected_points=6.0, interest=0.90, fit=0.90),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=5.0, max_events_k=1, max_optional_k=1),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert res.is_target_feasible is True
        assert res.shortfall_points == pytest.approx(0.0)
        assert len(res.core_events) == 1
        assert len(res.optional_events) == 1

    def test_partial_target_skips_step3_and_tie_breaker_picks_lower_cost(self) -> None:
        # Target = 20.0, K = 1, max achievable G* = 8.0 -> partial_target
        # Two tied 8-pt events: ev_low_cost vs ev_high_cost; tie-breaker MUST pick ev_low_cost!
        # Plus a 3rd high-suitability event in another slot that MUST NOT appear in optional_events.
        cands = [
            _make_scored_candidate(
                "ev_high_cost",
                start_datetime=_slot_iso(0, 8, 0),
                end_datetime=_slot_iso(0, 12, 0),  # 240 min
                online_mode="offline",
                estimated_travel_min=45,
                expected_points=8.0,
                interest=0.25,
                fit=0.30,
            ),
            _make_scored_candidate(
                "ev_low_cost",
                start_datetime=_slot_iso(1, 19, 0),
                end_datetime=_slot_iso(1, 20, 0),  # 60 min online
                online_mode="online",
                estimated_travel_min=0,
                expected_points=8.0,
                interest=0.92,
                fit=0.95,
            ),
            _make_scored_candidate(
                "ev_extra_opt",
                start_datetime=_slot_iso(2, 19, 0),
                end_datetime=_slot_iso(2, 20, 0),
                online_mode="online",
                expected_points=4.0,
                interest=0.99,
                fit=0.99,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=20.0,
                mode="balanced",
                max_events_k=1,
                max_optional_k=2,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "partial_target"
        assert res.is_target_feasible is False
        assert res.max_achievable_points == pytest.approx(8.0)
        assert res.shortfall_points == pytest.approx(12.0)
        assert res.optional_events == []
        assert [e.event_id for e in res.core_events] == ["ev_low_cost"]
        assert res.core_events[0].mode_cost < 3.0

    def test_target_zero_keeps_only_c_in_core_and_runs_step3(self) -> None:
        cands = [
            _make_scored_candidate("ev_pin", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0), expected_points=4.0, interest=0.50, fit=0.70),
            _make_scored_candidate("ev_mand", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0), parent_group_id="P", rubric_item_id="6.4", is_mandatory=True),
            _make_scored_candidate("ev_weak", start_datetime=_slot_iso(2, 9, 0), end_datetime=_slot_iso(2, 11, 0), expected_points=5.0, interest=0.20, fit=0.30),
            _make_scored_candidate("ev_strong", start_datetime=_slot_iso(3, 9, 0), end_datetime=_slot_iso(3, 11, 0), expected_points=5.0, interest=0.95, fit=0.90),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=0.0,
                max_events_k=3,
                max_optional_k=2,
                confirmed_event_ids=["ev_pin"],
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert res.is_target_feasible is True
        assert res.target_points == pytest.approx(0.0)
        assert res.target_source == "weekly_target"
        assert [e.event_id for e in res.core_events] == ["ev_mand", "ev_pin"]
        assert [e.event_id for e in res.optional_events] == ["ev_strong"]

    def test_empty_pool_and_semester_shortfall_target_source(self) -> None:
        # All candidates outside week window -> empty_pool
        outside = [
            _make_scored_candidate("ev_next_wk", start_datetime="2026-11-30T09:00:00+07:00", end_datetime="2026-11-30T11:00:00+07:00")
        ]
        shortfall = _make_shortfall({"C1": 20.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0}, target_total=75.0)
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            outside,
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=None),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "empty_pool"
        assert res.target_source == "semester_shortfall"
        assert res.raw_target_points == pytest.approx(20.0)
        assert res.core_events == []
        assert res.optional_events == []
        assert res.flexible_events == []
        assert res.metrics_core.event_count == 0
        assert res.metrics_total.event_count == 0
        assert len(res.excluded_from_week) == 1

        # Truly empty input list
        res_zero = planner.plan(
            [],
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=10.0),
            overrides={"prefer_cpsat": False},
        )
        assert res_zero.status == "empty_pool"
        assert res_zero.core_events == []
        assert res_zero.optional_events == []


# ===========================================================================
# T4: Distinct Behavior of fast, interest, balanced & cost_epsilon > 0
# ===========================================================================


class TestT4CorePlanModes:
    def test_three_modes_select_three_distinct_events_on_same_pool(self) -> None:
        # Three competing 10-pt options on distinct days, Target = 10.0, K = 1
        cands = [
            # Fast winner: ultra-short online, high Fit, terrible Interest
            _make_scored_candidate(
                "ev_fast_winner",
                start_datetime=_slot_iso(0, 19, 0),
                end_datetime=_slot_iso(0, 19, 30),  # 30 min
                online_mode="online",
                estimated_travel_min=0,
                expected_points=10.0,
                interest=0.10,
                fit=0.98,
            ),
            # Interest winner: huge Interest, bad Fit, long offline + far travel
            _make_scored_candidate(
                "ev_interest_winner",
                start_datetime=_slot_iso(1, 8, 0),
                end_datetime=_slot_iso(1, 12, 0),  # 240 min
                online_mode="offline",
                estimated_travel_min=45,
                expected_points=10.0,
                interest=0.98,
                fit=0.15,
            ),
            # Balanced winner: strong Interest + strong Fit + moderate effort
            _make_scored_candidate(
                "ev_balanced_winner",
                start_datetime=_slot_iso(2, 9, 0),
                end_datetime=_slot_iso(2, 10, 30),  # 90 min
                online_mode="offline",
                estimated_travel_min=10,
                expected_points=10.0,
                interest=0.80,
                fit=0.85,
            ),
        ]

        planner = WeeklySchedulePlanner()
        picked: Dict[str, str] = {}
        for mode in VALID_PLANNER_MODES:
            res = planner.plan(
                cands,
                shortfall=_make_shortfall(),
                request=PlannerRequest(
                    week_start=WEEK_START_STR,
                    weekly_target=10.0,
                    mode=mode,
                    max_events_k=1,
                    max_optional_k=0,
                ),
                overrides={"prefer_cpsat": False},
            )
            assert res.status == "optimal"
            assert res.mode == mode
            picked[mode] = res.core_events[0].event_id

        assert picked["fast"] == "ev_fast_winner"
        assert picked["interest"] == "ev_interest_winner"
        assert picked["balanced"] == "ev_balanced_winner"

    def test_interest_mode_avoids_per_event_trap_two_5pt_fun_beat_one_10pt_dull(self) -> None:
        # Exact scenario from §3.4 & T4:
        # 1x 10-pt dull event (Int=0.45) vs 2x 5-pt fun events (Int=0.85), Target = 10.0
        cands = [
            _make_scored_candidate(
                "ev_dull_10",
                start_datetime=_slot_iso(0, 19, 0),
                end_datetime=_slot_iso(0, 20, 0),
                online_mode="online",
                expected_points=10.0,
                interest=0.45,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_fun_5a",
                start_datetime=_slot_iso(1, 19, 0),
                end_datetime=_slot_iso(1, 20, 0),
                online_mode="online",
                expected_points=5.0,
                interest=0.85,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_fun_5b",
                start_datetime=_slot_iso(2, 19, 0),
                end_datetime=_slot_iso(2, 20, 0),
                online_mode="online",
                expected_points=5.0,
                interest=0.85,
                fit=0.80,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res_interest = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                mode="interest",
                max_events_k=3,
                max_optional_k=0,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res_interest.status == "optimal"
        assert {e.event_id for e in res_interest.core_events} == {"ev_fun_5a", "ev_fun_5b"}

        # Contrast: in fast mode, 1x 10-pt online event is faster than 2x 5-pt online events!
        res_fast = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                mode="fast",
                max_events_k=3,
                max_optional_k=0,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert {e.event_id for e in res_fast.core_events} == {"ev_dull_10"}

    def test_cost_epsilon_prevents_redundant_zero_gain_addition(self) -> None:
        # Target = 10.0 satisfied by ev_main; ev_zero has 0 pts and Int=1.0, Fit=1.0, online
        cands = [
            _make_scored_candidate(
                "ev_main",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                expected_points=10.0,
                interest=0.80,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_zero_perfect",
                start_datetime=_slot_iso(1, 19, 0),
                end_datetime=_slot_iso(1, 19, 15),
                online_mode="online",
                expected_points=0.0,
                is_credit_eligible=False,
                interest=1.0,
                fit=1.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        for mode in VALID_PLANNER_MODES:
            res = planner.plan(
                cands,
                shortfall=_make_shortfall(),
                request=PlannerRequest(
                    week_start=WEEK_START_STR,
                    weekly_target=10.0,
                    mode=mode,
                    max_events_k=4,
                    max_optional_k=0,
                ),
                overrides={"prefer_cpsat": False},
            )
            assert [e.event_id for e in res.core_events] == ["ev_main"]
            assert res.core_events[0].mode_cost >= 0.05

    def test_balanced_mode_respects_profile_weights_when_enabled(self) -> None:
        cands = [
            _make_scored_candidate(
                "ev_hi_int",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                expected_points=5.0,
                interest=0.95,
                fit=0.35,
            ),
            _make_scored_candidate(
                "ev_hi_fit",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                expected_points=5.0,
                interest=0.35,
                fit=0.95,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res_int = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=5.0, mode="balanced", max_events_k=1, max_optional_k=0),
            profile_weights=ScoringWeights(w1_gain=0.10, w2_interest=0.75, w3_fit=0.10, w4_urgency=0.05),
            overrides={"prefer_cpsat": False, "use_profile_weights_in_balanced": True},
        )
        res_fit = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=5.0, mode="balanced", max_events_k=1, max_optional_k=0),
            profile_weights=ScoringWeights(w1_gain=0.10, w2_interest=0.10, w3_fit=0.75, w4_urgency=0.05),
            overrides={"prefer_cpsat": False, "use_profile_weights_in_balanced": True},
        )
        assert res_int.core_events[0].event_id == "ev_hi_int"
        assert res_fit.core_events[0].event_id == "ev_hi_fit"


# ===========================================================================
# T5: Step 3 Optional Hurdle theta=0.60, Soft K+K_opt, Hard B & Zero Overlap
# ===========================================================================


class TestT5OptionalHurdleAndConstraints:
    def test_optional_hurdle_accepts_strong_and_zero_gain_high_suitability_rejects_weak(self) -> None:
        # Mirrors the 3 worked examples in §3.5:
        # Core hits C1 cap (R_C1=10.0)
        shortfall = _make_shortfall({"C1": 20.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0})
        cands = [
            _make_scored_candidate(
                "ev_core",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                parent_group_id="C1",
                expected_points=10.0,
                interest=0.80,
                fit=0.80,
            ),
            # Strong A: Int=0.85, Fit=0.80 -> u=0.83, +4 pts C3 -> net = 0.4*(4/10) + (0.83-0.60) = +0.39 > 0 -> ACCEPT
            _make_scored_candidate(
                "ev_opt_strong",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                parent_group_id="C3",
                rubric_item_id="3.5",
                expected_points=4.0,
                interest=0.85,
                fit=0.80,
            ),
            # Weak B: Int=0.25, Fit=0.40 -> u=0.31, +3 pts C4 -> net = 0.4*(3/10) + (0.31-0.60) = -0.17 < 0 -> REJECT
            _make_scored_candidate(
                "ev_opt_weak",
                start_datetime=_slot_iso(2, 9, 0),
                end_datetime=_slot_iso(2, 11, 0),
                parent_group_id="C4",
                rubric_item_id="4.3",
                expected_points=3.0,
                interest=0.25,
                fit=0.40,
            ),
            # Zero-gain C: Int=0.90, Fit=0.90 -> u=0.90, C1 already capped (deltaG=0) -> net = +0.30 > 0 -> ACCEPT
            _make_scored_candidate(
                "ev_opt_zero_gain_hot",
                start_datetime=_slot_iso(3, 9, 0),
                end_datetime=_slot_iso(3, 11, 0),
                parent_group_id="C1",
                rubric_item_id="1.9",
                expected_points=5.0,
                interest=0.90,
                fit=0.90,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                max_events_k=1,
                max_optional_k=3,
                max_budget_vnd=100000,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert [e.event_id for e in res.core_events] == ["ev_core"]
        opt_ids = [e.event_id for e in res.optional_events]
        assert opt_ids == ["ev_opt_strong", "ev_opt_zero_gain_hot"]
        assert "ev_opt_weak" not in opt_ids
        assert res.optional_events[0].optional_net_utility == pytest.approx(0.39, abs=1e-3)
        assert res.optional_events[1].optional_net_utility == pytest.approx(0.30, abs=1e-3)

    def test_weak_only_optional_pool_returns_empty_optional_events(self) -> None:
        cands = [
            _make_scored_candidate("ev_core", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0), expected_points=10.0),
            _make_scored_candidate("ev_weak1", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0), expected_points=2.0, interest=0.20, fit=0.30),
            _make_scored_candidate("ev_weak2", start_datetime=_slot_iso(2, 9, 0), end_datetime=_slot_iso(2, 11, 0), expected_points=1.0, interest=0.30, fit=0.35),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=10.0, max_events_k=2, max_optional_k=2),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert res.optional_events == []

    def test_optional_allows_exceeding_k_up_to_core_plus_k_opt(self) -> None:
        # K = 2, K_opt = 2 -> Core uses 2 regular events, 3 strong candidates remain -> Optional picks 2 (total = 4 > K)
        cands = [
            _make_scored_candidate(f"core_{i}", start_datetime=_slot_iso(i, 9, 0), end_datetime=_slot_iso(i, 11, 0), expected_points=5.0, interest=0.80, fit=0.80)
            for i in range(2)
        ] + [
            _make_scored_candidate(f"opt_{i}", start_datetime=_slot_iso(i + 2, 9, 0), end_datetime=_slot_iso(i + 2, 11, 0), expected_points=4.0, interest=0.90, fit=0.90)
            for i in range(3)
        ]
        shortfall = _make_shortfall()
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(week_start=WEEK_START_STR, weekly_target=10.0, max_events_k=2, max_optional_k=2),
            overrides={"prefer_cpsat": False},
        )
        assert len(res.core_events) == 2
        assert len(res.optional_events) == 2
        assert res.metrics_total.event_count == 4  # > K=2, <= len(Core) + K_opt = 4
        _assert_plan_invariants(res, max_events_k=2, max_optional_k=2, max_budget_vnd=None, shortfall=shortfall)

    def test_optional_enforces_hard_budget_b_and_zero_session_overlap(self) -> None:
        # B = 50_000; Core costs 30_000 on Mon morning (j=0)
        cands = [
            _make_scored_candidate(
                "ev_core_30k",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                fee_vnd=30000,
                expected_points=10.0,
            ),
            # Over budget if added (30k + 30k = 60k > 50k), despite huge utility!
            _make_scored_candidate(
                "ev_opt_30k_over",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                fee_vnd=30000,
                expected_points=8.0,
                interest=0.99,
                fit=0.99,
            ),
            # Overlaps Core on Mon morning (j=0), free, huge utility -> MUST be rejected!
            _make_scored_candidate(
                "ev_opt_clash_core",
                start_datetime=_slot_iso(0, 9, 30),
                end_datetime=_slot_iso(0, 11, 0),
                fee_vnd=0,
                expected_points=8.0,
                interest=0.99,
                fit=0.99,
            ),
            # Two optional candidates sharing Tue afternoon (j=4), both 20k -> at most ONE selected!
            _make_scored_candidate(
                "ev_opt_20k_a",
                start_datetime=_slot_iso(1, 14, 0),
                end_datetime=_slot_iso(1, 16, 0),
                fee_vnd=20000,
                expected_points=5.0,
                interest=0.95,
                fit=0.95,
            ),
            _make_scored_candidate(
                "ev_opt_20k_b",
                start_datetime=_slot_iso(1, 15, 0),
                end_datetime=_slot_iso(1, 17, 0),
                fee_vnd=20000,
                expected_points=4.0,
                interest=0.85,
                fit=0.85,
            ),
        ]
        shortfall = _make_shortfall()
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                max_events_k=1,  # Only ev_core_30k has 10 pts -> Core == [ev_core_30k]
                max_optional_k=3,
                max_budget_vnd=50000,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert [e.event_id for e in res.core_events] == ["ev_core_30k"]
        assert [e.event_id for e in res.optional_events] == ["ev_opt_20k_a"]
        assert res.metrics_total.total_fee_vnd == 50000
        assert res.metrics_total.remaining_budget_vnd == 0
        _assert_plan_invariants(res, max_events_k=1, max_optional_k=3, max_budget_vnd=50000, shortfall=shortfall)


# ===========================================================================
# T6: event_subscription, P5 Bypass, (C1)+(C1'), Mandatory 6.4, exclusive_with
# ===========================================================================


class TestT6SubscriptionsBypassMandatoryAndValidation:
    def test_p5_filter_confirmed_event_ids_bypass_f3_reg_end_f6_and_f8(self) -> None:
        # Direct unit test of HardConstraintFilter.filter_candidates(..., confirmed_event_ids=...)
        credit_provider = DemoCreditProvider()
        sched_provider = DemoScheduleProvider()
        # C1 already at cap 30/30 -> triggers F8 no_credit_gain for regular C1 events
        profile = DemoUserProfile(
            max_budget_vnd=20000,
            current_by_group={"C1": 30.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
            target_total=85.0,
            reference_now=REF_NOW_STR,
        )
        ledger = credit_provider.build_ledger_from_group_totals(profile.current_by_group, target_total=85.0)
        ref_now = datetime(2026, 11, 16, 8, 0, tzinfo=TZ)

        def _cand(eid: str, *, reg_end: str, start: str, end: Optional[str], fee: int, grp: str, ref: str):
            return RecommendationCandidateInput(
                event=EventNormalized(
                    event_id=eid,
                    title=f"Event {eid}",
                    start_datetime=start,
                    end_datetime=end,
                    reg_end_datetime=reg_end,
                    online_mode="online",
                    is_online=True,
                    fee_vnd=fee,
                ),
                classification={
                    "status": "PREDICTED",
                    "predicted_group_id": grp,
                    "predicted_criterion_ref": ref,
                },
            )

        cands = [
            # Confirmed: reg_end passed (Nov 15), ev_end still future (Nov 18), over budget (100k > 20k), C1 capped (F8)!
            _cand(
                "db_conf_ok",
                reg_end="2026-11-15T12:00:00+07:00",
                start="2026-11-18T14:00:00+07:00",
                end="2026-11-18T16:00:00+07:00",
                fee=100000,
                grp="C1",
                ref="1.9",
            ),
            # Same exact event NOT confirmed -> must be dropped for expired + over_budget + no_credit_gain!
            _cand(
                "db_reg_dropped",
                reg_end="2026-11-15T12:00:00+07:00",
                start="2026-11-18T14:00:00+07:00",
                end="2026-11-18T16:00:00+07:00",
                fee=100000,
                grp="C1",
                ref="1.9",
            ),
            # Confirmed but event ITSELF already ended (ev_end <= ref_now) -> STILL dropped by F3!
            _cand(
                "db_conf_ended",
                reg_end="2026-11-14T12:00:00+07:00",
                start="2026-11-15T14:00:00+07:00",
                end="2026-11-15T16:00:00+07:00",
                fee=0,
                grp="C3",
                ref="3.5",
            ),
            # Confirmed with missing end_datetime where start + 120m <= ref_now -> STILL dropped by F3!
            _cand(
                "db_conf_ended_fallback",
                reg_end="2026-11-14T12:00:00+07:00",
                start="2026-11-16T05:30:00+07:00",  # +120m = 07:30 <= 08:00
                end=None,
                fee=0,
                grp="C3",
                ref="3.5",
            ),
        ]

        flt = HardConstraintFilter()
        report = flt.filter_candidates(
            cands,
            profile=profile,
            schedule_provider=sched_provider,
            credit_provider=credit_provider,
            ledger=ledger,
            reference_now=ref_now,
            confirmed_event_ids=["db_conf_ok", "db_conf_ended", "db_conf_ended_fallback"],
        )
        elig_ids = {c.event.event_id for c in report.eligible}
        dropped_codes = {
            d.event.event_id: {r.code for r in d.reasons}
            for d in report.dropped
        }

        assert "db_conf_ok" in elig_ids
        assert "db_reg_dropped" in dropped_codes
        assert {"expired", "over_budget", "no_credit_gain"}.issubset(dropped_codes["db_reg_dropped"])
        assert "expired" in dropped_codes["db_conf_ended"]
        assert "expired" in dropped_codes["db_conf_ended_fallback"]

    def test_event_subscription_statuses_through_run_weekly_planner(self, tmp_path: Path) -> None:
        db_path = tmp_path / "subs_test.db"
        pool = _seed_temp_drl_db(db_path)
        embedder = _DeterministicStubEmbedder()
        sample_embs = np.asarray([c.event_vec for c in pool if c.event_vec is not None], dtype=np.float32)

        res = run_weekly_planner(
            {
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "max_budget_vnd": 30000,  # P5 F6: 102 is 40k > 30k, MUST bypass because registered!
                "current_by_group": {"C1": 15.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 10.0,  # 102 (5) + 103 (5) = 10 -> Target met by C_user!
                    "mode": "balanced",
                    "max_events_k": 3,
                    "max_optional_k": 0,
                    "max_budget_vnd": 50000,  # Planner weekly budget accommodates pinned 102 (40k)
                },
            },
            candidates=pool,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )

        pr = res["planner_result"]
        core_by_id = {e["event_id"]: e for e in pr["core_events"]}
        dropped_by_id = {d["event_id"]: {r["code"] for r in d["reasons"]} for d in res["dropped_events"]}

        # registered (db_102) & in_progress (db_103) -> C_user with tier="pinned"
        assert "db_102" in core_by_id and core_by_id["db_102"]["tier"] == "pinned"
        assert "db_103" in core_by_id and core_by_id["db_103"]["tier"] == "pinned"
        assert set(pr["constraints_applied"]["confirmed_event_ids"]) == {"db_102", "db_103"}

        # done (db_104) -> merged into participated_event_ids -> dropped by P5 F1
        assert "db_104" not in core_by_id
        assert "already_participated" in dropped_by_id.get("db_104", set())

        # interested (db_105) -> NOT forced into C_user (and target 10 already met by 102+103)
        assert "db_105" not in core_by_id
        assert "db_105" not in pr["constraints_applied"]["confirmed_event_ids"]

    def test_mandatory_6_4_occupies_session_while_exempt_from_k_and_b_and_c1_preserved(self) -> None:
        # K = 1, B = 20_000; C_user has 1 event (20_000 -> fills BOTH K and B!)
        # C_mand (6.4) has fee=50_000 on Tue afternoon (j=4) -> MUST succeed (exempt from K & B!)
        # AND C_mand blocks ev_clash_mand on Tue afternoon (j=4)!
        # Plus a free strong Optional event on Wed morning (j=6) to verify (C1)+(C1') preservation in Step 3!
        cands = [
            _make_scored_candidate(
                "ev_pinned_k1_b20k",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                fee_vnd=20000,
                expected_points=5.0,
                interest=0.70,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_mand_64",
                title="Tuần SHCD 6.4",
                start_datetime=_slot_iso(1, 14, 0),  # Tue afternoon j=4
                end_datetime=_slot_iso(1, 16, 0),
                fee_vnd=50000,  # Exempt from B!
                parent_group_id="P",
                rubric_item_id="6.4",
                is_mandatory=True,
            ),
            _make_scored_candidate(
                "ev_clash_mand",
                start_datetime=_slot_iso(1, 14, 30),  # Also Tue afternoon j=4 -> MUST BE BLOCKED!
                end_datetime=_slot_iso(1, 16, 30),
                fee_vnd=0,
                expected_points=10.0,
                interest=0.99,
                fit=0.99,
            ),
            _make_scored_candidate(
                "ev_free_opt",
                start_datetime=_slot_iso(2, 9, 0),  # Wed morning j=6
                end_datetime=_slot_iso(2, 11, 0),
                fee_vnd=0,
                expected_points=5.0,
                interest=0.95,
                fit=0.95,
            ),
        ]
        shortfall = _make_shortfall()
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                max_events_k=1,  # |C_user| == K == 1!
                max_optional_k=2,
                max_budget_vnd=20000,  # sum(d_i for C_user) == B == 20_000!
                confirmed_event_ids=["ev_pinned_k1_b20k"],
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        core_tiers = {e.event_id: e.tier for e in res.core_events}
        assert core_tiers == {"ev_mand_64": "mandatory", "ev_pinned_k1_b20k": "pinned"}
        assert [e.event_id for e in res.optional_events] == ["ev_free_opt"]
        assert "ev_clash_mand" not in {e.event_id for e in (*res.core_events, *res.optional_events)}
        # C_mand occupies Tue afternoon in timed_plan_events
        assert any(
            t.event_id == "ev_mand_64" and t.tier == "mandatory" and t.display_track == "fixed_schedule"
            for t in res.timed_plan_events
        )
        # Budget only counts C_user (20_000), exempting C_mand (50_000)
        assert res.metrics_core.remaining_budget_vnd == 0
        assert res.metrics_total.remaining_budget_vnd == 0

    def test_exclusive_with_pairs_never_co_selected_symmetric_and_one_sided(self) -> None:
        # 5.1 <-> 5.2 (symmetric in rubric.yaml) and 2.3 -> 2.2 (one-sided in rubric.yaml!)
        cands = [
            _make_scored_candidate(
                "ev_5_1",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                parent_group_id="C5",
                rubric_item_id="5.1",
                expected_points=8.0,
                interest=0.95,
                fit=0.95,
            ),
            _make_scored_candidate(
                "ev_5_2",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                parent_group_id="C5",
                rubric_item_id="5.2",
                expected_points=8.0,
                interest=0.94,
                fit=0.94,
            ),
            _make_scored_candidate(
                "ev_2_2",
                start_datetime=_slot_iso(2, 9, 0),
                end_datetime=_slot_iso(2, 11, 0),
                parent_group_id="C2",
                rubric_item_id="2.2",
                expected_points=5.0,
                interest=0.95,
                fit=0.95,
            ),
            _make_scored_candidate(
                "ev_2_3",
                start_datetime=_slot_iso(3, 9, 0),
                end_datetime=_slot_iso(3, 11, 0),
                parent_group_id="C2",
                rubric_item_id="2.3",
                expected_points=5.0,
                interest=0.94,
                fit=0.94,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=13.0,
                max_events_k=4,
                max_optional_k=3,
            ),
            overrides={"prefer_cpsat": False},
        )
        all_ids = {e.event_id for e in (*res.core_events, *res.optional_events)}
        assert not ({"ev_5_1", "ev_5_2"} <= all_ids), f"Mutually exclusive 5.1 & 5.2 co-selected: {all_ids}"
        assert not ({"ev_2_2", "ev_2_3"} <= all_ids), f"Mutually exclusive 2.2 & 2.3 co-selected: {all_ids}"
        assert len(all_ids & {"ev_5_1", "ev_5_2"}) == 1
        assert len(all_ids & {"ev_2_2", "ev_2_3"}) == 1

    def test_defensive_validation_raises_planner_validation_error(self) -> None:
        planner = WeeklySchedulePlanner()
        sf = _make_shortfall()

        # 1. Invalid mode
        with pytest.raises(PlannerValidationError) as exc_mode:
            planner.plan([], shortfall=sf, request=PlannerRequest(week_start=WEEK_START_STR, mode="turbo"))
        assert len(exc_mode.value.violations) >= 1

        # 2. Negative K
        with pytest.raises(PlannerValidationError) as exc_k:
            planner.plan([], shortfall=sf, request=PlannerRequest(week_start=WEEK_START_STR, max_events_k=-1))
        assert len(exc_k.value.violations) >= 1

        # 3. Two overlapping C_user events
        c_overlap = [
            _make_scored_candidate("u1", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0)),
            _make_scored_candidate("u2", start_datetime=_slot_iso(0, 9, 30), end_datetime=_slot_iso(0, 11, 30)),
        ]
        with pytest.raises(PlannerValidationError) as exc_ov:
            planner.plan(
                c_overlap,
                shortfall=sf,
                request=PlannerRequest(week_start=WEEK_START_STR, confirmed_event_ids=["u1", "u2"]),
            )
        assert len(exc_ov.value.violations) >= 1

        # 4. C_user overlapping C_mand
        c_mand_ov = [
            _make_scored_candidate("u1", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0)),
            _make_scored_candidate("m1", start_datetime=_slot_iso(0, 10, 0), end_datetime=_slot_iso(0, 11, 0), parent_group_id="P", rubric_item_id="6.4", is_mandatory=True),
        ]
        with pytest.raises(PlannerValidationError) as exc_mov:
            planner.plan(
                c_mand_ov,
                shortfall=sf,
                request=PlannerRequest(week_start=WEEK_START_STR, confirmed_event_ids=["u1"]),
            )
        assert len(exc_mov.value.violations) >= 1

        # 5. |C_user| > K
        c_two = [
            _make_scored_candidate("u1", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0)),
            _make_scored_candidate("u2", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0)),
        ]
        with pytest.raises(PlannerValidationError) as exc_overk:
            planner.plan(
                c_two,
                shortfall=sf,
                request=PlannerRequest(week_start=WEEK_START_STR, max_events_k=1, confirmed_event_ids=["u1", "u2"]),
            )
        assert len(exc_overk.value.violations) >= 1

        # 6. sum(d_i for C_user) > B
        c_overb = [
            _make_scored_candidate("u1", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0), fee_vnd=30000),
            _make_scored_candidate("u2", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0), fee_vnd=30000),
        ]
        with pytest.raises(PlannerValidationError) as exc_overb:
            planner.plan(
                c_overb,
                shortfall=sf,
                request=PlannerRequest(week_start=WEEK_START_STR, max_events_k=4, max_budget_vnd=50000, confirmed_event_ids=["u1", "u2"]),
            )
        assert len(exc_overb.value.violations) >= 1

        # 7. Two C_user events belonging to an exclusive_with pair (5.1 & 5.2)
        c_excl = [
            _make_scored_candidate("u51", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 11, 0), parent_group_id="C5", rubric_item_id="5.1"),
            _make_scored_candidate("u52", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0), parent_group_id="C5", rubric_item_id="5.2"),
        ]
        with pytest.raises(PlannerValidationError) as exc_excl:
            planner.plan(
                c_excl,
                shortfall=sf,
                request=PlannerRequest(week_start=WEEK_START_STR, confirmed_event_ids=["u51", "u52"]),
            )
        assert len(exc_excl.value.violations) >= 1


# ===========================================================================
# T7: 2-Strategy Greedy Fallback, Adversarial Max-Gain, Stress Test & CP-SAT
# ===========================================================================


def _build_stress_200_candidates() -> List[ScoredCandidate]:
    groups = [("C1", "1.9"), ("C2", "2.1"), ("C3", "3.5"), ("C4", "4.3"), ("C5", "5.7")]
    slot_hours = [(8, 0, 10, 0), (14, 0, 16, 0), (18, 30, 20, 30)]
    cands: List[ScoredCandidate] = []
    for i in range(200):
        grp, ref = groups[i % len(groups)]
        is_flex = (i % 10 == 0)
        day = i % 7
        sh, sm, eh, em = slot_hours[(i // 7) % 3]
        cands.append(
            _make_scored_candidate(
                f"stress_{i:03d}",
                title=f"Stress Event {i}",
                start_datetime=None if is_flex else _slot_iso(day, sh, sm),
                end_datetime=None if is_flex else _slot_iso(day, eh, em),
                reg_end_datetime="2026-11-22T23:59:00+07:00",
                online_mode="online" if (is_flex or i % 3 == 0) else "offline",
                fee_vnd=(i % 5) * 10000,
                parent_group_id=grp,
                rubric_item_id=ref,
                expected_points=float(2 + (i % 7)),
                interest=round(0.25 + 0.70 * ((i * 17) % 100) / 100.0, 3),
                fit=round(0.30 + 0.65 * ((i * 31) % 100) / 100.0, 3),
                urgency=round(((i * 13) % 100) / 100.0, 3),
                estimated_travel_min=0 if (is_flex or i % 3 == 0) else 10 + (i % 4) * 10,
            )
        )
    return cands


class TestT7GreedyFallbackAndCPSAT:
    def test_greedy_strategy_b_max_gain_beats_strategy_a_ratio_in_partial_and_feasible(self) -> None:
        # Adversarial case on same session (Mon morning j=0):
        # ev_ratio_trap: 4.0 pts, super-cheap online 30m -> delta_g / cost = 4.0 / 0.13125 = 30.5 (Strategy A picks this!)
        # ev_big_gain  : 10.0 pts, heavy offline 240m + 45m travel -> delta_g / cost = 10.0 / 1.015 = 9.85 (Strategy B picks this!)
        cands = [
            _make_scored_candidate(
                "ev_ratio_trap",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 9, 30),
                online_mode="online",
                estimated_travel_min=0,
                expected_points=4.0,
                interest=0.95,
                fit=1.0,
            ),
            _make_scored_candidate(
                "ev_big_gain",
                start_datetime=_slot_iso(0, 8, 0),
                end_datetime=_slot_iso(0, 12, 0),
                online_mode="offline",
                estimated_travel_min=45,
                expected_points=10.0,
                interest=0.50,
                fit=0.10,
            ),
        ]
        planner = WeeklySchedulePlanner()

        # 1. partial_target (Target=15.0): Strategy A gets 4.0, Strategy B gets 10.0 -> Strategy B MUST win!
        res_partial = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=15.0,
                mode="fast",
                max_events_k=2,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res_partial.status == "partial_target"
        assert res_partial.solver_info["backend"] == "greedy_fallback"
        assert [e.event_id for e in res_partial.core_events] == ["ev_big_gain"]
        assert res_partial.metrics_core.total_points_gained == pytest.approx(10.0)
        assert res_partial.shortfall_points == pytest.approx(5.0)

        # 2. feasible via Strategy B (Target=10.0): Strategy A misses (4.0 < 10.0), Strategy B hits 10.0 -> optimal!
        res_feas = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                mode="fast",
                max_events_k=2,
                max_optional_k=0,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res_feas.status == "optimal"
        assert res_feas.is_target_feasible is True
        assert [e.event_id for e in res_feas.core_events] == ["ev_big_gain"]

    def test_greedy_200_candidate_stress_test_under_1s(self) -> None:
        cands = _build_stress_200_candidates()
        shortfall = _make_shortfall({"C1": 15.0, "C2": 10.0, "C3": 10.0, "C4": 10.0, "C5": 0.0})
        planner = WeeklySchedulePlanner()

        t0 = time.perf_counter()
        res = planner.plan(
            cands,
            shortfall=shortfall,
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=18.0,
                mode="balanced",
                max_events_k=4,
                max_optional_k=2,
                max_budget_vnd=60000,
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )
        elapsed = time.perf_counter() - t0

        assert elapsed < 1.0, f"Greedy 200-candidate stress test took {elapsed:.3f}s (>= 1.0s)"
        assert res.solver_info["backend"] == "greedy_fallback"
        assert res.solver_info["candidate_count"] == 200
        assert res.status in ("optimal", "partial_target")
        _assert_plan_invariants(
            res,
            max_events_k=4,
            max_optional_k=2,
            max_budget_vnd=60000,
            shortfall=shortfall,
        )

    @pytest.mark.skipif(not HAS_ORTOOLS, reason="ortools is not installed in this environment")
    def test_cpsat_beats_or_equals_greedy_and_handles_200_candidates_under_1s(self) -> None:
        # Knapsack-style instance where CP-SAT finds global optimum >= Greedy (Step 1/3) & <= cost (Step 2)
        cands = _build_stress_200_candidates()
        shortfall = _make_shortfall({"C1": 15.0, "C2": 10.0, "C3": 10.0, "C4": 10.0, "C5": 0.0})
        req = PlannerRequest(
            week_start=WEEK_START_STR,
            weekly_target=18.0,
            mode="balanced",
            max_events_k=4,
            max_optional_k=2,
            max_budget_vnd=60000,
            reference_now=REF_NOW_STR,
        )
        planner = WeeklySchedulePlanner()
        res_greedy = planner.plan(cands, shortfall=shortfall, request=req, overrides={"prefer_cpsat": False})

        t0 = time.perf_counter()
        res_cpsat = planner.plan(cands, shortfall=shortfall, request=req, overrides={"prefer_cpsat": True})
        elapsed = time.perf_counter() - t0

        assert elapsed < 1.0, f"CP-SAT 200-candidate stress test took {elapsed:.3f}s (>= 1.0s)"
        assert res_cpsat.solver_info["backend"] == "cp_sat"
        assert res_cpsat.max_achievable_points >= res_greedy.max_achievable_points - 1e-4
        if res_cpsat.is_target_feasible and res_greedy.is_target_feasible:
            cpsat_cost = sum(e.mode_cost for e in res_cpsat.core_events)
            greedy_cost = sum(e.mode_cost for e in res_greedy.core_events)
            assert cpsat_cost <= greedy_cost + 1e-3
        _assert_plan_invariants(
            res_cpsat,
            max_events_k=4,
            max_optional_k=2,
            max_budget_vnd=60000,
            shortfall=shortfall,
        )

    @pytest.mark.skipif(not HAS_ORTOOLS, reason="ortools is not installed in this environment")
    def test_cpsat_exact_optimality_on_tricky_knapsack_pair(self) -> None:
        # Budget B = 40_000, K = 2, Target = 10.0:
        # e1: 6 pts, 30k (highest ratio 6/cost)
        # e2: 5 pts, 20k
        # e3: 5 pts, 20k
        # Optimal feasible 10-pt pair is {e2, e3} (40k, 10 pts), while greedy picking e1 gets stuck at 6 pts!
        cands = [
            _make_scored_candidate("e1", start_datetime=_slot_iso(0, 9, 0), end_datetime=_slot_iso(0, 9, 30), online_mode="online", fee_vnd=30000, expected_points=6.0, interest=0.95, fit=0.95),
            _make_scored_candidate("e2", start_datetime=_slot_iso(1, 9, 0), end_datetime=_slot_iso(1, 11, 0), online_mode="offline", fee_vnd=20000, expected_points=5.0, interest=0.70, fit=0.70),
            _make_scored_candidate("e3", start_datetime=_slot_iso(2, 9, 0), end_datetime=_slot_iso(2, 11, 0), online_mode="offline", fee_vnd=20000, expected_points=5.0, interest=0.70, fit=0.70),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                mode="fast",
                max_events_k=2,
                max_optional_k=0,
                max_budget_vnd=40000,
            ),
            overrides={"prefer_cpsat": True},
        )
        assert res.solver_info["backend"] == "cp_sat"
        assert res.status == "optimal"
        assert {e.event_id for e in res.core_events} == {"e2", "e3"}
        assert res.metrics_core.total_points_gained == pytest.approx(10.0)
        assert res.metrics_core.total_fee_vnd == 40000


# ===========================================================================
# T8: API E2E (Temp SQLite DB + HTTP + Real drl_database.db) & D-P7P-14/16
# ===========================================================================


@pytest.fixture()
def planner_handler_env(tmp_path: Path):
    db_path = tmp_path / "planner_e2e_drl.db"
    pool = _seed_temp_drl_db(db_path)
    embedder = _DeterministicStubEmbedder()
    sample_embs = np.asarray([c.event_vec for c in pool if c.event_vec is not None], dtype=np.float32)
    profile_store = RecProfileStore(tmp_path / "planner_e2e_profiles.db")
    service = PrototypeService.from_recommendation_components(
        embedder=embedder,
        rec_candidates=pool,
        sample_embeddings=sample_embs,
        profile_store=profile_store,
        db_path=db_path,
    )
    handler_cls = make_handler(service)
    return handler_cls, service, profile_store, db_path


class TestT8EndToEndApiAndRealDb:
    def test_bootstrap_exposes_planner_defaults_and_modes(self, planner_handler_env) -> None:
        handler_cls, _service, _store, _db_path = planner_handler_env
        status, data = _dispatch_http(handler_cls, "GET", "/api/recommendation/bootstrap")
        assert status == 200
        assert "planner_defaults" in data
        assert "planner_modes" in data
        assert data["planner_modes"] == ["fast", "interest", "balanced"]
        pd = data["planner_defaults"]
        assert pd["default_mode"] == "balanced"
        assert pd["default_max_events_k"] == 4
        assert pd["default_k_opt"] == 2
        assert pd["optional_hurdle_theta"] == pytest.approx(0.60)
        assert pd["offline_buffer_min"] == 30
        assert pd["online_buffer_min"] == 0
        assert pd["interested_cost_multiplier"] == pytest.approx(0.55)
        assert pd["interested_optional_bonus"] == pytest.approx(0.25)

        # Also verify PlannerConfig.from_config parses configs/recommendation_config.yaml cleanly
        from src.recommendation.config import load_recommendation_config

        cfg_obj = PlannerConfig.from_config(load_recommendation_config())
        assert cfg_obj.default_mode == "balanced"
        assert cfg_obj.default_max_events_k == 4
        assert cfg_obj.default_k_opt == 2
        assert cfg_obj.cost_epsilon == pytest.approx(0.05)
        assert cfg_obj.optional_hurdle_theta == pytest.approx(0.60)
        assert cfg_obj.scale_points == 100
        assert cfg_obj.scale_objective == 10000

    def test_http_plan_e2e_rec_profile_store_budget_separation_and_no_mmr_p8(
        self, planner_handler_env
    ) -> None:
        handler_cls, _service, store, _db_path = planner_handler_env

        # Case 1 (D-P7P-14): profile.max_budget_vnd = 50_000 drops db_106 (60k) in P5 F6,
        # while db_107 (35k) passes P5; planner.max_budget_vnd = 40_000 accommodates pinned db_102 (40k)
        # and prevents adding db_107 (35k -> 75k > 40k)!
        st, res = _dispatch_http(
            handler_cls,
            "POST",
            "/api/recommendation/plan",
            {
                "user_id": "sv_plan_01",
                "weight_preset": "balanced",
                "interest_chips": ["ai_tech", "volunteering"],
                "reference_now": REF_NOW_STR,
                "max_budget_vnd": 50000,  # P5 single-event filter
                "current_by_group": {"C1": 15.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 15.0,
                    "mode": "balanced",
                    "max_events_k": 4,
                    "max_optional_k": 2,
                    "max_budget_vnd": 40000,  # Planner weekly total cap B
                },
            },
        )
        assert st == 200
        assert "pipeline_summary" in res
        assert "planner_result" in res
        assert "dropped_events" in res

        # D-P7P-16: NO MMR or P8 Explain keys in v1.0 Planner response
        for forbidden in ("mmr_selection", "explanation", "why_not_summary", "selected_events"):
            assert forbidden not in res

        # RecProfileStore was hydrated & persisted for sv_plan_01; record behavior and verify
        # subsequent /plan preserves learned weights without resetting them!
        loaded = store.load_state("sv_plan_01")
        assert loaded is not None
        assert loaded[0].profile.user_id == "sv_plan_01"
        st_b, _ = _dispatch_http(
            handler_cls,
            "POST",
            "/api/recommendation/behavior",
            {
                "user_id": "sv_plan_01",
                "event_id": "db_105",
                "action": "dismiss",
                "dismiss_reason": "too_far",
            },
        )
        assert st_b == 200
        w_fit_after_behavior = store.load_state("sv_plan_01")[0].profile.weights.w3_fit

        # Verify P5 dropped db_106 (60k > profile 50k) and db_104 (done -> F1)
        dropped_map = {d["event_id"]: {r["code"] for r in d["reasons"]} for d in res["dropped_events"]}
        assert "over_budget" in dropped_map.get("db_106", set())
        assert "already_participated" in dropped_map.get("db_104", set())
        assert "db_107" not in dropped_map  # 35k <= profile 50k -> passed P5!

        pr = res["planner_result"]
        all_selected = {e["event_id"] for e in (*pr["core_events"], *pr["optional_events"])}
        assert "db_102" in all_selected  # registered (40k)
        assert "db_103" in all_selected  # in_progress (0k)
        assert "db_107" not in all_selected  # 40k + 35k = 75k > planner B=40k!
        assert pr["metrics_total"]["total_fee_vnd"] <= 40000

        # Case 2 (D-P7P-14 reverse + RecProfileStore reuse without re-sending onboarding fields):
        # profile.max_budget_vnd = 100_000 lets db_106 (60k) PASS P5,
        # while planner.max_budget_vnd = 50_000 still blocks db_106 inside Planner!
        st2, res2 = _dispatch_http(
            handler_cls,
            "POST",
            "/api/recommendation/plan",
            {
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "max_budget_vnd": 100000,  # P5 allows 60k event!
                "current_by_group": {"C1": 15.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 15.0,
                    "mode": "balanced",
                    "max_events_k": 4,
                    "max_optional_k": 2,
                    "max_budget_vnd": 50000,  # Planner weekly budget still blocks 40k+60k
                },
            },
        )
        assert st2 == 200
        # Learned weights from RecProfileStore were preserved (not reset)
        assert store.load_state("sv_plan_01")[0].profile.weights.w3_fit == pytest.approx(
            w_fit_after_behavior, abs=1e-6
        )
        dropped_ids_2 = {d["event_id"] for d in res2["dropped_events"]}
        assert "db_106" not in dropped_ids_2  # Passed P5!
        pr2 = res2["planner_result"]
        all_selected_2 = {e["event_id"] for e in (*pr2["core_events"], *pr2["optional_events"])}
        assert "db_106" not in all_selected_2  # Blocked by Planner B=50k!
        assert pr2["metrics_total"]["total_fee_vnd"] <= 50000

    def test_http_plan_returns_400_with_violations_on_validation_error(
        self, planner_handler_env
    ) -> None:
        handler_cls, _service, _store, _db_path = planner_handler_env

        # 1. Invalid mode
        st1, body1 = _dispatch_http(
            handler_cls,
            "POST",
            "/api/recommendation/plan",
            {
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "planner": {"week_start": WEEK_START_STR, "mode": "invalid_mode"},
            },
        )
        assert st1 == 400
        assert "error" in body1
        assert isinstance(body1.get("violations"), list) and len(body1["violations"]) >= 1

        # 2. Overlapping registered events in event_subscription (sv_conflict_01 has db_102 & db_109 on Tue afternoon)
        st2, body2 = _dispatch_http(
            handler_cls,
            "POST",
            "/api/recommendation/plan",
            {
                "user_id": "sv_conflict_01",
                "reference_now": REF_NOW_STR,
                "planner": {"week_start": WEEK_START_STR, "mode": "balanced", "max_events_k": 4},
            },
        )
        assert st2 == 400
        assert "error" in body2
        assert isinstance(body2.get("violations"), list) and len(body2["violations"]) >= 1

    @pytest.mark.skipif(
        not (REAL_DB_PATH.is_file() and REAL_CLS_PATH.is_file()),
        reason="Real drl_database.db or classification_events.json not present",
    )
    def test_real_drl_database_weeks_2026_11_16_and_2026_11_23_readonly(self) -> None:
        """Read-only E2E sanity test on real drl_database.db peak weeks (never writes to DB)."""
        cls_records = json.loads(REAL_CLS_PATH.read_text(encoding="utf-8"))
        cls_by_eid: Dict[int, Dict[str, Any]] = {}
        for rec in cls_records:
            eid = rec.get("event_id")
            if eid is not None and isinstance(rec.get("classification"), dict):
                cls_by_eid[int(eid)] = dict(rec["classification"])

        embedder = _DeterministicStubEmbedder()
        pool = load_recommendation_candidate_pool_from_db(
            db_path=REAL_DB_PATH,
            embedder=embedder,
            classification_by_event_id=cls_by_eid,
            exclude_cancelled=True,
            reuse_existing_embeddings=False,
        )
        assert len(pool) > 0
        sample_embs = np.asarray([c.event_vec for c in pool if c.event_vec is not None], dtype=np.float32)

        # Week 1: 2026-11-16 (has db_20, db_21 online_flexible, db_23, db_26, db_114 online_fixed)
        res_w1 = run_weekly_planner(
            {
                "user_id": "readonly_test_user_w1",
                "persona_id": "balanced_cs1",
                "reference_now": "2026-11-16T08:00:00+07:00",
                "schedule_preset": "light_schedule",
                "max_budget_vnd": 50000,
                "max_travel_min": 60,
                "planner": {
                    "week_start": "2026-11-16",
                    "weekly_target": 12.0,
                    "mode": "balanced",
                    "max_events_k": 4,
                    "max_optional_k": 2,
                    "max_budget_vnd": 50000,
                },
            },
            candidates=pool,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=REAL_DB_PATH,
        )
        assert res_w1["pipeline_summary"]["in_week_candidates"] >= 3
        pr1 = res_w1["planner_result"]
        assert pr1["status"] in ("optimal", "partial_target")
        assert pr1["week_start"].startswith("2026-11-16")
        assert pr1["week_end"].startswith("2026-11-23")
        all_w1 = {e["event_id"]: e for e in (*pr1["core_events"], *pr1["optional_events"])}
        assert isinstance(pr1["personal_events"], list)
        # If db_21 (5-day online photo contest) is selected, it MUST be in flexible_events, NOT timed_plan_events
        if "db_21" in all_w1:
            assert all_w1["db_21"]["display_track"] == "online_flexible"
            assert any(f["event_id"] == "db_21" for f in pr1["flexible_events"])
            assert not any(t["event_id"] == "db_21" for t in pr1["timed_plan_events"])
        # If db_114 (Thu 20:00 online fixed minigame) is selected, it MUST sit in timed_plan_events
        if "db_114" in all_w1:
            assert all_w1["db_114"]["display_track"] == "fixed_schedule"
            assert any(t["event_id"] == "db_114" for t in pr1["timed_plan_events"])

        # Week 2: 2026-11-23 (has db_21, db_68 2N1D, db_97, db_99, db_100)
        res_w2 = run_weekly_planner(
            {
                "user_id": "readonly_test_user_w2",
                "persona_id": "balanced_cs1",
                "reference_now": "2026-11-23T08:00:00+07:00",
                "schedule_preset": "light_schedule",
                "max_budget_vnd": 500000,  # Allow db_68 (450k) into P5
                "max_travel_min": 60,
                "planner": {
                    "week_start": "2026-11-23",
                    "weekly_target": 10.0,
                    "mode": "balanced",
                    "max_events_k": 4,
                    "max_optional_k": 2,
                    "max_budget_vnd": 500000,
                },
            },
            candidates=pool,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=REAL_DB_PATH,
        )
        assert res_w2["pipeline_summary"]["in_week_candidates"] >= 3
        pr2 = res_w2["planner_result"]
        assert pr2["status"] in ("optimal", "partial_target")
        assert pr2["week_start"].startswith("2026-11-23")
        all_w2_items = [*pr2["core_events"], *pr2["optional_events"]]
        all_w2_ids = {e["event_id"] for e in all_w2_items}
        # Zero interval overlap across timed_plan_events
        timed_w2 = pr2["timed_plan_events"]
        for i in range(len(timed_w2)):
            sa = datetime.fromisoformat(timed_w2[i]["start_datetime"])
            ea = (
                datetime.fromisoformat(timed_w2[i]["end_datetime"])
                if timed_w2[i]["end_datetime"] is not None
                else sa + timedelta(minutes=int(timed_w2[i]["duration_min"] or 120))
            )
            for j in range(i + 1, len(timed_w2)):
                sb = datetime.fromisoformat(timed_w2[j]["start_datetime"])
                eb = (
                    datetime.fromisoformat(timed_w2[j]["end_datetime"])
                    if timed_w2[j]["end_datetime"] is not None
                    else sb + timedelta(minutes=int(timed_w2[j]["duration_min"] or 120))
                )
                assert not (sa < eb and sb < ea)
        # Specifically: 2N1D camp db_68 (Sat-Sun) can NEVER coexist with db_100 (Sat afternoon) or db_99 (Sun morning)
        if "db_68" in all_w2_ids:
            assert "db_100" not in all_w2_ids
            assert "db_99" not in all_w2_ids


# ===========================================================================
# T9: Google Calendar Personal Layer (2A & 3A)
# ===========================================================================


class TestT9GoogleCalendarPersonalLayer:
    def test_self_overlapping_personal_events_solve_optimal_and_emit_all(self) -> None:
        # 2A: Multiple self-overlapping personal events in ScheduleContext MUST NOT cause
        # CP-SAT or Greedy infeasibility, and all of them must be emitted into personal_events.
        ctx = ScheduleContext(
            busy_intervals=[
                BusyInterval(
                    start_datetime="2026-11-16T14:00:00+07:00",
                    end_datetime="2026-11-16T16:00:00+07:00",
                    label="Meeting A",
                ),
                BusyInterval(
                    start_datetime="2026-11-16T15:00:00+07:00",
                    end_datetime="2026-11-16T17:00:00+07:00",
                    label="Meeting B",
                ),
            ],
            weekly_slots=[
                WeeklyBusySlot(
                    day_of_week=0,  # Monday
                    start_hour=14.5,
                    end_hour=16.5,
                    label="Class C",
                )
            ],
        )
        ev_tue = _make_scored_candidate(
            "ev_tue_free",
            start_datetime=_slot_iso(1, 9, 0),
            end_datetime=_slot_iso(1, 11, 0),
            expected_points=5.0,
        )
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            [ev_tue],
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                reference_now=REF_NOW_STR,
            ),
            schedule_context=ctx,
            overrides={"prefer_cpsat": HAS_ORTOOLS},
        )
        assert res.status == "optimal"
        assert [e.event_id for e in res.core_events] == ["ev_tue_free"]
        assert len(res.personal_events) == 3
        assert {p.title for p in res.personal_events} == {"Meeting A", "Meeting B", "Class C"}
        for p in res.personal_events:
            assert p.blocks_schedule is True
            assert p.busy_status == "busy"
            assert p.is_all_day is False

    def test_free_transparent_and_all_day_events_do_not_block_drl(self) -> None:
        # 2A: All-day ("2026-11-18") and Free (flexible_intervals / transparent) have
        # blocks_schedule=False and MUST NOT block DRL events on the same day/time.
        ctx = ScheduleContext(
            busy_intervals=[
                BusyInterval(
                    start_datetime="2026-11-18",
                    end_datetime="2026-11-19",
                    label="All-day Holiday",
                )
            ],
            flexible_intervals=[
                BusyInterval(
                    start_datetime="2026-11-19T09:00:00+07:00",
                    end_datetime="2026-11-19T11:00:00+07:00",
                    label="Free Reminder",
                )
            ],
        )
        cands = [
            _make_scored_candidate(
                "ev_wed_allday_ok",
                start_datetime="2026-11-18T09:00:00+07:00",
                end_datetime="2026-11-18T11:00:00+07:00",
                expected_points=5.0,
            ),
            _make_scored_candidate(
                "ev_thu_free_ok",
                start_datetime="2026-11-19T09:00:00+07:00",
                end_datetime="2026-11-19T11:00:00+07:00",
                expected_points=5.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=10.0,
                max_events_k=4,
                reference_now=REF_NOW_STR,
            ),
            schedule_context=ctx,
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        assert {e.event_id for e in res.core_events} == {"ev_wed_allday_ok", "ev_thu_free_ok"}
        for item in res.core_events:
            assert item.conflicts_with_personal_calendar is False

        pers_by_title = {p.title: p for p in res.personal_events}
        assert pers_by_title["All-day Holiday"].is_all_day is True
        assert pers_by_title["All-day Holiday"].blocks_schedule is False
        assert pers_by_title["Free Reminder"].busy_status == "free"
        assert pers_by_title["Free Reminder"].blocks_schedule is False

    def test_confirmed_and_mandatory_overlapping_personal_calendar_kept_with_warning(self) -> None:
        # 3A: C_user and mandatory 6.4 overlapping personal busy_intervals are KEPT with
        # conflicts_with_personal_calendar=True, while unconfirmed overlapping events are excluded.
        ctx = ScheduleContext(
            busy_intervals=[
                BusyInterval(
                    start_datetime="2026-11-17T14:00:00+07:00",
                    end_datetime="2026-11-17T16:00:00+07:00",
                    label="Lịch học cố định",
                ),
                BusyInterval(
                    start_datetime="2026-11-18T14:00:00+07:00",
                    end_datetime="2026-11-18T16:00:00+07:00",
                    label="Lịch thi giữa kỳ",
                    is_exam=True,
                ),
            ]
        )
        cands = [
            _make_scored_candidate(
                "ev_c_user_overlap",
                start_datetime="2026-11-17T14:30:00+07:00",
                end_datetime="2026-11-17T16:30:00+07:00",
                expected_points=5.0,
            ),
            _make_scored_candidate(
                "ev_mand_64_overlap",
                title="Tuần SHCD 6.4",
                start_datetime="2026-11-18T14:00:00+07:00",
                end_datetime="2026-11-18T16:00:00+07:00",
                parent_group_id="P",
                rubric_item_id="6.4",
                is_mandatory=True,
            ),
            _make_scored_candidate(
                "ev_unconf_clash",
                start_datetime="2026-11-17T14:00:00+07:00",
                end_datetime="2026-11-17T15:30:00+07:00",
                expected_points=8.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                max_events_k=4,
                confirmed_event_ids=["ev_c_user_overlap"],
                reference_now=REF_NOW_STR,
            ),
            schedule_context=ctx,
            overrides={"prefer_cpsat": False},
        )
        assert res.status == "optimal"
        core_by_id = {e.event_id: e for e in res.core_events}
        assert set(core_by_id.keys()) == {"ev_mand_64_overlap", "ev_c_user_overlap"}

        for eid in ("ev_mand_64_overlap", "ev_c_user_overlap"):
            item = core_by_id[eid]
            assert item.conflicts_with_personal_calendar is True
            assert item.personal_conflict_detail is not None and len(item.personal_conflict_detail) > 0
            assert "conflicts_with_personal_calendar" in item.warnings

        assert "conflicts_with_personal_calendar" in res.warnings
        excl = {row["event_id"]: row["reason_code"] for row in res.excluded_from_week}
        assert excl["ev_unconf_clash"] == "personal_schedule_conflict"


# ===========================================================================
# T10: Deadline Guard (5A) & interested Soft Priority (6A)
# ===========================================================================


class TestT10DeadlineGuardAndInterestedPriority:
    def test_use_db_user_omits_reference_now_uses_realtime_now_while_demo_preserves_2026_10_01(
        self, tmp_path: Path
    ) -> None:
        # 5A: When use_db_user=True and reference_now is omitted, pipeline_summary["reference_now"]
        # uses real-time now() (NOT "2026-10-01..."), while use_db_user=False preserves 2026-10-01.
        db_path = tmp_path / "t10_refnow.db"
        candidates = _seed_temp_drl_db(db_path)
        embedder = _DeterministicStubEmbedder()
        sample_embs = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in candidates])

        before_dt = datetime.now(TZ)
        out_db = run_weekly_planner(
            {
                "use_db_user": True,
                "user_id": "sv_plan_01",
                "planner": {"week_start": WEEK_START_STR},
            },
            candidates=candidates,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )
        after_dt = datetime.now(TZ)

        ref_db_str = out_db["pipeline_summary"]["reference_now"]
        assert not ref_db_str.startswith("2026-10-01")
        ref_db_dt = datetime.fromisoformat(ref_db_str)
        assert (before_dt - timedelta(seconds=5)) <= ref_db_dt <= (after_dt + timedelta(seconds=5))

        out_demo = run_weekly_planner(
            {
                "use_db_user": False,
                "user_id": "demo_t10",
                "persona_id": "balanced_cs1",
                "planner": {"week_start": WEEK_START_STR},
            },
            candidates=candidates,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )
        assert out_demo["pipeline_summary"]["reference_now"] == "2026-10-01T08:00:00+07:00"

    def test_registration_closed_excludes_expired_unconfirmed_and_interested(self) -> None:
        # 5A + 6A: Non-C events (including interested) with reg_end_datetime < reference_now
        # are excluded into excluded_from_week with reason_code="registration_closed"
        # even when event start_datetime is inside the week.
        cands = [
            _make_scored_candidate(
                "ev_expired_plain",
                start_datetime="2026-11-18T14:00:00+07:00",
                end_datetime="2026-11-18T16:00:00+07:00",
                reg_end_datetime="2026-11-15T23:59:00+07:00",
                expected_points=5.0,
            ),
            _make_scored_candidate(
                "ev_expired_interested",
                start_datetime="2026-11-19T14:00:00+07:00",
                end_datetime="2026-11-19T16:00:00+07:00",
                reg_end_datetime="2026-11-15T23:59:00+07:00",
                expected_points=5.0,
            ),
            _make_scored_candidate(
                "ev_open",
                start_datetime="2026-11-20T14:00:00+07:00",
                end_datetime="2026-11-20T16:00:00+07:00",
                reg_end_datetime="2026-11-19T23:59:00+07:00",
                expected_points=5.0,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res = planner.plan(
            cands,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                interested_event_ids=["ev_expired_interested"],
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )
        excl = {row["event_id"]: row["reason_code"] for row in res.excluded_from_week}
        assert excl["ev_expired_plain"] == "registration_closed"
        assert excl["ev_expired_interested"] == "registration_closed"
        assert [e.event_id for e in res.core_events] == ["ev_open"]

    def test_interested_soft_priority_core_multiplier_and_optional_bonus(self) -> None:
        # 6A Part 1: Core Plan — interested_cost_multiplier=0.55 makes ev_interested win
        # over an otherwise identical candidate when K=1, with is_interested=True.
        cands_core = [
            _make_scored_candidate(
                "ev_plain",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                expected_points=5.0,
                interest=0.70,
                fit=0.80,
            ),
            _make_scored_candidate(
                "ev_interested",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                expected_points=5.0,
                interest=0.70,
                fit=0.80,
            ),
        ]
        planner = WeeklySchedulePlanner()
        res_core = planner.plan(
            cands_core,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                max_events_k=1,
                max_optional_k=0,
                interested_event_ids=["ev_interested"],
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res_core.status == "optimal"
        assert [e.event_id for e in res_core.core_events] == ["ev_interested"]
        assert res_core.core_events[0].is_interested is True

        # 6A Part 2: Optional Plan — interested_optional_bonus=0.25 lifts u_i=0.45 (< 0.60)
        # to u'_i=0.70 (>= 0.60), clearing the hurdle while identical plain candidate fails!
        cands_opt = [
            _make_scored_candidate(
                "ev_core_anchor",
                start_datetime=_slot_iso(0, 9, 0),
                end_datetime=_slot_iso(0, 11, 0),
                expected_points=5.0,
                interest=0.90,
                fit=0.90,
            ),
            _make_scored_candidate(
                "ev_opt_plain_below_hurdle",
                start_datetime=_slot_iso(1, 9, 0),
                end_datetime=_slot_iso(1, 11, 0),
                expected_points=0.0,
                is_credit_eligible=False,
                interest=0.45,
                fit=0.45,
            ),
            _make_scored_candidate(
                "ev_opt_int_clears_hurdle",
                start_datetime=_slot_iso(2, 9, 0),
                end_datetime=_slot_iso(2, 11, 0),
                expected_points=0.0,
                is_credit_eligible=False,
                interest=0.45,
                fit=0.45,
            ),
        ]
        res_opt = planner.plan(
            cands_opt,
            shortfall=_make_shortfall(),
            request=PlannerRequest(
                week_start=WEEK_START_STR,
                weekly_target=5.0,
                max_events_k=1,
                max_optional_k=2,
                interested_event_ids=["ev_opt_int_clears_hurdle"],
                reference_now=REF_NOW_STR,
            ),
            overrides={"prefer_cpsat": False},
        )
        assert res_opt.status == "optimal"
        assert [e.event_id for e in res_opt.optional_events] == ["ev_opt_int_clears_hurdle"]
        assert res_opt.optional_events[0].is_interested is True

    def test_interested_subscription_hydrated_end_to_end_via_run_weekly_planner(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "t10_e2e.db"
        candidates = _seed_temp_drl_db(db_path)
        embedder = _DeterministicStubEmbedder()
        sample_embs = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in candidates])

        out = run_weekly_planner(
            {
                "use_db_user": True,
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 15.0,
                    "max_events_k": 4,
                },
            },
            candidates=candidates,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )
        ps = out["pipeline_summary"]
        assert "db_105" in ps["interested_event_ids"]
        assert "db_105" not in ps["confirmed_event_ids"]

    def test_registered_event_in_participated_list_stays_pinned(self, tmp_path: Path) -> None:
        db_path = tmp_path / "t_reg_participated.db"
        candidates = _seed_temp_drl_db(db_path)
        embedder = _DeterministicStubEmbedder()
        sample_embs = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in candidates])

        out = run_weekly_planner(
            {
                "use_db_user": True,
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "participated_event_ids": ["db_102"],
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 5.0,
                    "max_events_k": 4,
                },
            },
            candidates=candidates,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )
        pr = out["planner_result"]
        core_by_id = {e["event_id"]: e for e in pr["core_events"]}
        dropped_by_id = {d["event_id"]: {r["code"] for r in d["reasons"]} for d in out["dropped_events"]}
        assert "already_participated" not in dropped_by_id.get("db_102", set())
        assert "db_102" in core_by_id and core_by_id["db_102"]["tier"] == "pinned"

    def test_registered_event_needs_review_not_excluded(self, tmp_path: Path) -> None:
        import dataclasses

        db_path = tmp_path / "t_reg_needs_review.db"
        candidates = _seed_temp_drl_db(db_path)
        candidates = [
            dataclasses.replace(
                c,
                classification={
                    "status": "NEEDS_REVIEW",
                    "predicted_group_id": None,
                    "predicted_criterion_ref": None,
                },
            )
            if c.event.event_id == "db_102"
            else c
            for c in candidates
        ]
        embedder = _DeterministicStubEmbedder()
        sample_embs = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in candidates])

        out = run_weekly_planner(
            {
                "use_db_user": True,
                "user_id": "sv_plan_01",
                "reference_now": REF_NOW_STR,
                "planner": {
                    "week_start": WEEK_START_STR,
                    "weekly_target": 5.0,
                    "max_events_k": 4,
                },
            },
            candidates=candidates,
            sample_embeddings=sample_embs,
            embedder=embedder,
            db_path=db_path,
        )
        pr = out["planner_result"]
        core_by_id = {e["event_id"]: e for e in pr["core_events"]}
        assert "db_102" in core_by_id and core_by_id["db_102"]["tier"] == "pinned"
