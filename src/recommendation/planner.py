"""P7 Weekly Schedule Planner (`src/recommendation/planner.py`).

Implements the locked P7 Weekly Planner v1.0 specification (`docs/p7_planner_design.md`,
decisions `D-P7P-1` .. `D-P7P-16`), running downstream of P5 Hard Filter + P6 Multi-Criteria
Scoring in parallel with P7 MMR List Selection (`selector.py`):

1. 7-day week window `[week_start, week_end)` in UTC+7 (`Asia/Ho_Chi_Minh`) and HCMUS
   21-session matrix `a_ij` (morning `[07:00, 11:30)`, afternoon `[13:30, 17:30)`,
   evening `[17:30, 24:00)`):
   - Online without fixed time (`start=None` with valid reg window, `00:00->None`, or
     multi-day / `> 6h`) -> kept in `E`, `a_ij = 0`, `display_track="online_flexible"`.
   - Online with fixed time (`<= 6h` same day) -> `display_track="fixed_schedule"`, `a_ij = 1`.
   - Offline/Hybrid: missing `start` excluded (`missing_start_datetime`); `>= 3` days ->
     `display_track="long_campaign"`, `a_ij = 0`; `00:00->None` -> morning fallback +
     `missing_exact_time`; otherwise strict overlap + early-morning / lunch-gap fallback.
2. Defensive pre-validation on fixed set `C = C_user ∪ C_mand` (session overlap,
   `exclusive_with` rubric conflicts, `|C_user \ C_mand| <= K`, `sum(fee for C_user \ C_mand) <= B`,
   with mandatory `6.4` SHCD exempt from `K` and `B`).
3. Target auto-clamping to remaining semester capacity `R_total = max(0, 100 - current_total)`.
4. 3-Stage Integerized OR-Tools CP-SAT Solver (`SCALE_PTS=100`, `SCALE_OBJ=10_000`,
   exact `AddMinEquality` group & total caps):
   - Step 1 (Feasibility): `max G -> G*`, `T_eff = min(Target, G*)`.
   - Step 2 (Core Plan): runs for BOTH `feasible` and `partial_target` (tie-break),
     minimizing strictly positive `cost_i^(mode)` (`fast` | `interest` | `balanced`).
   - Step 3 (Optional): runs when feasible, preserving `(C1)+(C1')` (`x_i=1` for `C ∪ Core`),
     allowing up to `K_opt` additions under hard weekly budget `B` and zero session overlap,
     with suitability hurdle `theta = 0.60`.
5. Deterministic 2-Strategy Greedy Fallback (Strategy A `Δg/cost` + Strategy B Max-Gain when
   Strategy A misses `Target`, plus Step 3 Optional with hurdle `theta`) when `ortools` is
   absent, `prefer_cpsat=False`, or CP-SAT times out.
6. Deterministic ordering (`D-P7P-15`), sequential `marginal_effective_points`, 7×3
   `session_grid` (`{"event_id", "tier"}`), `flexible_events`, and Module 6 post-verification.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.credit_calculation.credit_engine import POSITIVE_GROUPS, RubricCreditEngine
from src.credit_calculation.interface import LedgerEntry, UserLedger
from src.contract_validator import parse_iso_datetime
from src.recommendation.config import load_recommendation_config
from src.recommendation.filter import parse_reference_now
from src.recommendation.scoring import ScoredCandidate
from src.schemas import EventNormalized, GroupShortfall, ScoringWeights

try:
    from ortools.sat.python import cp_model as _cp_model  # type: ignore[import-not-found]

    HAS_ORTOOLS = True
except ImportError:  # pragma: no cover - verified on environments without ortools
    _cp_model = None
    HAS_ORTOOLS = False


DEFAULT_TZ = timezone(timedelta(hours=7))
VALID_PLANNER_MODES: Tuple[str, ...] = ("fast", "interest", "balanced")
VALID_SESSION_NAMES: Tuple[str, ...] = ("morning", "afternoon", "evening")

_DEFAULT_SESSION_BOUNDS: Dict[str, Tuple[float, float]] = {
    "morning": (7.0, 11.5),
    "afternoon": (13.5, 17.5),
    "evening": (17.5, 24.0),
}

_WEEKDAY_VI: Tuple[str, ...] = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")
_SLOT_VI: Dict[str, str] = {
    "morning": "Sáng",
    "afternoon": "Chiều",
    "evening": "Tối",
}
_TIER_SORT_RANK: Dict[str, int] = {
    "mandatory": 0,
    "pinned": 1,
    "core": 2,
    "optional": 3,
}
_SYNTHETIC_GROUP_REF: Dict[str, str] = {
    "C1": "1.1",
    "C2": "2.1",
    "C3": "3.7",
    "C4": "4.1",
    "C5": "5.7",
}
_MAX_SORT_DT = datetime(9999, 12, 31, 23, 59, 59, tzinfo=DEFAULT_TZ)
_EPS_TOL = 1e-9


class PlannerValidationError(ValueError):
    """Raised when pre-pinned set C or request parameters violate hard preconditions."""

    def __init__(
        self,
        message: str,
        violations: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        super().__init__(message)
        self.violations: List[Dict[str, Any]] = list(violations or [])


@dataclass(frozen=True)
class PlannerConfig:
    """Validated runtime configuration for P7 Weekly Schedule Planner."""

    enabled: bool = True
    default_mode: str = "balanced"
    default_max_events_k: int = 4
    default_k_opt: int = 2
    default_event_duration_min: int = 120
    max_duration_cap_min: int = 480
    effort_ref_min: float = 240.0
    cost_epsilon: float = 0.05
    auto_pin_mandatory: bool = True
    async_online_multiday_no_session_block: bool = True
    async_online_max_hours: float = 6.0
    online_flexible_effort_min: int = 60
    long_campaign_max_days: int = 3
    date_only_fallback_slot: str = "morning"
    lunch_gap_split_hour: float = 12.5
    session_bounds: Dict[str, Tuple[float, float]] = field(
        default_factory=lambda: dict(_DEFAULT_SESSION_BOUNDS)
    )
    fast_weights: Tuple[float, float] = (0.65, 0.35)
    interest_weights: Tuple[float, float] = (0.85, 0.15)
    balanced_weights: Tuple[float, float, float] = (0.45, 0.35, 0.20)
    use_profile_weights_in_balanced: bool = False
    optional_alpha_gain: float = 0.40
    optional_p_ref: float = 10.0
    optional_suitability_weights: Tuple[float, float] = (0.60, 0.40)
    optional_hurdle_theta: float = 0.60
    scale_points: int = 100
    scale_objective: int = 10_000
    max_time_seconds: float = 1.0
    prefer_cpsat: bool = True

    @classmethod
    def from_config(
        cls,
        config: Optional[Dict[str, Any]] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> "PlannerConfig":
        """Load `PlannerConfig` from `selection.planner` in YAML, applying optional overrides."""
        cfg = config if config is not None else load_recommendation_config()
        sched_cfg = dict(cfg.get("schedule") or {})
        gain_cfg = dict((cfg.get("scoring") or {}).get("gain") or {})
        base = dict((cfg.get("selection") or {}).get("planner") or {})

        merged: Dict[str, Any] = {**base}
        nested_overrides: Dict[str, Dict[str, Any]] = {}
        flat_overrides: Dict[str, Any] = {}
        if overrides:
            for k, v in overrides.items():
                if v is None or v == "":
                    continue
                if isinstance(v, dict) and k in ("session_bounds", "mode_weights", "optional", "solver"):
                    nested_overrides[k] = dict(v)
                else:
                    flat_overrides[k] = v
                    merged[k] = v

        def _bool(val: Any, default: bool) -> bool:
            if val is None:
                return default
            if isinstance(val, str):
                return val.strip().lower() in ("1", "true", "yes", "on")
            return bool(val)

        def _finite_float(val: Any, default: float, lo: Optional[float] = None, hi: Optional[float] = None) -> float:
            try:
                f = float(val) if val is not None else default
            except (TypeError, ValueError):
                f = default
            if not math.isfinite(f):
                f = default
            if lo is not None:
                f = max(lo, f)
            if hi is not None:
                f = min(hi, f)
            return f

        def _int_min(val: Any, default: int, lo: int = 0) -> int:
            try:
                iv = int(val) if val is not None else default
            except (TypeError, ValueError):
                iv = default
            return max(lo, iv)

        def _norm_pair(a: float, b: float, default: Tuple[float, float]) -> Tuple[float, float]:
            a_c, b_c = max(0.0, a), max(0.0, b)
            s = a_c + b_c
            if s <= _EPS_TOL:
                return default
            return (round(a_c / s, 6), round(b_c / s, 6))

        def _norm_triple(
            a: float,
            b: float,
            c: float,
            default: Tuple[float, float, float],
        ) -> Tuple[float, float, float]:
            a_c, b_c, c_c = max(0.0, a), max(0.0, b), max(0.0, c)
            s = a_c + b_c + c_c
            if s <= _EPS_TOL:
                return default
            return (round(a_c / s, 6), round(b_c / s, 6), round(c_c / s, 6))

        # Session bounds
        raw_bounds: Dict[str, Any] = dict(base.get("session_bounds") or {})
        if "session_bounds" in nested_overrides:
            raw_bounds.update(nested_overrides["session_bounds"])
        session_bounds: Dict[str, Tuple[float, float]] = {}
        for slot in VALID_SESSION_NAMES:
            d_lo, d_hi = _DEFAULT_SESSION_BOUNDS[slot]
            cand = raw_bounds.get(slot)
            if isinstance(cand, (list, tuple)) and len(cand) == 2:
                lo_v = _finite_float(cand[0], d_lo, 0.0, 24.0)
                hi_v = _finite_float(cand[1], d_hi, 0.0, 24.0)
                session_bounds[slot] = (lo_v, hi_v) if hi_v > lo_v else (d_lo, d_hi)
            else:
                session_bounds[slot] = (d_lo, d_hi)

        # Nested YAML blocks merged with nested overrides
        mw_base = dict(base.get("mode_weights") or {})
        if "mode_weights" in nested_overrides:
            for mk, mv in nested_overrides["mode_weights"].items():
                if isinstance(mv, dict):
                    mw_base[mk] = {**(mw_base.get(mk) or {}), **mv}
                else:
                    mw_base[mk] = mv

        fast_cfg = dict(mw_base.get("fast") or {})
        int_cfg = dict(mw_base.get("interest") or {})
        bal_cfg = dict(mw_base.get("balanced") or {})

        opt_cfg = {**dict(base.get("optional") or {}), **nested_overrides.get("optional", {})}
        sol_cfg = {**dict(base.get("solver") or {}), **nested_overrides.get("solver", {})}

        # Mode weights (flat overrides win over nested YAML)
        if "fast_weights" in flat_overrides and isinstance(flat_overrides["fast_weights"], (list, tuple)) and len(flat_overrides["fast_weights"]) == 2:
            fw_raw = flat_overrides["fast_weights"]
            fast_weights = _norm_pair(_finite_float(fw_raw[0], 0.65), _finite_float(fw_raw[1], 0.35), (0.65, 0.35))
        else:
            fast_weights = _norm_pair(
                _finite_float(fast_cfg.get("effort"), 0.65),
                _finite_float(fast_cfg.get("disfit"), 0.35),
                (0.65, 0.35),
            )

        if "interest_weights" in flat_overrides and isinstance(flat_overrides["interest_weights"], (list, tuple)) and len(flat_overrides["interest_weights"]) == 2:
            iw_raw = flat_overrides["interest_weights"]
            interest_weights = _norm_pair(_finite_float(iw_raw[0], 0.85), _finite_float(iw_raw[1], 0.15), (0.85, 0.15))
        else:
            interest_weights = _norm_pair(
                _finite_float(int_cfg.get("disinterest"), 0.85),
                _finite_float(int_cfg.get("disfit"), 0.15),
                (0.85, 0.15),
            )

        if "balanced_weights" in flat_overrides and isinstance(flat_overrides["balanced_weights"], (list, tuple)) and len(flat_overrides["balanced_weights"]) == 3:
            bw_raw = flat_overrides["balanced_weights"]
            balanced_weights = _norm_triple(
                _finite_float(bw_raw[0], 0.45),
                _finite_float(bw_raw[1], 0.35),
                _finite_float(bw_raw[2], 0.20),
                (0.45, 0.35, 0.20),
            )
        else:
            balanced_weights = _norm_triple(
                _finite_float(bal_cfg.get("disinterest"), 0.45),
                _finite_float(bal_cfg.get("disfit"), 0.35),
                _finite_float(bal_cfg.get("effort"), 0.20),
                (0.45, 0.35, 0.20),
            )

        use_prof_bal = _bool(
            flat_overrides.get(
                "use_profile_weights_in_balanced",
                bal_cfg.get("use_profile_weights", base.get("use_profile_weights_in_balanced", False)),
            ),
            False,
        )

        # Optional parameters
        if (
            "optional_suitability_weights" in flat_overrides
            and isinstance(flat_overrides["optional_suitability_weights"], (list, tuple))
            and len(flat_overrides["optional_suitability_weights"]) == 2
        ):
            sw_raw = flat_overrides["optional_suitability_weights"]
            opt_suit_weights = _norm_pair(_finite_float(sw_raw[0], 0.60), _finite_float(sw_raw[1], 0.40), (0.60, 0.40))
        else:
            opt_suit_weights = _norm_pair(
                _finite_float(opt_cfg.get("suitability_interest_weight"), 0.60),
                _finite_float(opt_cfg.get("suitability_fit_weight"), 0.40),
                (0.60, 0.40),
            )

        opt_alpha = _finite_float(
            flat_overrides.get("optional_alpha_gain", opt_cfg.get("alpha_gain", base.get("optional_alpha_gain"))),
            0.40,
            lo=0.0,
        )
        opt_p_ref = _finite_float(
            flat_overrides.get(
                "optional_p_ref",
                opt_cfg.get("p_ref", base.get("optional_p_ref", gain_cfg.get("p_ref", 10.0))),
            ),
            10.0,
            lo=1e-6,
        )
        opt_theta = _finite_float(
            flat_overrides.get("optional_hurdle_theta", opt_cfg.get("hurdle_theta", base.get("optional_hurdle_theta"))),
            0.60,
            lo=0.0,
        )

        # Solver parameters
        scale_points = _int_min(
            flat_overrides.get("scale_points", sol_cfg.get("scale_points", base.get("scale_points"))),
            100,
            lo=1,
        )
        scale_objective = _int_min(
            flat_overrides.get("scale_objective", sol_cfg.get("scale_objective", base.get("scale_objective"))),
            10_000,
            lo=100,
        )
        max_time_seconds = _finite_float(
            flat_overrides.get("max_time_seconds", sol_cfg.get("max_time_seconds", base.get("max_time_seconds"))),
            1.0,
            lo=0.01,
        )
        prefer_cpsat = _bool(
            flat_overrides.get("prefer_cpsat", sol_cfg.get("prefer_cpsat", base.get("prefer_cpsat", True))),
            True,
        )

        default_mode = str(merged.get("default_mode", "balanced")).strip().lower()
        if default_mode not in VALID_PLANNER_MODES:
            default_mode = "balanced"

        date_only_slot = str(merged.get("date_only_fallback_slot", "morning")).strip().lower()
        if date_only_slot not in VALID_SESSION_NAMES:
            date_only_slot = "morning"

        default_ev_dur = _int_min(
            merged.get("default_event_duration_min", sched_cfg.get("default_event_duration_min", 120)),
            120,
            lo=1,
        )

        return cls(
            enabled=_bool(merged.get("enabled", True), True),
            default_mode=default_mode,
            default_max_events_k=_int_min(merged.get("default_max_events_k"), 4, lo=0),
            default_k_opt=_int_min(merged.get("default_k_opt"), 2, lo=0),
            default_event_duration_min=default_ev_dur,
            max_duration_cap_min=_int_min(merged.get("max_duration_cap_min"), 480, lo=1),
            effort_ref_min=_finite_float(merged.get("effort_ref_min"), 240.0, lo=1.0),
            cost_epsilon=_finite_float(merged.get("cost_epsilon"), 0.05, lo=1e-6),
            auto_pin_mandatory=_bool(merged.get("auto_pin_mandatory", True), True),
            async_online_multiday_no_session_block=_bool(
                merged.get("async_online_multiday_no_session_block", True), True
            ),
            async_online_max_hours=_finite_float(merged.get("async_online_max_hours"), 6.0, lo=0.01),
            online_flexible_effort_min=_int_min(merged.get("online_flexible_effort_min"), 60, lo=0),
            long_campaign_max_days=_int_min(merged.get("long_campaign_max_days"), 3, lo=1),
            date_only_fallback_slot=date_only_slot,
            lunch_gap_split_hour=_finite_float(merged.get("lunch_gap_split_hour"), 12.5, lo=0.0, hi=24.0),
            session_bounds=session_bounds,
            fast_weights=fast_weights,
            interest_weights=interest_weights,
            balanced_weights=balanced_weights,
            use_profile_weights_in_balanced=use_prof_bal,
            optional_alpha_gain=opt_alpha,
            optional_p_ref=opt_p_ref,
            optional_suitability_weights=opt_suit_weights,
            optional_hurdle_theta=opt_theta,
            scale_points=scale_points,
            scale_objective=scale_objective,
            max_time_seconds=max_time_seconds,
            prefer_cpsat=prefer_cpsat,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "default_mode": self.default_mode,
            "default_max_events_k": int(self.default_max_events_k),
            "default_k_opt": int(self.default_k_opt),
            "default_event_duration_min": int(self.default_event_duration_min),
            "max_duration_cap_min": int(self.max_duration_cap_min),
            "effort_ref_min": round(float(self.effort_ref_min), 6),
            "cost_epsilon": round(float(self.cost_epsilon), 6),
            "auto_pin_mandatory": bool(self.auto_pin_mandatory),
            "async_online_multiday_no_session_block": bool(self.async_online_multiday_no_session_block),
            "async_online_max_hours": round(float(self.async_online_max_hours), 6),
            "online_flexible_effort_min": int(self.online_flexible_effort_min),
            "long_campaign_max_days": int(self.long_campaign_max_days),
            "date_only_fallback_slot": self.date_only_fallback_slot,
            "lunch_gap_split_hour": round(float(self.lunch_gap_split_hour), 6),
            "session_bounds": {
                k: [round(float(v[0]), 6), round(float(v[1]), 6)]
                for k, v in self.session_bounds.items()
            },
            "fast_weights": [round(float(x), 6) for x in self.fast_weights],
            "interest_weights": [round(float(x), 6) for x in self.interest_weights],
            "balanced_weights": [round(float(x), 6) for x in self.balanced_weights],
            "use_profile_weights_in_balanced": bool(self.use_profile_weights_in_balanced),
            "optional_alpha_gain": round(float(self.optional_alpha_gain), 6),
            "optional_p_ref": round(float(self.optional_p_ref), 6),
            "optional_suitability_weights": [
                round(float(x), 6) for x in self.optional_suitability_weights
            ],
            "optional_hurdle_theta": round(float(self.optional_hurdle_theta), 6),
            "scale_points": int(self.scale_points),
            "scale_objective": int(self.scale_objective),
            "max_time_seconds": round(float(self.max_time_seconds), 6),
            "prefer_cpsat": bool(self.prefer_cpsat),
        }


@dataclass(frozen=True)
class PlannerRequest:
    """User-provided weekly planning request parameters."""

    week_start: Optional[str] = None
    weekly_target: Optional[float] = None
    mode: str = "balanced"
    max_events_k: int = 4
    max_optional_k: Optional[int] = None
    max_budget_vnd: Optional[int] = None
    confirmed_event_ids: List[str] = field(default_factory=list)
    reference_now: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "week_start": self.week_start,
            "weekly_target": self.weekly_target,
            "mode": self.mode,
            "max_events_k": self.max_events_k,
            "max_optional_k": self.max_optional_k,
            "max_budget_vnd": self.max_budget_vnd,
            "confirmed_event_ids": list(self.confirmed_event_ids),
            "reference_now": self.reference_now,
        }


@dataclass(frozen=True)
class PlannedEventItem:
    """Single selected activity in `core_events`, `optional_events`, or `flexible_events`."""

    event_id: str
    title: str
    tier: str  # "mandatory" | "pinned" | "core" | "optional"
    rubric_item_id: Optional[str]
    parent_group_id: Optional[str]
    expected_points: float
    marginal_effective_points: float
    fee_vnd: int
    fee_unknown: bool
    online_mode: Optional[str]
    display_track: str  # "fixed_schedule" | "online_flexible" | "long_campaign"
    is_online_flexible: bool
    is_long_campaign: bool
    start_datetime: Optional[str]
    end_datetime: Optional[str]
    duration_min: int
    estimated_travel_min: int
    sessions: List[int]
    session_labels: List[str]
    interest: float
    fit: float
    urgency: float
    mode_cost: float
    optional_net_utility: Optional[float] = None
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "title": self.title,
            "tier": self.tier,
            "rubric_item_id": self.rubric_item_id,
            "parent_group_id": self.parent_group_id,
            "expected_points": round(float(self.expected_points), 4),
            "marginal_effective_points": round(float(self.marginal_effective_points), 4),
            "fee_vnd": int(self.fee_vnd),
            "fee_unknown": bool(self.fee_unknown),
            "online_mode": self.online_mode,
            "display_track": self.display_track,
            "is_online_flexible": bool(self.is_online_flexible),
            "is_long_campaign": bool(self.is_long_campaign),
            "start_datetime": self.start_datetime,
            "end_datetime": self.end_datetime,
            "duration_min": int(self.duration_min),
            "estimated_travel_min": int(self.estimated_travel_min),
            "sessions": [int(j) for j in self.sessions],
            "session_labels": list(self.session_labels),
            "interest": round(float(self.interest), 6),
            "fit": round(float(self.fit), 6),
            "urgency": round(float(self.urgency), 6),
            "mode_cost": round(float(self.mode_cost), 6),
            "optional_net_utility": (
                round(float(self.optional_net_utility), 6)
                if self.optional_net_utility is not None
                else None
            ),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class PlanMetrics:
    """Aggregated schedule & DRL score metrics verified against Module 6 rules."""

    event_count: int
    online_count: int
    offline_count: int
    sessions_used_count: int
    total_points_gained: float
    points_gained_by_group: Dict[str, float]
    projected_by_group: Dict[str, float]
    projected_total_score: float
    total_fee_vnd: int
    remaining_budget_vnd: Optional[int]
    total_duration_min: int
    total_travel_min: int
    avg_interest: float
    avg_fit: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_count": int(self.event_count),
            "online_count": int(self.online_count),
            "offline_count": int(self.offline_count),
            "sessions_used_count": int(self.sessions_used_count),
            "total_points_gained": round(float(self.total_points_gained), 4),
            "points_gained_by_group": {
                k: round(float(v), 4) for k, v in self.points_gained_by_group.items()
            },
            "projected_by_group": {
                k: round(float(v), 4) for k, v in self.projected_by_group.items()
            },
            "projected_total_score": round(float(self.projected_total_score), 4),
            "total_fee_vnd": int(self.total_fee_vnd),
            "remaining_budget_vnd": (
                int(self.remaining_budget_vnd) if self.remaining_budget_vnd is not None else None
            ),
            "total_duration_min": int(self.total_duration_min),
            "total_travel_min": int(self.total_travel_min),
            "avg_interest": round(float(self.avg_interest), 6),
            "avg_fit": round(float(self.avg_fit), 6),
        }


@dataclass
class PlannerResult:
    """Complete structured output of P7 Weekly Schedule Planner."""

    status: str  # "optimal" | "partial_target" | "empty_pool"
    is_target_feasible: bool
    mode: str
    week_start: str
    week_end: str
    raw_target_points: float
    target_points: float
    target_capped_by_total: bool
    target_source: str  # "weekly_target" | "semester_shortfall"
    max_achievable_points: float
    shortfall_points: float
    constraints_applied: Dict[str, Any]
    core_events: List[PlannedEventItem]
    optional_events: List[PlannedEventItem]
    session_grid: Dict[str, Dict[str, Optional[Dict[str, str]]]]
    flexible_events: List[PlannedEventItem]
    metrics_core: PlanMetrics
    metrics_total: PlanMetrics
    excluded_from_week: List[Dict[str, Any]]
    warnings: List[str]
    solver_info: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "is_target_feasible": bool(self.is_target_feasible),
            "mode": self.mode,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "raw_target_points": round(float(self.raw_target_points), 4),
            "target_points": round(float(self.target_points), 4),
            "target_capped_by_total": bool(self.target_capped_by_total),
            "target_source": self.target_source,
            "max_achievable_points": round(float(self.max_achievable_points), 4),
            "shortfall_points": round(float(self.shortfall_points), 4),
            "constraints_applied": dict(self.constraints_applied),
            "core_events": [item.to_dict() for item in self.core_events],
            "optional_events": [item.to_dict() for item in self.optional_events],
            "session_grid": {
                day: {
                    slot: (dict(cell) if cell is not None else None)
                    for slot, cell in slots.items()
                }
                for day, slots in self.session_grid.items()
            },
            "flexible_events": [item.to_dict() for item in self.flexible_events],
            "metrics_core": self.metrics_core.to_dict(),
            "metrics_total": self.metrics_total.to_dict(),
            "excluded_from_week": [dict(x) for x in self.excluded_from_week],
            "warnings": list(self.warnings),
            "solver_info": dict(self.solver_info),
        }


# ---------------------------------------------------------------------------
# Internal preprocessed representation
# ---------------------------------------------------------------------------


@dataclass
class _CandidateData:
    """Normalized in-week candidate used internally by CP-SAT and Greedy solvers."""

    idx: int
    scored: ScoredCandidate
    event_id: str
    title: str
    rubric_item_id: Optional[str]
    rubric_item_key: Optional[str]
    group_id: Optional[str]
    is_online: bool
    online_mode: Optional[str]
    display_track: str  # "fixed_schedule" | "online_flexible" | "long_campaign"
    is_online_flexible: bool
    is_long_campaign: bool
    ev_start: Optional[datetime]
    ev_end: Optional[datetime]
    duration_min: int
    estimated_travel_min: int
    sessions: List[int]
    sessions_set: Set[int]
    session_labels: List[str]
    p_i: float
    p_int: int
    fee_vnd: int
    fee_unknown: bool
    interest: float
    fit: float
    urgency: float
    mode_cost: float
    cost_int: int
    optional_u: float
    is_user_confirmed: bool
    is_mandatory_pinned: bool
    warnings: List[str]

    @property
    def is_pinned(self) -> bool:
        return self.is_user_confirmed or self.is_mandatory_pinned

    @property
    def start_sort_key(self) -> Tuple[int, datetime]:
        if self.display_track == "fixed_schedule" and self.ev_start is not None:
            return (0, self.ev_start)
        if self.ev_start is not None:
            return (1, self.ev_start)
        return (2, _MAX_SORT_DT)


@dataclass
class _SolveOutcome:
    core_indices: Set[int]
    optional_indices: Set[int]
    is_target_feasible: bool
    max_achievable_points: float
    solver_g_core: float
    solver_g_total: float
    backend: str
    solver_status: str
    status_step1: str
    status_step2: str
    status_step3: str


# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------


def _is_online_event(event: EventNormalized) -> bool:
    """Determine if event is online per §2.2 (`online_mode == 'online'` or `is_online is True`)."""
    if event.online_mode is not None:
        return str(event.online_mode).strip().lower() == "online"
    return event.is_online is True


def _parse_local_dt(raw: Optional[str], tz: timezone) -> Optional[datetime]:
    """Parse ISO-8601 string and convert/localize to `tz` (UTC+7); return None on empty/invalid."""
    if not raw or not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = parse_iso_datetime(raw.strip())
    except ValueError:
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _format_session_label(week_start: datetime, session_idx: int) -> str:
    """Format session index `j = 3*d + s` as e.g. `'T4 · Chiều (18/11)'`."""
    d, s = divmod(int(session_idx), 3)
    day_dt = week_start + timedelta(days=d)
    day_vi = _WEEKDAY_VI[day_dt.weekday()]
    slot_vi = _SLOT_VI[VALID_SESSION_NAMES[s]]
    return f"{day_vi} · {slot_vi} ({day_dt.strftime('%d/%m')})"


def _dedupe_ordered(items: Sequence[str]) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _empty_session_grid(week_start: datetime) -> Dict[str, Dict[str, Optional[Dict[str, str]]]]:
    grid: Dict[str, Dict[str, Optional[Dict[str, str]]]] = {}
    for d in range(7):
        day_key = (week_start + timedelta(days=d)).date().isoformat()
        grid[day_key] = {slot: None for slot in VALID_SESSION_NAMES}
    return grid


# ---------------------------------------------------------------------------
# Main WeeklySchedulePlanner
# ---------------------------------------------------------------------------


class WeeklySchedulePlanner:
    """P7 Weekly Schedule Planner (3-stage CP-SAT with 2-strategy deterministic Greedy Fallback)."""

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        credit_engine: Optional[RubricCreditEngine] = None,
    ) -> None:
        self._raw_config: Dict[str, Any] = (
            config if config is not None else load_recommendation_config()
        )
        self._default_config: PlannerConfig = PlannerConfig.from_config(self._raw_config)
        self._credit_engine: RubricCreditEngine = (
            credit_engine if credit_engine is not None else RubricCreditEngine()
        )
        sched_cfg = self._raw_config.get("schedule") or {}
        tz_hours = int(sched_cfg.get("default_timezone_offset_hours", 7))
        self._default_tz: timezone = timezone(timedelta(hours=tz_hours))
        gain_cfg = (self._raw_config.get("scoring") or {}).get("gain") or {}
        self._fallback_min_weight: float = max(
            0.0, min(1.0, float(gain_cfg.get("fallback_min_weight", 0.7)))
        )

    @property
    def default_config(self) -> PlannerConfig:
        return self._default_config

    # ------------------------------------------------------------------
    # Public entrypoint
    # ------------------------------------------------------------------

    def plan(
        self,
        scored_candidates: Sequence[ScoredCandidate],
        *,
        shortfall: GroupShortfall,
        request: PlannerRequest,
        profile_weights: Optional[ScoringWeights] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> PlannerResult:
        """Compute optimal weekly Core + Optional plan from P6 `scored_candidates`."""
        t0 = time.perf_counter()
        cfg = (
            PlannerConfig.from_config(self._raw_config, overrides=overrides)
            if overrides
            else self._default_config
        )

        # 1. Validate request parameters & resolve week window
        mode, max_events_k, max_optional_k, max_budget_vnd, week_start_dt, week_end_dt = (
            self._validate_and_resolve_request(request, cfg)
        )

        # 2. Resolve remaining caps (R_c, R_total) and target (with auto-clamping D-P7P-5)
        total_max = float(self._credit_engine.total_max)
        r_by_group: Dict[str, float] = {
            grp: max(0.0, float(shortfall.remaining_cap_by_group.get(grp, 0.0)))
            for grp in POSITIVE_GROUPS
        }
        r_total: float = max(0.0, total_max - float(shortfall.current_total))

        if request.weekly_target is not None:
            raw_target = max(0.0, float(request.weekly_target))
            target_source = "weekly_target"
        else:
            raw_target = max(0.0, float(shortfall.target_total) - float(shortfall.current_total))
            target_source = "semester_shortfall"

        plan_warnings: List[str] = []
        if raw_target > r_total + _EPS_TOL:
            target_points = r_total
            target_capped_by_total = True
            plan_warnings.append("target_capped_by_remaining_total")
        else:
            target_points = raw_target
            target_capped_by_total = False

        # 3. Filter into week window, classify online/offline, build 21-session matrix a_ij
        confirmed_req_set = {
            str(eid).strip()
            for eid in (request.confirmed_event_ids or [])
            if str(eid).strip()
        }
        items, excluded_from_week = self._prepare_candidates(
            scored_candidates=scored_candidates,
            week_start=week_start_dt,
            week_end=week_end_dt,
            confirmed_set=confirmed_req_set,
            mode=mode,
            cfg=cfg,
            profile_weights=profile_weights,
        )

        # 4. Build symmetric rubric exclusive_with pairs
        exclusive_pairs, exclusive_neighbors = self._build_exclusive_pairs(items)

        # 5. Defensive Pre-Check on C = C_user ∪ C_mand (raises PlannerValidationError)
        c_user_indices = {it.idx for it in items if it.is_user_confirmed}
        c_mand_indices = {it.idx for it in items if it.is_mandatory_pinned}
        c_all_indices = c_user_indices | c_mand_indices

        self._validate_pinned_preconditions(
            items=items,
            c_user=c_user_indices,
            c_mand=c_mand_indices,
            max_events_k=max_events_k,
            max_budget_vnd=max_budget_vnd,
            exclusive_pairs=exclusive_pairs,
            week_start=week_start_dt,
        )

        constraints_applied: Dict[str, Any] = {
            "max_events_k": int(max_events_k),
            "max_optional_k": int(max_optional_k),
            "max_budget_vnd": int(max_budget_vnd) if max_budget_vnd is not None else None,
            "remaining_cap_by_group": {k: round(v, 4) for k, v in r_by_group.items()},
            "remaining_total_cap": round(r_total, 4),
            "confirmed_event_ids": sorted(items[i].event_id for i in c_user_indices),
            "mandatory_event_ids": sorted(items[i].event_id for i in c_mand_indices),
        }

        # 6. Early return on empty in-week candidate pool
        if not items:
            empty_metrics = self._compute_metrics(
                selected_items=[],
                shortfall=shortfall,
                r_by_group=r_by_group,
                r_total=r_total,
                max_budget_vnd=max_budget_vnd,
            )
            solve_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            is_feas_empty = target_points <= _EPS_TOL
            return PlannerResult(
                status="empty_pool",
                is_target_feasible=is_feas_empty,
                mode=mode,
                week_start=week_start_dt.date().isoformat(),
                week_end=week_end_dt.date().isoformat(),
                raw_target_points=round(raw_target, 4),
                target_points=round(target_points, 4),
                target_capped_by_total=target_capped_by_total,
                target_source=target_source,
                max_achievable_points=0.0,
                shortfall_points=0.0 if is_feas_empty else round(target_points, 4),
                constraints_applied=constraints_applied,
                core_events=[],
                optional_events=[],
                session_grid=_empty_session_grid(week_start_dt),
                flexible_events=[],
                metrics_core=empty_metrics,
                metrics_total=empty_metrics,
                excluded_from_week=excluded_from_week,
                warnings=_dedupe_ordered(plan_warnings),
                solver_info={
                    "backend": "none",
                    "solver_status": "empty_pool",
                    "status_step1": "SKIPPED",
                    "status_step2": "SKIPPED",
                    "status_step3": "SKIPPED",
                    "solve_ms": solve_ms,
                    "candidate_count": 0,
                    "module6_verified": True,
                    "module6_diff": 0.0,
                },
            )

        # 7. Solve 3-stage optimization (CP-SAT primary, 2-strategy Greedy Fallback)
        outcome: Optional[_SolveOutcome] = None
        fallback_reason: Optional[str] = None

        if cfg.prefer_cpsat and HAS_ORTOOLS:
            outcome = self._solve_cpsat(
                items=items,
                c_all=c_all_indices,
                r_by_group=r_by_group,
                r_total=r_total,
                target_points=target_points,
                max_events_k=max_events_k,
                max_optional_k=max_optional_k,
                max_budget_vnd=max_budget_vnd,
                exclusive_pairs=exclusive_pairs,
                cfg=cfg,
            )
            if outcome is None:
                fallback_reason = "fallback_timeout"
        elif not cfg.prefer_cpsat:
            fallback_reason = "forced_greedy"
        else:
            fallback_reason = "fallback_no_ortools"

        if outcome is None:
            outcome = self._solve_greedy_fallback(
                items=items,
                c_all=c_all_indices,
                r_by_group=r_by_group,
                r_total=r_total,
                target_points=target_points,
                max_events_k=max_events_k,
                max_optional_k=max_optional_k,
                max_budget_vnd=max_budget_vnd,
                exclusive_neighbors=exclusive_neighbors,
                cfg=cfg,
                solver_status=fallback_reason or "fallback_no_ortools",
            )

        # 8. Deterministic sorting (D-P7P-15) & sequential marginal_effective_points
        core_events, optional_events = self._build_sorted_planned_items(
            items=items,
            core_indices=outcome.core_indices,
            optional_indices=outcome.optional_indices,
            r_by_group=r_by_group,
            r_total=r_total,
            cfg=cfg,
        )

        # 9. Build 7x3 session_grid & flexible_events
        session_grid = _empty_session_grid(week_start_dt)
        flexible_events: List[PlannedEventItem] = []
        for planned in (*core_events, *optional_events):
            if planned.display_track in ("online_flexible", "long_campaign") or not planned.sessions:
                flexible_events.append(planned)
            else:
                for j in planned.sessions:
                    d, s = divmod(j, 3)
                    day_key = (week_start_dt + timedelta(days=d)).date().isoformat()
                    slot_name = VALID_SESSION_NAMES[s]
                    session_grid[day_key][slot_name] = {
                        "event_id": planned.event_id,
                        "tier": planned.tier,
                    }

        # 10. Module 6 post-verification & metrics computation (§3.6)
        metrics_core = self._compute_metrics(
            selected_items=core_events,
            shortfall=shortfall,
            r_by_group=r_by_group,
            r_total=r_total,
            max_budget_vnd=max_budget_vnd,
        )
        metrics_total = self._compute_metrics(
            selected_items=[*core_events, *optional_events],
            shortfall=shortfall,
            r_by_group=r_by_group,
            r_total=r_total,
            max_budget_vnd=max_budget_vnd,
        )

        m6_diff = max(
            abs(outcome.solver_g_core - metrics_core.total_points_gained),
            abs(outcome.solver_g_total - metrics_total.total_points_gained),
        )
        module6_verified = m6_diff <= 0.01 + 1e-6

        status = "optimal" if outcome.is_target_feasible else "partial_target"
        shortfall_pts = (
            0.0
            if outcome.is_target_feasible
            else max(0.0, round(target_points - metrics_core.total_points_gained, 4))
        )

        if status == "partial_target":
            plan_warnings.append("partial_target_shortfall")
        for planned in (*core_events, *optional_events):
            for w in planned.warnings:
                plan_warnings.append(w)

        solve_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return PlannerResult(
            status=status,
            is_target_feasible=outcome.is_target_feasible,
            mode=mode,
            week_start=week_start_dt.date().isoformat(),
            week_end=week_end_dt.date().isoformat(),
            raw_target_points=round(raw_target, 4),
            target_points=round(target_points, 4),
            target_capped_by_total=target_capped_by_total,
            target_source=target_source,
            max_achievable_points=round(outcome.max_achievable_points, 4),
            shortfall_points=shortfall_pts,
            constraints_applied=constraints_applied,
            core_events=core_events,
            optional_events=optional_events,
            session_grid=session_grid,
            flexible_events=flexible_events,
            metrics_core=metrics_core,
            metrics_total=metrics_total,
            excluded_from_week=excluded_from_week,
            warnings=_dedupe_ordered(plan_warnings),
            solver_info={
                "backend": outcome.backend,
                "solver_status": outcome.solver_status,
                "status_step1": outcome.status_step1,
                "status_step2": outcome.status_step2,
                "status_step3": outcome.status_step3,
                "solve_ms": solve_ms,
                "candidate_count": len(items),
                "module6_verified": bool(module6_verified),
                "module6_diff": round(float(m6_diff), 6),
            },
        )

    # ------------------------------------------------------------------
    # Step 1: Request validation & week window resolution (§2.1)
    # ------------------------------------------------------------------

    def _validate_and_resolve_request(
        self,
        request: PlannerRequest,
        cfg: PlannerConfig,
    ) -> Tuple[str, int, int, Optional[int], datetime, datetime]:
        violations: List[Dict[str, Any]] = []

        # Mode
        raw_mode = cfg.default_mode if request.mode is None else str(request.mode).strip().lower()
        if raw_mode not in VALID_PLANNER_MODES:
            violations.append(
                {
                    "code": "invalid_mode",
                    "field": "mode",
                    "value": request.mode,
                    "allowed": list(VALID_PLANNER_MODES),
                    "message": f"mode '{request.mode}' must be one of {VALID_PLANNER_MODES}.",
                }
            )

        # max_events_k (K)
        max_k = cfg.default_max_events_k if request.max_events_k is None else request.max_events_k
        if isinstance(max_k, bool) or not isinstance(max_k, int) or max_k < 0:
            violations.append(
                {
                    "code": "invalid_max_events_k",
                    "field": "max_events_k",
                    "value": request.max_events_k,
                    "message": f"max_events_k must be an integer >= 0, got {request.max_events_k!r}.",
                }
            )
            max_k = 0

        # max_optional_k (K_opt)
        max_opt_k = cfg.default_k_opt if request.max_optional_k is None else request.max_optional_k
        if isinstance(max_opt_k, bool) or not isinstance(max_opt_k, int) or max_opt_k < 0:
            violations.append(
                {
                    "code": "invalid_max_optional_k",
                    "field": "max_optional_k",
                    "value": request.max_optional_k,
                    "message": f"max_optional_k must be an integer >= 0, got {request.max_optional_k!r}.",
                }
            )
            max_opt_k = 0

        # max_budget_vnd (B)
        max_budget = request.max_budget_vnd
        if max_budget is not None:
            if isinstance(max_budget, bool) or not isinstance(max_budget, int) or max_budget < 0:
                violations.append(
                    {
                        "code": "invalid_max_budget_vnd",
                        "field": "max_budget_vnd",
                        "value": max_budget,
                        "message": f"max_budget_vnd must be an integer >= 0 or None, got {max_budget!r}.",
                    }
                )
                max_budget = None

        # weekly_target finiteness (reject booleans, since isinstance(True, int) in Python)
        if request.weekly_target is not None:
            try:
                if isinstance(request.weekly_target, bool):
                    raise TypeError("bool is not a valid weekly_target")
                wt = float(request.weekly_target)
                if not math.isfinite(wt):
                    raise ValueError("non-finite")
            except (TypeError, ValueError):
                violations.append(
                    {
                        "code": "invalid_weekly_target",
                        "field": "weekly_target",
                        "value": request.weekly_target,
                        "message": f"weekly_target must be a finite number, got {request.weekly_target!r}.",
                    }
                )

        # reference_now
        ref_now_dt: Optional[datetime] = None
        if request.reference_now is not None and str(request.reference_now).strip():
            raw_ref = str(request.reference_now).strip()
            if len(raw_ref) == 10 and raw_ref[4] == "-" and raw_ref[7] == "-":
                parsed_ref = _parse_local_dt(f"{raw_ref}T08:00:00", self._default_tz)
            else:
                parsed_ref = _parse_local_dt(raw_ref, self._default_tz)
            if parsed_ref is None:
                violations.append(
                    {
                        "code": "invalid_reference_now",
                        "field": "reference_now",
                        "value": request.reference_now,
                        "message": f"Invalid ISO-8601 reference_now: {request.reference_now!r}.",
                    }
                )
            else:
                ref_now_dt = parsed_ref
        else:
            ref_now_dt = parse_reference_now(None, self._default_tz).astimezone(self._default_tz)

        # week_start -> 00:00:00+07:00
        week_start_dt: Optional[datetime] = None
        if request.week_start is not None and str(request.week_start).strip():
            ws_str = str(request.week_start).strip()
            parsed_ws = _parse_local_dt(ws_str, self._default_tz)
            if parsed_ws is None:
                violations.append(
                    {
                        "code": "invalid_week_start",
                        "field": "week_start",
                        "value": request.week_start,
                        "message": f"Invalid ISO date/datetime for week_start: {request.week_start!r}.",
                    }
                )
            else:
                week_start_dt = parsed_ws.replace(hour=0, minute=0, second=0, microsecond=0)
        elif ref_now_dt is not None:
            monday = ref_now_dt.date() - timedelta(days=ref_now_dt.weekday())
            week_start_dt = datetime(
                monday.year, monday.month, monday.day, 0, 0, 0, tzinfo=self._default_tz
            )

        if violations:
            raise PlannerValidationError(
                "Invalid planner request parameters: "
                + "; ".join(v["message"] for v in violations),
                violations=violations,
            )

        assert week_start_dt is not None
        week_end_dt = week_start_dt + timedelta(days=7)
        return raw_mode, int(max_k), int(max_opt_k), max_budget, week_start_dt, week_end_dt

    # ------------------------------------------------------------------
    # Step 2: Week filter, Online classification & 21-session matrix (§2.2–§2.4)
    # ------------------------------------------------------------------

    def _prepare_candidates(
        self,
        *,
        scored_candidates: Sequence[ScoredCandidate],
        week_start: datetime,
        week_end: datetime,
        confirmed_set: Set[str],
        mode: str,
        cfg: PlannerConfig,
        profile_weights: Optional[ScoringWeights],
    ) -> Tuple[List[_CandidateData], List[Dict[str, Any]]]:
        raw_items: List[_CandidateData] = []
        excluded: List[Dict[str, Any]] = []
        seen_eids: Set[str] = set()

        for sc in scored_candidates:
            ev = sc.candidate.event
            if ev.event_id in seen_eids:
                continue
            seen_eids.add(ev.event_id)

            is_online = _is_online_event(ev)
            raw_start = _parse_local_dt(ev.start_datetime, self._default_tz)
            raw_end = _parse_local_dt(ev.end_datetime, self._default_tz)
            reg_start = _parse_local_dt(ev.reg_start_datetime, self._default_tz)
            reg_end = _parse_local_dt(ev.reg_end_datetime, self._default_tz)

            item_warnings: List[str] = []
            sessions: List[int] = []
            display_track: str
            is_online_flexible = False
            is_long_campaign = False
            ev_start: Optional[datetime] = None
            ev_end: Optional[datetime] = None
            duration_min: int

            if raw_start is None:
                if not is_online:
                    excluded.append(
                        {
                            "event_id": ev.event_id,
                            "title": ev.title,
                            "reason_code": "missing_start_datetime",
                            "detail": "Sự kiện offline/hybrid thiếu thời gian bắt đầu (start_datetime).",
                        }
                    )
                    continue
                # Online without start_datetime: check registration window against week window
                if reg_end is not None and reg_end <= week_start:
                    excluded.append(
                        {
                            "event_id": ev.event_id,
                            "title": ev.title,
                            "reason_code": "outside_week_window",
                            "detail": f"Hạn đăng ký ({reg_end.isoformat()}) kết thúc trước khung tuần.",
                        }
                    )
                    continue
                if reg_start is not None and reg_start >= week_end:
                    excluded.append(
                        {
                            "event_id": ev.event_id,
                            "title": ev.title,
                            "reason_code": "outside_week_window",
                            "detail": f"Thời gian mở đăng ký ({reg_start.isoformat()}) sau khung tuần.",
                        }
                    )
                    continue
                # Case A1: Online flexible (missing start_datetime, valid reg window)
                display_track = "online_flexible"
                is_online_flexible = True
                duration_min = int(cfg.online_flexible_effort_min)
                item_warnings.append("online_no_fixed_time")
            else:
                ev_start = raw_start
                if raw_end is not None and raw_end > ev_start:
                    ev_end = raw_end
                else:
                    ev_end = ev_start + timedelta(minutes=int(cfg.default_event_duration_min))

                # Week window intersection: ev_start < week_end and ev_end > week_start
                if not (ev_start < week_end and ev_end > week_start):
                    excluded.append(
                        {
                            "event_id": ev.event_id,
                            "title": ev.title,
                            "reason_code": "outside_week_window",
                            "detail": (
                                f"Khoảng [{ev_start.isoformat()}, {ev_end.isoformat()}) "
                                f"không giao khung tuần [{week_start.date().isoformat()}, {week_end.date().isoformat()})."
                            ),
                        }
                    )
                    continue

                is_midnight_start = (
                    ev_start.hour == 0
                    and ev_start.minute == 0
                    and ev_start.second == 0
                    and ev_start.microsecond == 0
                )
                is_date_only = is_midnight_start and (raw_end is None)
                span_hours = (ev_end - ev_start).total_seconds() / 3600.0
                span_days = (ev_end.date() - ev_start.date()).days

                # Case A (A2 / A3): Online without fixed time
                is_online_async = (
                    is_online
                    and cfg.async_online_multiday_no_session_block
                    and (ev_end.date() > ev_start.date() or span_hours > cfg.async_online_max_hours)
                )
                if is_online and (is_date_only or is_online_async):
                    display_track = "online_flexible"
                    is_online_flexible = True
                    duration_min = int(cfg.online_flexible_effort_min)
                    if is_date_only:
                        item_warnings.append("online_no_fixed_time")
                # Case B: Long campaign >= long_campaign_max_days (default 3 days)
                elif span_days >= int(cfg.long_campaign_max_days):
                    display_track = "long_campaign"
                    is_long_campaign = True
                    duration_min = int(cfg.online_flexible_effort_min)
                    item_warnings.append("long_campaign_unblocked")
                # Case C: Offline/Hybrid date-only (00:00:00 and original end is None)
                elif (not is_online) and is_date_only:
                    display_track = "fixed_schedule"
                    d_idx = (ev_start.date() - week_start.date()).days
                    slot_idx = VALID_SESSION_NAMES.index(cfg.date_only_fallback_slot)
                    if 0 <= d_idx <= 6:
                        sessions = [3 * d_idx + slot_idx]
                    raw_dur_min = int(round((ev_end - ev_start).total_seconds() / 60.0))
                    duration_min = max(1, min(raw_dur_min, int(cfg.max_duration_cap_min)))
                    item_warnings.append("missing_exact_time")
                # Case D: Fixed schedule (Offline/Hybrid < 3 days OR Online <= 6h same day)
                else:
                    display_track = "fixed_schedule"
                    t_s = max(ev_start, week_start)
                    t_e = min(ev_end, week_end)
                    sessions, gap_warn = self._map_fixed_sessions(t_s, t_e, week_start, cfg)
                    if gap_warn:
                        item_warnings.append(gap_warn)
                    raw_dur_min = int(round((ev_end - ev_start).total_seconds() / 60.0))
                    duration_min = max(1, min(raw_dur_min, int(cfg.max_duration_cap_min)))

            # Parameter normalization (§2.4)
            ce = sc.candidate.credit_estimate
            mi = sc.candidate.mandatory_info
            rubric_item_id = (
                ce.rubric_item_id
                or sc.scored_event.rubric_item_id
                or sc.candidate.rubric_item_id
            )
            group_id = (
                ce.group_id
                or sc.scored_event.parent_group_id
                or sc.candidate.parent_group_id
            )
            rubric_item_key: Optional[str] = None
            if rubric_item_id:
                lookup = self._credit_engine.get_item_spec(rubric_item_id)
                if lookup is not None:
                    rubric_item_key = lookup[0]

            if mi.is_mandatory or (not ce.is_credit_eligible) or (group_id not in POSITIVE_GROUPS):
                p_i = 0.0
            elif ce.source == "rule_fallback":
                p_i = max(
                    0.0,
                    self._fallback_min_weight * float(ce.min_points)
                    + (1.0 - self._fallback_min_weight) * float(ce.expected_points),
                )
            else:
                p_i = max(0.0, float(ce.expected_points))

            p_int = max(0, int(round(p_i * cfg.scale_points)))

            if ev.fee_vnd is None:
                fee_vnd = 0
                fee_unknown = True
                item_warnings.append("fee_unknown")
            else:
                fee_vnd = max(0, int(ev.fee_vnd))
                fee_unknown = False

            raw_travel = (
                sc.fit_assessment.estimated_travel_min
                if sc.fit_assessment.estimated_travel_min is not None
                else sc.candidate.estimated_travel_min
            )
            travel_min = 0 if is_online else max(0, int(raw_travel or 0))

            interest = max(0.0, min(1.0, float(sc.scored_event.interest)))
            fit = max(0.0, min(1.0, float(sc.scored_event.fit)))
            urgency = max(0.0, min(1.0, float(sc.scored_event.urgency)))

            mode_cost = self._compute_mode_cost(
                mode=mode,
                p_i=p_i,
                duration_min=duration_min,
                travel_min=travel_min,
                interest=interest,
                fit=fit,
                cfg=cfg,
                profile_weights=profile_weights,
            )
            max_tie = min(5, max(0, cfg.scale_objective // 2000))
            tie_urg_int = int(round((1.0 - urgency) * max_tie))
            cost_int = max(1, int(round(mode_cost * cfg.scale_objective))) + tie_urg_int

            w_u_int, w_u_fit = cfg.optional_suitability_weights
            optional_u = max(0.0, min(1.0, w_u_int * interest + w_u_fit * fit))

            is_mand_pinned = bool(cfg.auto_pin_mandatory and mi.is_mandatory)
            is_user_confirmed = ev.event_id in confirmed_set

            session_labels = [_format_session_label(week_start, j) for j in sessions]
            online_mode = (
                ev.online_mode
                if ev.online_mode is not None
                else ("online" if is_online else ("offline" if ev.is_online is False else None))
            )

            raw_items.append(
                _CandidateData(
                    idx=0,  # assigned after deterministic sort by event_id
                    scored=sc,
                    event_id=ev.event_id,
                    title=ev.title,
                    rubric_item_id=rubric_item_id,
                    rubric_item_key=rubric_item_key,
                    group_id=group_id,
                    is_online=is_online,
                    online_mode=online_mode,
                    display_track=display_track,
                    is_online_flexible=is_online_flexible,
                    is_long_campaign=is_long_campaign,
                    ev_start=ev_start,
                    ev_end=ev_end,
                    duration_min=duration_min,
                    estimated_travel_min=travel_min,
                    sessions=sessions,
                    sessions_set=set(sessions),
                    session_labels=session_labels,
                    p_i=p_i,
                    p_int=p_int,
                    fee_vnd=fee_vnd,
                    fee_unknown=fee_unknown,
                    interest=interest,
                    fit=fit,
                    urgency=urgency,
                    mode_cost=mode_cost,
                    cost_int=cost_int,
                    optional_u=optional_u,
                    is_user_confirmed=is_user_confirmed,
                    is_mandatory_pinned=is_mand_pinned,
                    warnings=_dedupe_ordered(item_warnings),
                )
            )

        # Deterministic candidate indexing by event_id for reproducible CP-SAT/Greedy runs
        raw_items.sort(key=lambda it: it.event_id)
        for new_idx, it in enumerate(raw_items):
            it.idx = new_idx

        return raw_items, excluded

    def _map_fixed_sessions(
        self,
        t_s: datetime,
        t_e: datetime,
        week_start: datetime,
        cfg: PlannerConfig,
    ) -> Tuple[List[int], Optional[str]]:
        """Map clipped interval `[t_s, t_e]` to occupied HCMUS session indices `0..20`."""
        sessions: List[int] = []
        for d in range(7):
            day_midnight = week_start + timedelta(days=d)
            for s, slot_name in enumerate(VALID_SESSION_NAMES):
                lo_h, hi_h = cfg.session_bounds[slot_name]
                l_dt = day_midnight + timedelta(hours=lo_h)
                r_dt = day_midnight + timedelta(hours=hi_h)
                if t_s < r_dt and t_e > l_dt:
                    sessions.append(3 * d + s)

        if sessions:
            return sessions, None

        # Gap Fallback: event lies strictly inside early-morning (<07:00) or lunch gap [11:30, 13:30)
        mid_dt = t_s + (t_e - t_s) / 2
        d_idx = max(0, min(6, (mid_dt.date() - week_start.date()).days))
        mid_hour = mid_dt.hour + mid_dt.minute / 60.0 + mid_dt.second / 3600.0

        morning_lo, morning_hi = cfg.session_bounds["morning"]
        afternoon_lo, _ = cfg.session_bounds["afternoon"]

        if mid_hour < morning_lo:
            return [3 * d_idx + 0], "early_morning_mapped"
        if morning_hi <= mid_hour < cfg.lunch_gap_split_hour:
            return [3 * d_idx + 0], "lunch_gap_mapped"
        if cfg.lunch_gap_split_hour <= mid_hour <= afternoon_lo:
            return [3 * d_idx + 1], "lunch_gap_mapped"

        # Nearest slot fallback if custom session bounds introduced another gap
        best_s = 0
        best_dist = float("inf")
        for s, slot_name in enumerate(VALID_SESSION_NAMES):
            lo_h, hi_h = cfg.session_bounds[slot_name]
            dist = 0.0 if lo_h <= mid_hour <= hi_h else min(abs(mid_hour - lo_h), abs(mid_hour - hi_h))
            if dist < best_dist:
                best_dist = dist
                best_s = s
        return [3 * d_idx + best_s], "gap_fallback_mapped"

    @staticmethod
    def _compute_mode_cost(
        *,
        mode: str,
        p_i: float,
        duration_min: int,
        travel_min: int,
        interest: float,
        fit: float,
        cfg: PlannerConfig,
        profile_weights: Optional[ScoringWeights],
    ) -> float:
        """Compute strictly positive `cost_i^(mode) > 0` per §3.4 (`D-P7P-11`)."""
        effort_i = max(0.0, min(1.0, (float(duration_min) + 2.0 * float(travel_min)) / cfg.effort_ref_min))
        eps = float(cfg.cost_epsilon)
        p_eff_w = max(1.0, float(p_i))

        if mode == "fast":
            w_eff, w_disfit = cfg.fast_weights
            return eps + w_eff * effort_i + w_disfit * (1.0 - fit)

        if mode == "interest":
            w_disint, w_disfit = cfg.interest_weights
            return eps + p_eff_w * (w_disint * (1.0 - interest) + w_disfit * (1.0 - fit))

        # mode == "balanced"
        w_disint, w_disfit, w_eff = cfg.balanced_weights
        if cfg.use_profile_weights_in_balanced and profile_weights is not None:
            pw_int = max(0.0, float(profile_weights.w2_interest))
            pw_fit = max(0.0, float(profile_weights.w3_fit))
            pw_sum = pw_int + pw_fit
            if pw_sum > _EPS_TOL:
                non_eff = max(0.0, 1.0 - w_eff)
                w_disint = non_eff * (pw_int / pw_sum)
                w_disfit = non_eff * (pw_fit / pw_sum)
        return eps + p_eff_w * (
            w_disint * (1.0 - interest) + w_disfit * (1.0 - fit) + w_eff * effort_i
        )

    # ------------------------------------------------------------------
    # Step 3: Rubric exclusive_with pairs & Defensive Pre-Check (§2.4)
    # ------------------------------------------------------------------

    def _build_exclusive_pairs(
        self,
        items: Sequence[_CandidateData],
    ) -> Tuple[List[Tuple[int, int]], Dict[int, Set[int]]]:
        """Build symmetric rubric `exclusive_with` conflict pairs in O(n + |pairs|)."""
        key_to_indices: Dict[str, List[int]] = {}
        excl_keys_by_idx: Dict[int, Set[str]] = {}

        for it in items:
            if not it.rubric_item_id or not it.rubric_item_key:
                continue
            key_to_indices.setdefault(it.rubric_item_key, []).append(it.idx)
            lookup = self._credit_engine.get_item_spec(it.rubric_item_id)
            if lookup is not None:
                _, spec = lookup
                excl = set(spec.get("exclusive_with") or [])
                if excl:
                    excl_keys_by_idx[it.idx] = excl

        pair_set: Set[Tuple[int, int]] = set()
        neighbors: Dict[int, Set[int]] = {it.idx: set() for it in items}

        for i, excl_keys in excl_keys_by_idx.items():
            for target_key in excl_keys:
                for k in key_to_indices.get(target_key, ()):
                    if i == k:
                        continue
                    a, b = (i, k) if i < k else (k, i)
                    if (a, b) not in pair_set:
                        pair_set.add((a, b))
                        neighbors[a].add(b)
                        neighbors[b].add(a)

        return sorted(pair_set), neighbors

    @staticmethod
    def _validate_pinned_preconditions(
        *,
        items: Sequence[_CandidateData],
        c_user: Set[int],
        c_mand: Set[int],
        max_events_k: int,
        max_budget_vnd: Optional[int],
        exclusive_pairs: Sequence[Tuple[int, int]],
        week_start: datetime,
    ) -> None:
        """Defensive Pre-Check on `C = C_user ∪ C_mand` (`D-P7P-7`).

        Checks:
        1. No two events in `C_user ∪ C_mand` occupy the same session `j`.
        2. `|C_user \\ C_mand| <= K` (`C_mand` exempt from `K`).
        3. `sum(fee for C_user \\ C_mand) <= B` (`C_mand` exempt from `B`).
        4. No pair in `C_user ∪ C_mand` violates `exclusive_with`.
        """
        violations: List[Dict[str, Any]] = []
        c_all = c_user | c_mand
        c_regular = c_user - c_mand

        # 1. Session overlap among C_user ∪ C_mand
        for j in range(21):
            occupants = sorted(i for i in c_all if j in items[i].sessions_set)
            if len(occupants) > 1:
                ev_ids = [items[i].event_id for i in occupants]
                label = _format_session_label(week_start, j)
                violations.append(
                    {
                        "code": "pinned_session_conflict",
                        "session_index": j,
                        "session_label": label,
                        "event_ids": ev_ids,
                        "message": f"Các sự kiện cố định {ev_ids} bị trùng buổi {label}.",
                    }
                )

        # 2. Count limit |C_user \ C_mand| <= K
        if len(c_regular) > max_events_k:
            ev_ids = sorted(items[i].event_id for i in c_regular)
            violations.append(
                {
                    "code": "pinned_exceeds_max_events_k",
                    "confirmed_count": len(c_regular),
                    "max_events_k": int(max_events_k),
                    "event_ids": ev_ids,
                    "message": (
                        f"Số sự kiện đã xác nhận ({len(c_regular)}) vượt hạn mức K = {max_events_k}."
                    ),
                }
            )

        # 3. Budget limit sum(fee for C_user \ C_mand) <= B
        if max_budget_vnd is not None:
            pinned_fee = sum(items[i].fee_vnd for i in c_regular)
            if pinned_fee > max_budget_vnd:
                ev_ids = sorted(items[i].event_id for i in c_regular if items[i].fee_vnd > 0)
                violations.append(
                    {
                        "code": "pinned_exceeds_budget",
                        "confirmed_fee_vnd": int(pinned_fee),
                        "max_budget_vnd": int(max_budget_vnd),
                        "event_ids": ev_ids,
                        "message": (
                            f"Tổng lệ phí sự kiện đã xác nhận ({pinned_fee:,}đ) "
                            f"vượt ngân sách tuần B = {max_budget_vnd:,}đ."
                        ),
                    }
                )

        # 4. Exclusive_with conflict inside C_user ∪ C_mand
        for a, b in exclusive_pairs:
            if a in c_all and b in c_all:
                violations.append(
                    {
                        "code": "pinned_exclusive_conflict",
                        "event_ids": [items[a].event_id, items[b].event_id],
                        "rubric_item_ids": [items[a].rubric_item_id, items[b].rubric_item_id],
                        "message": (
                            f"Hai sự kiện cố định [{items[a].event_id}, {items[b].event_id}] "
                            f"thuộc cặp loại trừ quy chế ({items[a].rubric_item_id} vs {items[b].rubric_item_id})."
                        ),
                    }
                )

        if violations:
            raise PlannerValidationError(
                "Pre-pinned events violate weekly planner preconditions: "
                + "; ".join(v["message"] for v in violations),
                violations=violations,
            )

    # ------------------------------------------------------------------
    # Step 4A: 3-Stage OR-Tools CP-SAT Solver (§3.2–§3.5)
    # ------------------------------------------------------------------

    def _build_base_cpsat_model(
        self,
        *,
        items: Sequence[_CandidateData],
        r_c_int: Dict[str, int],
        r_total_int: int,
        max_events_k: int,
        max_budget_vnd: Optional[int],
        exclusive_pairs: Sequence[Tuple[int, int]],
        forced_indices: Set[int],
        enforce_k_limit: bool,
    ) -> Tuple[Any, List[Any], Dict[str, Any], Any]:
        """Construct shared CP-SAT model `(model, x, g_vars, G_var)` for `(C1)–(C7)`."""
        assert _cp_model is not None
        n = len(items)
        model = _cp_model.CpModel()
        x = [model.NewBoolVar(f"x_{i}") for i in range(n)]

        # (C1) / (C1'): Fixed events (C in Step 1/2; C ∪ Core in Step 3)
        for i in forced_indices:
            model.Add(x[i] == 1)

        # (C2): Non-overlapping 21 HCMUS sessions (includes C_mand)
        for j in range(21):
            occupants = [x[i] for i, it in enumerate(items) if j in it.sessions_set]
            if len(occupants) > 1:
                model.Add(sum(occupants) <= 1)

        # (C3): Rubric exclusive_with constraints
        for a, b in exclusive_pairs:
            model.Add(x[a] + x[b] <= 1)

        # (C4): Exact per-group caps g_c = min(R_c, sum_{i in E_c} P_i * x_i)
        g_vars: Dict[str, Any] = {}
        for grp in POSITIVE_GROUPS:
            rc = r_c_int[grp]
            grp_indices = [i for i, it in enumerate(items) if it.group_id == grp and it.p_int > 0]
            if not grp_indices or rc <= 0:
                g_vars[grp] = model.NewIntVar(0, 0, f"g_{grp}")
                continue
            max_raw = sum(items[i].p_int for i in grp_indices)
            raw_var = model.NewIntVar(0, max_raw, f"raw_{grp}")
            model.Add(raw_var == sum(items[i].p_int * x[i] for i in grp_indices))
            g_var = model.NewIntVar(0, rc, f"g_{grp}")
            rc_const = model.NewConstant(rc)
            model.AddMinEquality(g_var, [rc_const, raw_var])
            g_vars[grp] = g_var

        # (C5): Exact total cap G = min(R_total, sum_c g_c)
        max_sum_g = sum(r_c_int[grp] for grp in POSITIVE_GROUPS)
        sum_g_var = model.NewIntVar(0, max_sum_g, "sum_g")
        model.Add(sum_g_var == sum(g_vars[grp] for grp in POSITIVE_GROUPS))
        g_total_var = model.NewIntVar(0, r_total_int, "G")
        r_tot_const = model.NewConstant(r_total_int)
        model.AddMinEquality(g_total_var, [r_tot_const, sum_g_var])

        # (C6): Max regular events K (exempts C_mand)
        if enforce_k_limit:
            regular_x = [x[i] for i, it in enumerate(items) if not it.is_mandatory_pinned]
            if regular_x:
                model.Add(sum(regular_x) <= int(max_events_k))

        # (C7): Weekly hard budget B (exempts C_mand)
        if max_budget_vnd is not None:
            budget_terms = [
                it.fee_vnd * x[i]
                for i, it in enumerate(items)
                if (not it.is_mandatory_pinned) and it.fee_vnd > 0
            ]
            if budget_terms:
                model.Add(sum(budget_terms) <= int(max_budget_vnd))

        return model, x, g_vars, g_total_var

    def _solve_cpsat(
        self,
        *,
        items: Sequence[_CandidateData],
        c_all: Set[int],
        r_by_group: Dict[str, float],
        r_total: float,
        target_points: float,
        max_events_k: int,
        max_optional_k: int,
        max_budget_vnd: Optional[int],
        exclusive_pairs: Sequence[Tuple[int, int]],
        cfg: PlannerConfig,
    ) -> Optional[_SolveOutcome]:
        """Run 3-stage CP-SAT; returns `None` to trigger Greedy Fallback if any stage times out."""
        assert _cp_model is not None
        n = len(items)
        scale_pts = int(cfg.scale_points)
        r_c_int = {grp: max(0, int(round(r_by_group[grp] * scale_pts))) for grp in POSITIVE_GROUPS}
        r_total_int = max(0, int(round(r_total * scale_pts)))
        target_int = max(0, int(round(target_points * scale_pts)))

        def _new_solver() -> Any:
            s = _cp_model.CpSolver()
            s.parameters.max_time_in_seconds = float(cfg.max_time_seconds)
            s.parameters.num_search_workers = 1
            return s

        # Zero-target shortcut (§3.3): Core = C, skip Step 1 & Step 2, proceed to Step 3
        if target_int == 0:
            core_indices = set(c_all)
            g_core_int = self._evaluate_points_int(core_indices, items, r_c_int, r_total_int)
            g_star_int = g_core_int
            is_target_feasible = True
            status_step1 = "SKIPPED_ZERO_TARGET"
            status_step2 = "TRIVIAL_PINNED_ONLY"
        else:
            # Step 1: Feasibility / Max Gain (Maximize G)
            m1, x1, _, g1 = self._build_base_cpsat_model(
                items=items,
                r_c_int=r_c_int,
                r_total_int=r_total_int,
                max_events_k=max_events_k,
                max_budget_vnd=max_budget_vnd,
                exclusive_pairs=exclusive_pairs,
                forced_indices=c_all,
                enforce_k_limit=True,
            )
            m1.Maximize(g1)
            s1 = _new_solver()
            st1 = s1.Solve(m1)
            if st1 not in (_cp_model.OPTIMAL, _cp_model.FEASIBLE):
                return None
            status_step1 = s1.StatusName(st1)
            g_star_int = int(s1.Value(g1))
            step1_sol = {i for i in range(n) if s1.Value(x1[i]) == 1}

            is_target_feasible = g_star_int >= target_int
            t_eff_int = min(target_int, g_star_int)

            # Step 2: Core Plan — ALWAYS runs for both feasible and partial_target (D-P7P-10)
            m2, x2, _, g2 = self._build_base_cpsat_model(
                items=items,
                r_c_int=r_c_int,
                r_total_int=r_total_int,
                max_events_k=max_events_k,
                max_budget_vnd=max_budget_vnd,
                exclusive_pairs=exclusive_pairs,
                forced_indices=c_all,
                enforce_k_limit=True,
            )
            # (C8): G >= T_eff
            m2.Add(g2 >= t_eff_int)
            m2.Minimize(sum(items[i].cost_int * x2[i] for i in range(n)))
            for i in range(n):
                m2.AddHint(x2[i], 1 if i in step1_sol else 0)

            s2 = _new_solver()
            st2 = s2.Solve(m2)
            if st2 not in (_cp_model.OPTIMAL, _cp_model.FEASIBLE):
                return None
            status_step2 = s2.StatusName(st2)
            core_indices = {i for i in range(n) if s2.Value(x2[i]) == 1}
            g_core_int = int(s2.Value(g2))

        # Stop after Step 2 if target is not feasible (partial_target)
        if not is_target_feasible:
            return _SolveOutcome(
                core_indices=core_indices,
                optional_indices=set(),
                is_target_feasible=False,
                max_achievable_points=g_star_int / float(scale_pts),
                solver_g_core=g_core_int / float(scale_pts),
                solver_g_total=g_core_int / float(scale_pts),
                backend="cp_sat",
                solver_status="ok",
                status_step1=status_step1,
                status_step2=status_step2,
                status_step3="SKIPPED_PARTIAL_TARGET",
            )

        # Step 3: Optional Plan (§3.5)
        if max_optional_k <= 0:
            return _SolveOutcome(
                core_indices=core_indices,
                optional_indices=set(),
                is_target_feasible=True,
                max_achievable_points=g_star_int / float(scale_pts),
                solver_g_core=g_core_int / float(scale_pts),
                solver_g_total=g_core_int / float(scale_pts),
                backend="cp_sat",
                solver_status="ok",
                status_step1=status_step1,
                status_step2=status_step2,
                status_step3="SKIPPED_ZERO_K_OPT",
            )

        core_sessions: Set[int] = set()
        for i in core_indices:
            core_sessions.update(items[i].sessions_set)
        core_budget_used = sum(
            items[i].fee_vnd for i in core_indices if not items[i].is_mandatory_pinned
        )
        non_core_candidates = [
            i
            for i in range(n)
            if i not in core_indices
            and core_sessions.isdisjoint(items[i].sessions_set)
            and (max_budget_vnd is None or core_budget_used + items[i].fee_vnd <= max_budget_vnd)
        ]

        if not non_core_candidates:
            return _SolveOutcome(
                core_indices=core_indices,
                optional_indices=set(),
                is_target_feasible=True,
                max_achievable_points=g_star_int / float(scale_pts),
                solver_g_core=g_core_int / float(scale_pts),
                solver_g_total=g_core_int / float(scale_pts),
                backend="cp_sat",
                solver_status="ok",
                status_step1=status_step1,
                status_step2=status_step2,
                status_step3="SKIPPED_NO_CANDIDATES",
            )

        # Preserve (C1) + (C1'): x_i = 1 ∀ i ∈ C ∪ Core; drop (C6), keep (C7), add (C9) <= K_opt
        forced_step3 = c_all | core_indices
        m3, x3, _, g3 = self._build_base_cpsat_model(
            items=items,
            r_c_int=r_c_int,
            r_total_int=r_total_int,
            max_events_k=max_events_k,
            max_budget_vnd=max_budget_vnd,
            exclusive_pairs=exclusive_pairs,
            forced_indices=forced_step3,
            enforce_k_limit=False,
        )
        opt_pool = [i for i in range(n) if i not in forced_step3]
        # (C9): at most K_opt additional events
        m3.Add(sum(x3[i] for i in opt_pool) <= int(max_optional_k))

        coef_g = int(
            round(cfg.scale_objective * cfg.optional_alpha_gain / (scale_pts * cfg.optional_p_ref))
        )
        net_u_int = {
            i: int(round((items[i].optional_u - cfg.optional_hurdle_theta) * cfg.scale_objective))
            for i in opt_pool
        }
        # Lexicographic secondary penalty (-1 per optional item) with M > K_opt ensures
        # strictly positive hurdle (> 0) without distorting any positive objective term.
        # Expand linearly (`int * IntVar`) dropping the constant `-lex_mult * coef_g * g_core_int`
        # so the objective expression stays flat across all OR-Tools versions.
        lex_mult = max(10, int(max_optional_k) + 2)
        obj_terms = [lex_mult * coef_g * g3]
        for i in opt_pool:
            coeff = lex_mult * net_u_int[i] - 1
            if coeff != 0:
                obj_terms.append(coeff * x3[i])
        m3.Maximize(sum(obj_terms))

        for i in range(n):
            m3.AddHint(x3[i], 1 if i in forced_step3 else 0)

        s3 = _new_solver()
        st3 = s3.Solve(m3)
        if st3 not in (_cp_model.OPTIMAL, _cp_model.FEASIBLE):
            return None
        status_step3 = s3.StatusName(st3)
        optional_indices = {i for i in opt_pool if s3.Value(x3[i]) == 1}
        g_total_int = int(s3.Value(g3))

        return _SolveOutcome(
            core_indices=core_indices,
            optional_indices=optional_indices,
            is_target_feasible=True,
            max_achievable_points=g_star_int / float(scale_pts),
            solver_g_core=g_core_int / float(scale_pts),
            solver_g_total=g_total_int / float(scale_pts),
            backend="cp_sat",
            solver_status="ok",
            status_step1=status_step1,
            status_step2=status_step2,
            status_step3=status_step3,
        )

    @staticmethod
    def _evaluate_points_int(
        indices: Set[int],
        items: Sequence[_CandidateData],
        r_c_int: Dict[str, int],
        r_total_int: int,
    ) -> int:
        raw = {grp: 0 for grp in POSITIVE_GROUPS}
        for i in indices:
            it = items[i]
            if it.group_id in raw and it.p_int > 0:
                raw[it.group_id] += it.p_int
        sum_g = sum(min(r_c_int[grp], raw[grp]) for grp in POSITIVE_GROUPS)
        return min(r_total_int, sum_g)

    # ------------------------------------------------------------------
    # Step 4B: Deterministic 2-Strategy Greedy Fallback (§4)
    # ------------------------------------------------------------------

    def _solve_greedy_fallback(
        self,
        *,
        items: Sequence[_CandidateData],
        c_all: Set[int],
        r_by_group: Dict[str, float],
        r_total: float,
        target_points: float,
        max_events_k: int,
        max_optional_k: int,
        max_budget_vnd: Optional[int],
        exclusive_neighbors: Dict[int, Set[int]],
        cfg: PlannerConfig,
        solver_status: str,
    ) -> _SolveOutcome:
        """Deterministic 2-strategy Greedy Fallback (Strategy A `Δg/cost` + Strategy B Max-Gain)."""
        n = len(items)
        scale_pts = int(cfg.scale_points)
        target_int = max(0, int(round(target_points * scale_pts)))

        def _init_state(seed: Set[int]) -> Tuple[Set[int], Set[int], int, int, Dict[str, float], float, float]:
            sel = set(seed)
            used_sess: Set[int] = set()
            reg_cnt = 0
            used_bud = 0
            raw_grp = {grp: 0.0 for grp in POSITIVE_GROUPS}
            for i in sel:
                it = items[i]
                used_sess.update(it.sessions_set)
                if not it.is_mandatory_pinned:
                    reg_cnt += 1
                    used_bud += it.fee_vnd
                if it.group_id in raw_grp and it.p_i > 0.0:
                    raw_grp[it.group_id] += it.p_i
            g_grp = {grp: min(r_by_group[grp], raw_grp[grp]) for grp in POSITIVE_GROUPS}
            g_tot = min(r_total, sum(g_grp.values()))
            rem_grp = {grp: max(0.0, r_by_group[grp] - g_grp[grp]) for grp in POSITIVE_GROUPS}
            rem_tot = max(0.0, r_total - g_tot)
            return sel, used_sess, reg_cnt, used_bud, rem_grp, rem_tot, g_tot

        def _delta_g(i: int, rem_grp: Dict[str, float], rem_tot: float) -> float:
            it = items[i]
            if it.group_id not in rem_grp or it.p_i <= 0.0 or rem_tot <= _EPS_TOL:
                return 0.0
            return min(rem_tot, rem_grp[it.group_id], it.p_i)

        def _run_core_strategy(strategy: str, stop_at_target: bool) -> Tuple[Set[int], float, float]:
            sel, used_sess, reg_cnt, used_bud, rem_grp, rem_tot, g_tot = _init_state(c_all)
            while reg_cnt < max_events_k:
                if stop_at_target and int(round(g_tot * scale_pts)) >= target_int:
                    break
                best_i: Optional[int] = None
                best_key: Optional[Tuple[Any, ...]] = None
                best_dg = 0.0
                for i in range(n):
                    if i in sel:
                        continue
                    it = items[i]
                    if not used_sess.isdisjoint(it.sessions_set):
                        continue
                    if max_budget_vnd is not None and (not it.is_mandatory_pinned):
                        if used_bud + it.fee_vnd > max_budget_vnd:
                            continue
                    if not sel.isdisjoint(exclusive_neighbors[i]):
                        continue
                    dg = _delta_g(i, rem_grp, rem_tot)
                    if dg <= _EPS_TOL:
                        continue
                    if strategy == "ratio":
                        cand_key: Tuple[Any, ...] = (
                            -(dg / it.mode_cost),
                            -it.urgency,
                            it.event_id,
                        )
                    else:  # "max_gain"
                        cand_key = (
                            -dg,
                            it.mode_cost,
                            -it.urgency,
                            it.event_id,
                        )
                    if best_key is None or cand_key < best_key:
                        best_key = cand_key
                        best_i = i
                        best_dg = dg

                if best_i is None:
                    break
                chosen = items[best_i]
                sel.add(best_i)
                used_sess.update(chosen.sessions_set)
                if not chosen.is_mandatory_pinned:
                    reg_cnt += 1
                    used_bud += chosen.fee_vnd
                if chosen.group_id in rem_grp and best_dg > 0.0:
                    rem_grp[chosen.group_id] = max(0.0, rem_grp[chosen.group_id] - best_dg)
                    rem_tot = max(0.0, rem_tot - best_dg)
                    g_tot = min(r_total, g_tot + best_dg)

            total_cost = sum(items[i].mode_cost for i in sel)
            return sel, g_tot, total_cost

        # Zero-target shortcut (§3.3)
        if target_int == 0:
            sel_init, _, _, _, _, _, g_core = _init_state(c_all)
            core_indices = sel_init
            is_target_feasible = True
            max_achievable = g_core
            status_step1 = "SKIPPED_ZERO_TARGET"
            status_step2 = "TRIVIAL_PINNED_ONLY"
        else:
            # Strategy A: Mode efficiency Δg / cost_i^(mode)
            sel_a, g_a, cost_a = _run_core_strategy("ratio", stop_at_target=True)
            a_hits = int(round(g_a * scale_pts)) >= target_int

            if a_hits:
                core_indices = sel_a
                g_core = g_a
                is_target_feasible = True
                # Estimate unconstrained max achievable points for reporting
                _, g_max_est, _ = _run_core_strategy("max_gain", stop_at_target=False)
                max_achievable = max(g_core, g_max_est)
                status_step1 = "GREEDY_MAX_GAIN"
                status_step2 = "GREEDY_STRATEGY_A"
            else:
                # Strategy B: Max-Gain Greedy (when Strategy A misses Target)
                sel_b, g_b, cost_b = _run_core_strategy("max_gain", stop_at_target=True)
                b_hits = int(round(g_b * scale_pts)) >= target_int

                if b_hits:
                    core_indices = sel_b
                    g_core = g_b
                    is_target_feasible = True
                    _, g_max_est, _ = _run_core_strategy("max_gain", stop_at_target=False)
                    max_achievable = max(g_core, g_max_est)
                    status_step1 = "GREEDY_MAX_GAIN"
                    status_step2 = "GREEDY_STRATEGY_B"
                else:
                    # Neither reached Target -> pick higher G, tie-break lower total mode_cost
                    if g_b > g_a + _EPS_TOL or (
                        abs(g_b - g_a) <= _EPS_TOL and cost_b < cost_a - _EPS_TOL
                    ):
                        core_indices = sel_b
                        g_core = g_b
                        status_step2 = "GREEDY_STRATEGY_B_PARTIAL"
                    else:
                        core_indices = sel_a
                        g_core = g_a
                        status_step2 = "GREEDY_STRATEGY_A_PARTIAL"
                    is_target_feasible = False
                    max_achievable = max(g_a, g_b)
                    status_step1 = "GREEDY_MAX_GAIN"

        if not is_target_feasible:
            return _SolveOutcome(
                core_indices=core_indices,
                optional_indices=set(),
                is_target_feasible=False,
                max_achievable_points=max_achievable,
                solver_g_core=g_core,
                solver_g_total=g_core,
                backend="greedy_fallback",
                solver_status=solver_status,
                status_step1=status_step1,
                status_step2=status_step2,
                status_step3="SKIPPED_PARTIAL_TARGET",
            )

        # Step 3: Optional Greedy with hurdle theta (§4 step 3)
        optional_indices: Set[int] = set()
        sel, used_sess, _, used_bud, rem_grp, rem_tot, g_tot = _init_state(core_indices)

        if max_optional_k <= 0:
            status_step3 = "SKIPPED_ZERO_K_OPT"
        else:
            for _ in range(max_optional_k):
                best_i: Optional[int] = None
                best_net = 0.0
                best_dg = 0.0
                best_key: Optional[Tuple[Any, ...]] = None

                for i in range(n):
                    if i in sel:
                        continue
                    it = items[i]
                    if not used_sess.isdisjoint(it.sessions_set):
                        continue
                    if max_budget_vnd is not None and (not it.is_mandatory_pinned):
                        if used_bud + it.fee_vnd > max_budget_vnd:
                            continue
                    if not sel.isdisjoint(exclusive_neighbors[i]):
                        continue

                    dg = _delta_g(i, rem_grp, rem_tot)
                    net_opt = (
                        cfg.optional_alpha_gain * (dg / cfg.optional_p_ref)
                        + (it.optional_u - cfg.optional_hurdle_theta)
                    )
                    cand_key = (-net_opt, -it.urgency, it.event_id)
                    if best_key is None or cand_key < best_key:
                        best_key = cand_key
                        best_i = i
                        best_net = net_opt
                        best_dg = dg

                if best_i is None or best_net <= _EPS_TOL:
                    break

                chosen = items[best_i]
                optional_indices.add(best_i)
                sel.add(best_i)
                used_sess.update(chosen.sessions_set)
                if not chosen.is_mandatory_pinned:
                    used_bud += chosen.fee_vnd
                if chosen.group_id in rem_grp and best_dg > 0.0:
                    rem_grp[chosen.group_id] = max(0.0, rem_grp[chosen.group_id] - best_dg)
                    rem_tot = max(0.0, rem_tot - best_dg)
                    g_tot = min(r_total, g_tot + best_dg)

            status_step3 = "GREEDY_OPTIONAL"

        return _SolveOutcome(
            core_indices=core_indices,
            optional_indices=optional_indices,
            is_target_feasible=True,
            max_achievable_points=max_achievable,
            solver_g_core=g_core,
            solver_g_total=g_tot,
            backend="greedy_fallback",
            solver_status=solver_status,
            status_step1=status_step1,
            status_step2=status_step2,
            status_step3=status_step3,
        )

    # ------------------------------------------------------------------
    # Step 5: Deterministic Sorting & Sequential Marginal Points (D-P7P-15)
    # ------------------------------------------------------------------

    @staticmethod
    def _build_sorted_planned_items(
        *,
        items: Sequence[_CandidateData],
        core_indices: Set[int],
        optional_indices: Set[int],
        r_by_group: Dict[str, float],
        r_total: float,
        cfg: PlannerConfig,
    ) -> Tuple[List[PlannedEventItem], List[PlannedEventItem]]:
        def _core_tier(it: _CandidateData) -> str:
            if it.is_mandatory_pinned:
                return "mandatory"
            if it.is_user_confirmed:
                return "pinned"
            return "core"

        def _make_item(
            it: _CandidateData,
            tier: str,
            marginal_pts: float,
            opt_net_u: Optional[float],
        ) -> PlannedEventItem:
            ev = it.scored.candidate.event
            return PlannedEventItem(
                event_id=it.event_id,
                title=it.title,
                tier=tier,
                rubric_item_id=it.rubric_item_id,
                parent_group_id=it.group_id,
                expected_points=round(it.p_i, 4),
                marginal_effective_points=round(marginal_pts, 4),
                fee_vnd=it.fee_vnd,
                fee_unknown=it.fee_unknown,
                online_mode=it.online_mode,
                display_track=it.display_track,
                is_online_flexible=it.is_online_flexible,
                is_long_campaign=it.is_long_campaign,
                start_datetime=ev.start_datetime,
                end_datetime=ev.end_datetime,
                duration_min=it.duration_min,
                estimated_travel_min=it.estimated_travel_min,
                sessions=list(it.sessions),
                session_labels=list(it.session_labels),
                interest=it.interest,
                fit=it.fit,
                urgency=it.urgency,
                mode_cost=it.mode_cost,
                optional_net_utility=round(opt_net_u, 6) if opt_net_u is not None else None,
                warnings=list(it.warnings),
            )

        # Sort core_events: (tier_rank: mandatory->pinned->core, start_sort_key [flexible last], event_id)
        sorted_core_idxs = sorted(
            core_indices,
            key=lambda i: (
                _TIER_SORT_RANK[_core_tier(items[i])],
                items[i].start_sort_key,
                items[i].event_id,
            ),
        )

        rem_grp = dict(r_by_group)
        rem_tot = float(r_total)

        core_events: List[PlannedEventItem] = []
        for i in sorted_core_idxs:
            it = items[i]
            if it.group_id in rem_grp and it.p_i > 0.0 and rem_tot > _EPS_TOL:
                dg = min(rem_tot, rem_grp[it.group_id], it.p_i)
                rem_grp[it.group_id] = max(0.0, rem_grp[it.group_id] - dg)
                rem_tot = max(0.0, rem_tot - dg)
            else:
                dg = 0.0
            core_events.append(_make_item(it, _core_tier(it), dg, None))

        # Sort optional_events sequentially by (-optional_net_utility, start_sort_key, event_id)
        # Because rem_grp and rem_tot decrease monotonically, picking the highest current
        # optional_net_utility at each step guarantees non-increasing optional_net_utility
        # AND exact consistency between marginal_effective_points and optional_net_utility.
        remaining_opt = set(optional_indices)
        optional_events: List[PlannedEventItem] = []

        while remaining_opt:
            best_i: Optional[int] = None
            best_key: Optional[Tuple[Any, ...]] = None
            best_dg = 0.0
            best_net = 0.0

            for i in remaining_opt:
                it = items[i]
                if it.group_id in rem_grp and it.p_i > 0.0 and rem_tot > _EPS_TOL:
                    dg = min(rem_tot, rem_grp[it.group_id], it.p_i)
                else:
                    dg = 0.0
                net_u = (
                    cfg.optional_alpha_gain * (dg / cfg.optional_p_ref)
                    + (it.optional_u - cfg.optional_hurdle_theta)
                )
                cand_key = (-round(net_u, 9), it.start_sort_key, it.event_id)
                if best_key is None or cand_key < best_key:
                    best_key = cand_key
                    best_i = i
                    best_dg = dg
                    best_net = net_u

            assert best_i is not None
            remaining_opt.remove(best_i)
            chosen = items[best_i]
            if chosen.group_id in rem_grp and best_dg > 0.0:
                rem_grp[chosen.group_id] = max(0.0, rem_grp[chosen.group_id] - best_dg)
                rem_tot = max(0.0, rem_tot - best_dg)
            optional_events.append(_make_item(chosen, "optional", best_dg, best_net))

        return core_events, optional_events

    # ------------------------------------------------------------------
    # Step 6: Module 6 Post-Verification & PlanMetrics (§3.6)
    # ------------------------------------------------------------------

    def _compute_metrics(
        self,
        *,
        selected_items: Sequence[PlannedEventItem],
        shortfall: GroupShortfall,
        r_by_group: Dict[str, float],
        r_total: float,
        max_budget_vnd: Optional[int],
    ) -> PlanMetrics:
        """Compute `PlanMetrics` verified directly through `RubricCreditEngine.evaluate_ledger`."""
        engine = self._credit_engine
        curr_by_group: Dict[str, float] = {}
        for grp in POSITIVE_GROUPS:
            cap_c = float(engine.group_caps[grp])
            if grp in shortfall.current_by_group:
                curr_by_group[grp] = min(cap_c, max(0.0, float(shortfall.current_by_group[grp])))
            else:
                curr_by_group[grp] = max(0.0, cap_c - r_by_group[grp])

        # Build baseline & post-plan UserLedgers for Module 6 verification
        base_entries: List[LedgerEntry] = [
            LedgerEntry(
                rubric_item_id=_SYNTHETIC_GROUP_REF[grp],
                points=curr_by_group[grp],
                source="planner_baseline",
            )
            for grp in POSITIVE_GROUPS
            if curr_by_group[grp] > 0.0
        ]
        added_entries: List[LedgerEntry] = [
            LedgerEntry(
                rubric_item_id=_SYNTHETIC_GROUP_REF[item.parent_group_id],
                points=float(item.expected_points),
                source="planner_selected",
            )
            for item in selected_items
            if item.parent_group_id in _SYNTHETIC_GROUP_REF and item.expected_points > 0.0
        ]

        eval_before = engine.evaluate_ledger(
            UserLedger(entries=base_entries, use_default_compliance_baseline=False)
        )
        eval_after = engine.evaluate_ledger(
            UserLedger(
                entries=[*base_entries, *added_entries],
                use_default_compliance_baseline=False,
            )
        )

        points_gained_by_group: Dict[str, float] = {}
        projected_by_group: Dict[str, float] = {}
        raw_added_by_group: Dict[str, float] = {grp: 0.0 for grp in POSITIVE_GROUPS}
        for item in selected_items:
            if item.parent_group_id in raw_added_by_group and item.expected_points > 0.0:
                raw_added_by_group[item.parent_group_id] += float(item.expected_points)

        for grp in POSITIVE_GROUPS:
            cap_c = float(engine.group_caps[grp])
            raw_curr = max(0.0, float(shortfall.current_by_group.get(grp, curr_by_group[grp])))
            if raw_curr + float(r_by_group[grp]) > cap_c + _EPS_TOL:
                g_c = min(r_by_group[grp], raw_added_by_group[grp])
                base_c = raw_curr
            else:
                m6_delta = max(
                    0.0,
                    float(eval_after.capped_by_group[grp]) - float(eval_before.capped_by_group[grp]),
                )
                g_c = min(r_by_group[grp], m6_delta)
                base_c = curr_by_group[grp]
            points_gained_by_group[grp] = round(g_c, 4)
            projected_by_group[grp] = round(base_c + g_c, 4)

        total_gained = min(r_total, sum(points_gained_by_group.values()))
        projected_total = min(float(engine.total_max), float(shortfall.current_total) + total_gained)

        event_count = len(selected_items)
        online_count = sum(
            1
            for item in selected_items
            if (item.online_mode or "").strip().lower() == "online"
        )
        offline_count = event_count - online_count
        used_sessions: Set[int] = set()
        for item in selected_items:
            used_sessions.update(item.sessions)

        total_fee_vnd = sum(int(item.fee_vnd) for item in selected_items)
        counted_fee_vnd = sum(
            int(item.fee_vnd) for item in selected_items if item.tier != "mandatory"
        )
        remaining_budget = (
            int(max_budget_vnd) - counted_fee_vnd if max_budget_vnd is not None else None
        )

        total_duration_min = sum(int(item.duration_min) for item in selected_items)
        total_travel_min = sum(int(item.estimated_travel_min) for item in selected_items)
        avg_interest = (
            sum(float(item.interest) for item in selected_items) / event_count
            if event_count > 0
            else 0.0
        )
        avg_fit = (
            sum(float(item.fit) for item in selected_items) / event_count
            if event_count > 0
            else 0.0
        )

        return PlanMetrics(
            event_count=event_count,
            online_count=online_count,
            offline_count=offline_count,
            sessions_used_count=len(used_sessions),
            total_points_gained=round(total_gained, 4),
            points_gained_by_group=points_gained_by_group,
            projected_by_group=projected_by_group,
            projected_total_score=round(projected_total, 4),
            total_fee_vnd=total_fee_vnd,
            remaining_budget_vnd=remaining_budget,
            total_duration_min=total_duration_min,
            total_travel_min=total_travel_min,
            avg_interest=round(avg_interest, 6),
            avg_fit=round(avg_fit, 6),
        )
