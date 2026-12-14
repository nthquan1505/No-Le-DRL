"""P6 Multi-Criteria Event Scoring (`src/recommendation/scoring.py`).

Implements Decision D-5 and the approved v2.0 scoring design (`docs/module3_p4_p5_p6_design.md`):
    Score(u, e) = w1 * Gain + w2 * Interest + w3 * Fit + w4 * Urgency + Penalty

Component definitions:
- Gain     in [0, 1] : Derived strictly from Module 6 (`effective_points`, `target_gap_by_group`, `source`).
- Interest in [0, 1] : Clipped Min-Max of E5 cosine similarity scaled using empirical `[c_min, c_max]`
                       computed by scanning the full reference sample embeddings (`sample_embeddings.npy`).
- Fit      in [0, 1] : Supplied by Module 4 `compute_fit(...)` (travel, slack, pref_hours, exam_week).
- Urgency  in [0, 1] : Time-only exponential decay `exp(-days_to_deadline / tau)` (scarcity omitted).
- Penalty  >= 0      : Pure mandatory-activity intervention boost (`> 0` for high-mandatory events like
                       6.4 Tuần Sinh hoạt Công dân to avoid DRL penalty; `0.0` for regular events).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from src.credit_calculation.interface import CreditCalculatorProtocol
from src.recommendation.config import load_recommendation_config
from src.schedule import FitAssessment as Module4FitAssessment, ScheduleEngine
from src.recommendation.demo_module4 import DemoFitAssessment, DemoScheduleProvider
from src.recommendation.demo_profile import DemoUserProfile
from src.recommendation.filter import EligibleCandidate, parse_reference_now
from src.recommendation.schedule_adapter import FitAssessment, ScheduleProvider
from src.schemas import CreditEstimate, EventNormalized, GroupShortfall, ScoredEvent, ScoringWeights
from src.credit_calculation.credit_calculator import (
    CreditCalculator,
    CreditEstimate as CalculatorCreditEstimate,
    MandatoryPenaltyInfo,
)

DEFAULT_TZ = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class InterestCalibrationRange:
    """Empirical `[c_min, c_max]` range used for E5 Clipped Min-Max Interest scaling."""

    c_min: float
    c_max: float
    mode: str
    sample_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "c_min": round(self.c_min, 6),
            "c_max": round(self.c_max, 6),
            "mode": self.mode,
            "sample_count": int(self.sample_count),
        }


SCORE_TRACE_CRITERIA: Tuple[str, ...] = ("gain", "interest", "fit", "urgency")
_CRITERION_WEIGHT_KEY: Dict[str, str] = {
    "gain": "w1_gain",
    "interest": "w2_interest",
    "fit": "w3_fit",
    "urgency": "w4_urgency",
}


@dataclass
class ScoreTrace:
    """Normalized P6 scoring trace consumed by P8 EXPLAIN v3.1 (pool-aware levels & C4 evidence)."""

    raw: Dict[str, float]
    weights: Dict[str, float]
    contrib: Dict[str, float]
    share: Dict[str, float]
    prio_rank: Dict[str, int]
    is_high_priority: Dict[str, bool]
    level: Dict[str, str]
    pct: Dict[str, Optional[float]]
    is_missing_default: Dict[str, bool]
    evidence: Dict[str, Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        ev_copy: Dict[str, Dict[str, Any]] = {}
        for section, payload in self.evidence.items():
            if section == "interest" and isinstance(payload, dict):
                sc_raw = payload.get("source_cosines") or {}
                ev_copy[section] = {
                    **payload,
                    "cos_raw": (
                        round(float(payload["cos_raw"]), 6)
                        if payload.get("cos_raw") is not None
                        else None
                    ),
                    "source_cosines": {
                        k: (round(float(v), 6) if v is not None else None)
                        for k, v in sc_raw.items()
                    },
                    "similar_event_cos": (
                        round(float(payload["similar_event_cos"]), 6)
                        if payload.get("similar_event_cos") is not None
                        else None
                    ),
                }
            elif section == "urgency" and isinstance(payload, dict):
                ev_copy[section] = {
                    **payload,
                    "days_to_deadline": (
                        round(float(payload["days_to_deadline"]), 3)
                        if payload.get("days_to_deadline") is not None
                        else None
                    ),
                }
            else:
                ev_copy[section] = dict(payload)

        return {
            "raw": {k: round(float(v), 6) for k, v in self.raw.items()},
            "weights": {k: round(float(v), 6) for k, v in self.weights.items()},
            "contrib": {k: round(float(v), 6) for k, v in self.contrib.items()},
            "share": {k: round(float(v), 6) for k, v in self.share.items()},
            "prio_rank": {k: int(v) for k, v in self.prio_rank.items()},
            "is_high_priority": {k: bool(v) for k, v in self.is_high_priority.items()},
            "level": {k: str(v) for k, v in self.level.items()},
            "pct": {
                k: (round(float(v), 6) if v is not None else None)
                for k, v in self.pct.items()
            },
            "is_missing_default": {k: bool(v) for k, v in self.is_missing_default.items()},
            "evidence": ev_copy,
        }


@dataclass
class ScoredCandidate:
    """Rich scored candidate produced by P6 (wraps `ScoredEvent` with full explainability details)."""

    scored_event: ScoredEvent
    candidate: EligibleCandidate
    fit_assessment: Union[FitAssessment, Module4FitAssessment]
    interest_cos_raw: Optional[float]
    days_to_deadline: Optional[float]
    gain_details: Dict[str, Any] = field(default_factory=dict)
    penalty_details: Dict[str, Any] = field(default_factory=dict)
    reasoning: Dict[str, Any] = field(default_factory=dict)
    score_trace: Optional[ScoreTrace] = None

    def to_dict(self) -> Dict[str, Any]:
        ev = self.candidate.event
        se = self.scored_event
        ce = self.candidate.credit_estimate
        mi = self.candidate.mandatory_info
        if isinstance(self.fit_assessment, Module4FitAssessment):
            fit_dict = asdict(self.fit_assessment)
            fit_dict["flexible_overlaps"] = list(fit_dict.get("flexible_overlaps") or [])
        elif isinstance(self.fit_assessment, DemoFitAssessment):
            fit_dict = self.fit_assessment.to_dict()
        else:
            fit_dict = {
                "fit_score": self.fit_assessment.fit_score,
                "has_conflict": self.fit_assessment.has_conflict,
                "in_exam_week": self.fit_assessment.in_exam_week,
                "estimated_travel_min": self.fit_assessment.estimated_travel_min,
                "nearest_slack_min": getattr(self.fit_assessment, "nearest_slack_min", None),
                "conflict_detail": self.fit_assessment.conflict_detail,
                "sub_scores": dict(getattr(self.fit_assessment, "sub_scores", None) or {}),
                "reasons": list(self.fit_assessment.reasons),
            }
        result: Dict[str, Any] = {
            "event_id": ev.event_id,
            "title": ev.title,
            "description": ev.description,
            "organizer": ev.organizer,
            "start_datetime": ev.start_datetime,
            "end_datetime": ev.end_datetime,
            "reg_end_datetime": ev.reg_end_datetime,
            "effective_deadline": (
                self.candidate.effective_deadline.isoformat()
                if self.candidate.effective_deadline is not None
                else None
            ),
            "online_mode": ev.online_mode,
            "location": ev.location,
            "fee_vnd": ev.fee_vnd,
            "fee_raw": ev.fee_raw,
            "registration_url": ev.registration_url,
            "source_url": ev.source_url,
            "rubric_item_id": se.rubric_item_id,
            "parent_group_id": se.parent_group_id,
            "criterion_name": self.candidate.classification.get("predicted_criterion_name") or "",
            "is_mandatory": mi.is_mandatory,
            "mandatory_info": mi.to_dict(),
            "score_total": se.score_total,
            "components": {
                "gain": se.gain,
                "interest": se.interest,
                "fit": se.fit,
                "urgency": se.urgency,
                "penalty": se.penalty,
            },
            "weighted_contributions": {
                "gain": round(se.weights.w1_gain * se.gain, 6),
                "interest": round(se.weights.w2_interest * se.interest, 6),
                "fit": round(se.weights.w3_fit * se.fit, 6),
                "urgency": round(se.weights.w4_urgency * se.urgency, 6),
                "penalty": round(se.penalty, 6),
            },
            "weights": se.weights.to_dict(),
            "credit_estimate": ce.to_dict(),
            "gain_details": dict(self.gain_details),
            "interest_cos_raw": (
                round(self.interest_cos_raw, 6) if self.interest_cos_raw is not None else None
            ),
            "rec_embedding_text": (ev.metadata or {}).get("rec_embedding_text"),
            "fit_assessment": fit_dict,
            "days_to_deadline": (
                round(self.days_to_deadline, 3) if self.days_to_deadline is not None else None
            ),
            "penalty_details": dict(self.penalty_details),
            "reasoning": dict(self.reasoning),
        }
        if self.score_trace is not None:
            result["score_trace"] = self.score_trace.to_dict()
            matched_chips = (self.score_trace.evidence.get("interest") or {}).get("matched_chips") or []
            result["matched_profile_tags"] = [dict(m) for m in matched_chips]
        else:
            result["matched_profile_tags"] = []
        return result


def _normalize_np_vec(vec: Optional[Sequence[float]]) -> Optional[np.ndarray]:
    if vec is None:
        return None
    arr = np.asarray(vec, dtype=np.float32)
    if arr.ndim != 1 or arr.shape[0] == 0:
        return None
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        return None
    return arr / norm


def _collect_declared_prototype_matrix(
    interest_chips: Sequence[str],
    chip_vec_cache: Optional[Dict[str, Sequence[float]]],
    u_free_text: Optional[Sequence[float]],
    aliases_cfg: Optional[Dict[str, Any]] = None,
) -> Optional[np.ndarray]:
    """Collect unit prototype vectors for active declared topic chips + optional free_text."""
    if not chip_vec_cache and u_free_text is None:
        return None
    protos: List[np.ndarray] = []
    cache = chip_vec_cache or {}
    aliases = aliases_cfg or {}
    seen_keys = set()
    for raw_cid in interest_chips:
        cid = str(raw_cid or "").strip()
        if not cid or cid in seen_keys:
            continue
        seen_keys.add(cid)
        vec = cache.get(cid)
        if vec is None:
            canon = aliases.get(cid) or aliases.get(cid.lower())
            if canon:
                vec = cache.get(str(canon))
        arr = _normalize_np_vec(vec)
        if arr is not None:
            protos.append(arr)
    ft_arr = _normalize_np_vec(u_free_text)
    if ft_arr is not None:
        protos.append(ft_arr)
    if len(protos) < 2:
        return None
    return np.vstack(protos)


def _compute_multi_prototype_similarity(
    event_vec: Optional[Sequence[float]],
    *,
    user_vec: Optional[Sequence[float]],
    proto_matrix: Optional[np.ndarray],
    u_declared: Optional[Sequence[float]],
    u_learned: Optional[Sequence[float]],
    blend_beta: float,
    max_weight: float,
) -> Optional[float]:
    """Compute Multi-Prototype Max-Sim (`max_w * max_k cos(v_k, e) + (1 - max_w) * cos(u_declared, e)`)."""
    ev_arr = _normalize_np_vec(event_vec)
    if ev_arr is None:
        return None
    if proto_matrix is None or proto_matrix.shape[0] < 2:
        u_arr = _normalize_np_vec(user_vec)
        if u_arr is None:
            return None
        return float(np.dot(u_arr, ev_arr))

    sims_p = proto_matrix @ ev_arr
    sim_max = float(np.max(sims_p))
    u_decl_arr = _normalize_np_vec(u_declared) if u_declared is not None else _normalize_np_vec(user_vec)
    sim_cent = float(np.dot(u_decl_arr, ev_arr)) if u_decl_arr is not None else sim_max
    mw = max(0.0, min(1.0, float(max_weight)))
    sim_declared = mw * sim_max + (1.0 - mw) * sim_cent

    u_learn_arr = _normalize_np_vec(u_learned)
    if u_learn_arr is not None:
        beta = max(0.0, min(1.0, float(blend_beta)))
        return beta * sim_declared + (1.0 - beta) * float(np.dot(u_learn_arr, ev_arr))
    return sim_declared


def compute_interest_calibration_range(
    user_vec: Optional[Sequence[float]],
    sample_embeddings: Optional[np.ndarray],
    *,
    mode: str = "per_user_samples_minmax",
    fixed_c_min: float = 0.72,
    fixed_c_max: float = 0.90,
    proto_matrix: Optional[np.ndarray] = None,
    u_declared: Optional[Sequence[float]] = None,
    u_learned: Optional[Sequence[float]] = None,
    blend_beta: float = 0.70,
    max_weight: float = 0.70,
) -> InterestCalibrationRange:
    """Scan all reference sample embeddings to determine empirical `[c_min, c_max]`."""
    has_multi = proto_matrix is not None and proto_matrix.shape[0] >= 2
    if mode == "fixed" or (user_vec is None and not has_multi) or sample_embeddings is None or sample_embeddings.size == 0:
        c_lo = float(fixed_c_min)
        c_hi = float(fixed_c_max)
        if c_hi <= c_lo:
            c_lo, c_hi = 0.72, 0.90
        return InterestCalibrationRange(
            c_min=c_lo,
            c_max=c_hi,
            mode="fixed" if mode == "fixed" else "fixed_fallback",
            sample_count=int(sample_embeddings.shape[0]) if sample_embeddings is not None else 0,
        )

    if has_multi and proto_matrix is not None:
        sims_p = sample_embeddings @ proto_matrix.T
        sims_max = np.max(sims_p, axis=1)
        u_decl_arr = _normalize_np_vec(u_declared) if u_declared is not None else _normalize_np_vec(user_vec)
        sims_cent = (sample_embeddings @ u_decl_arr) if u_decl_arr is not None else sims_max
        mw = max(0.0, min(1.0, float(max_weight)))
        sims_decl = mw * sims_max + (1.0 - mw) * sims_cent
        u_learn_arr = _normalize_np_vec(u_learned)
        if u_learn_arr is not None:
            beta = max(0.0, min(1.0, float(blend_beta)))
            sims = beta * sims_decl + (1.0 - beta) * (sample_embeddings @ u_learn_arr)
        else:
            sims = sims_decl
    else:
        u = np.asarray(user_vec, dtype=np.float32)
        u_norm = float(np.linalg.norm(u))
        if u_norm <= 1e-12:
            return InterestCalibrationRange(
                c_min=float(fixed_c_min),
                c_max=float(fixed_c_max),
                mode="fixed_fallback",
                sample_count=int(sample_embeddings.shape[0]),
            )
        u = u / u_norm
        sims = sample_embeddings @ u

    if mode == "per_user_samples_p1_p99":
        c_lo = float(np.percentile(sims, 1))
        c_hi = float(np.percentile(sims, 99))
    else:
        c_lo = float(np.min(sims))
        c_hi = float(np.max(sims))

    if c_hi - c_lo < 1e-6:
        c_lo, c_hi = float(fixed_c_min), float(fixed_c_max)

    return InterestCalibrationRange(
        c_min=c_lo,
        c_max=c_hi,
        mode=mode,
        sample_count=int(sample_embeddings.shape[0]),
    )


def scale_interest_clipped_minmax(
    cos_sim: float,
    cal_range: InterestCalibrationRange,
) -> float:
    """Clipped Min-Max scaling: `clip((cos - c_min) / (c_max - c_min), 0, 1)`."""
    denom = cal_range.c_max - cal_range.c_min
    if denom <= 1e-9:
        return 0.5
    scaled = (float(cos_sim) - cal_range.c_min) / denom
    return round(max(0.0, min(1.0, scaled)), 6)


def _cosine_similarity(
    vec_a: Optional[Sequence[float]],
    vec_b: Optional[Sequence[float]],
) -> Optional[float]:
    """Compute cosine similarity between two non-zero vectors, returning None if invalid."""
    if vec_a is None or vec_b is None:
        return None
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.ndim != 1 or b.ndim != 1 or a.shape[0] == 0 or a.shape[0] != b.shape[0]:
        return None
    a_n = float(np.linalg.norm(a))
    b_n = float(np.linalg.norm(b))
    if a_n <= 1e-12 or b_n <= 1e-12:
        return None
    return float(np.dot(a, b) / (a_n * b_n))


def _truncate_title(title: str, max_chars: int = 60) -> str:
    """Truncate event title to at most `max_chars` characters, appending `'…'` when truncated."""
    cleaned = str(title or "").strip()
    if max_chars <= 0:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars == 1:
        return "…"
    return cleaned[: max_chars - 1].rstrip() + "…"


def _resolve_event_lookup(
    event_lookup: Optional[Any],
    scored_candidates: Sequence[ScoredCandidate],
) -> Dict[str, Tuple[str, Optional[Sequence[float]]]]:
    """Normalize `event_lookup` into `event_id -> (title, event_vec)` mapping."""
    resolved: Dict[str, Tuple[str, Optional[Sequence[float]]]] = {}
    for sc in scored_candidates:
        ev = sc.candidate.event
        resolved[str(ev.event_id)] = (str(ev.title or ""), sc.candidate.event_vec)

    if event_lookup is None:
        return resolved

    if isinstance(event_lookup, dict):
        for raw_eid, entry in event_lookup.items():
            eid = str(raw_eid)
            if isinstance(entry, dict):
                title = str(entry.get("title") or "")
                vec = entry.get("event_vec") if entry.get("event_vec") is not None else entry.get("vec")
                resolved[eid] = (title, vec)
            elif isinstance(entry, tuple) and len(entry) == 2:
                resolved[eid] = (str(entry[0] or ""), entry[1])
            elif hasattr(entry, "candidate") and hasattr(entry.candidate, "event"):
                resolved[eid] = (str(entry.candidate.event.title or ""), entry.candidate.event_vec)
            elif hasattr(entry, "event"):
                resolved[eid] = (str(entry.event.title or ""), getattr(entry, "event_vec", None))
    else:
        for entry in event_lookup:
            if hasattr(entry, "candidate") and hasattr(entry.candidate, "event"):
                ev = entry.candidate.event
                resolved[str(ev.event_id)] = (str(ev.title or ""), entry.candidate.event_vec)
            elif hasattr(entry, "event"):
                ev = entry.event
                resolved[str(ev.event_id)] = (str(ev.title or ""), getattr(entry, "event_vec", None))

    return resolved


_FORMAT_CHIP_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "fmt_workshop": ("workshop", "tập huấn", "lớp học", "thực hành"),
    "fmt_seminar": ("seminar", "tọa đàm", "talkshow", "hội thảo", "diễn đàn", "hội nghị"),
    "fmt_contest": ("cuộc thi", "hackathon", "giải đấu", "hội thao", "thử thách", "olympic"),
    "fmt_festival": ("ngày hội", "triển lãm", "tham quan", "cắm trại", "đêm nhạc", "company tour", "festival"),
    "fmt_volunteer": ("tình nguyện", "hiến máu", "cộng tác viên", "ctv", "chiến dịch", "thiện nguyện", "quyên góp"),
    "fmt_online": ("online", "trực tuyến", "hybrid", "zoom", "meet"),
}


def build_score_traces(
    scored_candidates: Sequence[ScoredCandidate],
    *,
    profile: Optional[DemoUserProfile] = None,
    shortfall: Optional[GroupShortfall] = None,
    cal_range: Optional[InterestCalibrationRange] = None,
    config: Optional[Dict[str, Any]] = None,
    explain_config: Optional[Dict[str, Any]] = None,
    interest_chips_config: Optional[Dict[str, Any]] = None,
    interest_chip_aliases_config: Optional[Dict[str, str]] = None,
    format_chips_config: Optional[Dict[str, Any]] = None,
    format_chip_aliases_config: Optional[Dict[str, str]] = None,
    chip_vec_cache: Optional[Dict[str, Sequence[float]]] = None,
    u_learned: Optional[Sequence[float]] = None,
    u_free_text: Optional[Sequence[float]] = None,
    saved_event_ids: Optional[Sequence[str]] = None,
    participated_event_ids: Optional[Sequence[str]] = None,
    event_lookup: Optional[Any] = None,
) -> List[ScoreTrace]:
    """Build pool-aware `ScoreTrace` objects (P8 EXPLAIN v3.1 §3.1–§3.3) and attach to each candidate.

    Attaches `sc.score_trace = trace` on every item in `scored_candidates` and returns the
    aligned `List[ScoreTrace]`. Does NOT modify any P6 scores or `reasoning`.
    """
    if not scored_candidates:
        return []

    if explain_config is not None:
        exp_cfg = dict(explain_config)
    elif config is not None:
        exp_cfg = dict(config.get("explain") or {})
    else:
        exp_cfg = {}

    if interest_chips_config is not None:
        chips_cfg = dict(interest_chips_config)
    elif config is not None:
        chips_cfg = dict(config.get("interest_chips") or {})
    else:
        try:
            chips_cfg = dict(load_recommendation_config().get("interest_chips") or {})
        except Exception:
            chips_cfg = {}

    if interest_chip_aliases_config is not None:
        aliases_cfg = dict(interest_chip_aliases_config)
    elif config is not None:
        aliases_cfg = dict(config.get("interest_chip_aliases") or {})
    elif interest_chips_config is None:
        try:
            aliases_cfg = dict(load_recommendation_config().get("interest_chip_aliases") or {})
        except Exception:
            aliases_cfg = {}
    else:
        aliases_cfg = {}

    alias_map = {
        str(k).strip().lower(): str(v).strip()
        for k, v in aliases_cfg.items()
        if str(k).strip() and str(v).strip()
    }

    if format_chips_config is not None:
        fmt_chips_cfg = dict(format_chips_config)
    elif config is not None:
        fmt_chips_cfg = dict(config.get("format_chips") or {})
    elif interest_chips_config is None:
        try:
            fmt_chips_cfg = dict(load_recommendation_config().get("format_chips") or {})
        except Exception:
            fmt_chips_cfg = {}
    else:
        fmt_chips_cfg = {}

    if format_chip_aliases_config is not None:
        fmt_aliases_cfg = dict(format_chip_aliases_config)
    elif config is not None:
        fmt_aliases_cfg = dict(config.get("format_chip_aliases") or {})
    elif interest_chips_config is None:
        try:
            fmt_aliases_cfg = dict(load_recommendation_config().get("format_chip_aliases") or {})
        except Exception:
            fmt_aliases_cfg = {}
    else:
        fmt_aliases_cfg = {}

    fmt_alias_map = {
        str(k).strip().lower(): str(v).strip()
        for k, v in fmt_aliases_cfg.items()
        if str(k).strip() and str(v).strip()
    }

    high_prio_min = float(exp_cfg.get("high_priority_min_weight", 0.25))

    lvl_cfg = exp_cfg.get("level") or {}
    min_pool_size = int(lvl_cfg.get("min_pool_size", 5))
    min_span = float(lvl_cfg.get("min_span", 0.05))
    high_pct = float(lvl_cfg.get("high_pct", 0.67))
    low_pct = float(lvl_cfg.get("low_pct", 0.33))
    abs_high = float(lvl_cfg.get("abs_high", 0.70))
    abs_low = float(lvl_cfg.get("abs_low", 0.30))
    floor_low = float(lvl_cfg.get("floor_low", 0.05))

    int_detail_cfg = exp_cfg.get("interest_detail") or {}
    min_source_scaled = float(int_detail_cfg.get("min_source_scaled", 0.35))
    min_similar_event_cos = float(int_detail_cfg.get("min_similar_event_cos", 0.80))
    similar_title_max_chars = int(int_detail_cfg.get("similar_title_max_chars", 60))

    effective_cal_range = (
        cal_range
        if cal_range is not None
        else InterestCalibrationRange(c_min=0.72, c_max=0.90, mode="fixed_fallback", sample_count=0)
    )

    user_chips: List[str] = (
        [str(c).strip() for c in (profile.interest_chips or []) if str(c).strip()]
        if profile is not None
        else []
    )
    user_format_chips: List[str] = (
        [str(f).strip() for f in (getattr(profile, "format_chips", None) or []) if str(f).strip()]
        if profile is not None
        else []
    )
    resolved_saved: List[str] = (
        [str(eid) for eid in saved_event_ids if str(eid).strip()]
        if saved_event_ids is not None
        else [str(eid) for eid in (getattr(profile, "saved_event_ids", None) or []) if str(eid).strip()]
    )
    resolved_joined: List[str] = (
        [str(eid) for eid in participated_event_ids if str(eid).strip()]
        if participated_event_ids is not None
        else [str(eid) for eid in (getattr(profile, "participated_event_ids", None) or []) if str(eid).strip()]
    )
    # Build past action lookup (prefer "joined" if an event_id appears in both)
    past_actions: Dict[str, str] = {}
    for eid in resolved_saved:
        past_actions[eid] = "save"
    for eid in resolved_joined:
        past_actions[eid] = "joined"

    resolved_lookup = _resolve_event_lookup(event_lookup, scored_candidates) if past_actions else {}
    remaining_cap_by_group = (
        dict(shortfall.remaining_cap_by_group) if shortfall is not None else {}
    )

    # Step 1: Precompute missing flags and valid score pools per criterion across all eligible candidates
    missing_flags_per_cand: List[Dict[str, bool]] = []
    valid_pools: Dict[str, List[float]] = {k: [] for k in SCORE_TRACE_CRITERIA}
    user_vec_missing = profile is not None and profile.user_vec is None

    for sc in scored_candidates:
        se = sc.scored_event
        flags = {
            "gain": False,
            "interest": bool(user_vec_missing or sc.interest_cos_raw is None),
            "fit": False,
            "urgency": sc.days_to_deadline is None,
        }
        missing_flags_per_cand.append(flags)
        raw_vals = {
            "gain": float(se.gain),
            "interest": float(se.interest),
            "fit": float(se.fit),
            "urgency": float(se.urgency),
        }
        for k in SCORE_TRACE_CRITERIA:
            if not flags[k]:
                valid_pools[k].append(raw_vals[k])

    pool_stats: Dict[str, Tuple[int, float]] = {}
    for k in SCORE_TRACE_CRITERIA:
        vals = valid_pools[k]
        if vals:
            pool_stats[k] = (len(vals), max(vals) - min(vals))
        else:
            pool_stats[k] = (0, 0.0)

    # Step 2: Build each candidate's ScoreTrace
    traces: List[ScoreTrace] = []
    for sc, flags in zip(scored_candidates, missing_flags_per_cand):
        se = sc.scored_event
        cand = sc.candidate
        ev = cand.event
        ce = cand.credit_estimate
        mi = cand.mandatory_info
        fit_res = sc.fit_assessment
        w = se.weights

        raw = {
            "gain": float(se.gain),
            "interest": float(se.interest),
            "fit": float(se.fit),
            "urgency": float(se.urgency),
            "penalty": float(se.penalty),
        }
        weights_dict = {
            "w1_gain": float(w.w1_gain),
            "w2_interest": float(w.w2_interest),
            "w3_fit": float(w.w3_fit),
            "w4_urgency": float(w.w4_urgency),
        }
        weight_by_crit = {
            k: weights_dict[_CRITERION_WEIGHT_KEY[k]] for k in SCORE_TRACE_CRITERIA
        }
        contrib = {
            k: float(weight_by_crit[k] * raw[k]) for k in SCORE_TRACE_CRITERIA
        }
        denom = sum(contrib.values())
        if denom <= 1e-12:
            share = {k: 0.0 for k in SCORE_TRACE_CRITERIA}
        else:
            share = {k: float(contrib[k] / denom) for k in SCORE_TRACE_CRITERIA}

        # Priority rank 1..4 descending by weight; tie-break: gain > interest > fit > urgency
        ordered_crits = sorted(
            SCORE_TRACE_CRITERIA,
            key=lambda k: (-weight_by_crit[k], SCORE_TRACE_CRITERIA.index(k)),
        )
        prio_rank = {k: rank for rank, k in enumerate(ordered_crits, start=1)}
        is_high_priority = {
            k: bool(weight_by_crit[k] >= high_prio_min) for k in SCORE_TRACE_CRITERIA
        }

        # Percentile & level per criterion (§3.2)
        level: Dict[str, str] = {}
        pct: Dict[str, Optional[float]] = {}
        for k in SCORE_TRACE_CRITERIA:
            if flags[k]:
                level[k] = "na"
                pct[k] = None
                continue

            s_i = raw[k]
            vals = valid_pools[k]
            n_valid, span = pool_stats[k]
            n_less = sum(1 for v in vals if v < s_i - 1e-12)
            n_equal = sum(1 for v in vals if abs(v - s_i) <= 1e-12)
            pct_val = float((n_less + 0.5 * n_equal) / n_valid)
            pct[k] = pct_val

            if s_i <= floor_low:
                level[k] = "low"
            elif n_valid < min_pool_size or span < min_span:
                if s_i >= abs_high:
                    level[k] = "high"
                elif s_i <= abs_low:
                    level[k] = "low"
                else:
                    level[k] = "mid"
            else:
                if pct_val >= high_pct:
                    level[k] = "high"
                elif pct_val <= low_pct:
                    level[k] = "low"
                else:
                    level[k] = "mid"

        # Evidence: gain (§3.3)
        criterion_name = str(cand.classification.get("predicted_criterion_name") or "")
        rem_cap_val = remaining_cap_by_group.get(ce.group_id or "")
        gain_evidence: Dict[str, Any] = {
            "effective_points": float(ce.effective_points),
            "expected_points": float(ce.expected_points),
            "rubric_item_id": ce.rubric_item_id,
            "group_id": ce.group_id,
            "criterion_name": criterion_name,
            "credit_source": ce.source,
            "capped_by": ce.capped_by,
            "group_gap_points": float(sc.gain_details.get("group_gap_points", 0.0)),
            "remaining_cap_group": float(rem_cap_val) if rem_cap_val is not None else None,
        }

        # Evidence: interest — C4 multi-source attribution (§3.3)
        ev_vec = cand.event_vec
        best_chip_cos: Optional[float] = None
        best_chip_id: Optional[str] = None
        best_chip_label: Optional[str] = None
        learned_cos: Optional[float] = None
        free_text_cos: Optional[float] = None
        interest_source = "profile"

        similar_event_id: Optional[str] = None
        similar_title: Optional[str] = None
        similar_action: Optional[str] = None
        similar_event_cos: Optional[float] = None
        matched_topic_chips: List[Dict[str, Any]] = []
        matched_topic_seen: Set[str] = set()

        if ev_vec is not None:
            if chip_vec_cache and user_chips:
                for cid in user_chips:
                    c_vec = chip_vec_cache.get(cid)
                    if c_vec is None:
                        c_vec = chip_vec_cache.get(alias_map.get(cid.lower(), ""))
                    if c_vec is None:
                        continue
                    c_cos = _cosine_similarity(ev_vec, c_vec)
                    if c_cos is None:
                        continue
                    c_scaled = scale_interest_clipped_minmax(c_cos, effective_cal_range)
                    if c_scaled >= min_source_scaled:
                        canon_cid = alias_map.get(cid.lower(), cid)
                        c_entry = chips_cfg.get(cid) or chips_cfg.get(canon_cid)
                        c_label = str((c_entry or {}).get("label", cid))
                        if c_label not in matched_topic_seen:
                            matched_topic_seen.add(c_label)
                            matched_topic_chips.append(
                                {
                                    "id": canon_cid if canon_cid in chips_cfg else cid,
                                    "label": c_label,
                                    "kind": "topic",
                                    "score": round(float(c_scaled), 4),
                                }
                            )
                    if best_chip_cos is None or c_cos > best_chip_cos + 1e-12:
                        best_chip_cos = c_cos
                        best_chip_id = cid

            matched_topic_chips.sort(key=lambda m: (-float(m["score"]), str(m["label"])))

            if best_chip_cos is not None and best_chip_id is not None:
                chip_scaled = scale_interest_clipped_minmax(best_chip_cos, effective_cal_range)
                if chip_scaled < min_source_scaled:
                    best_chip_id = None
                    best_chip_label = None
                else:
                    chip_entry = chips_cfg.get(best_chip_id)
                    if chip_entry is None:
                        chip_entry = chips_cfg.get(alias_map.get(best_chip_id.lower(), ""))
                    best_chip_label = str(
                        (chip_entry or {}).get("label", best_chip_id)
                    )

            if u_learned is not None:
                learned_cos = _cosine_similarity(ev_vec, u_learned)

            if u_free_text is not None:
                free_text_cos = _cosine_similarity(ev_vec, u_free_text)

            # Pick interest_source among sources passing min_source_scaled; tie-break chip > learned > free_text
            best_src_cos: Optional[float] = None
            for src_name, src_cos in (
                ("chip", best_chip_cos),
                ("learned", learned_cos),
                ("free_text", free_text_cos),
            ):
                if src_cos is None:
                    continue
                if scale_interest_clipped_minmax(src_cos, effective_cal_range) < min_source_scaled:
                    continue
                if best_src_cos is None or src_cos > best_src_cos + 1e-12:
                    best_src_cos = src_cos
                    interest_source = src_name

            # Scan saved_event_ids U participated_event_ids for closest past event (skip self)
            if past_actions:
                best_past_cos: Optional[float] = None
                best_past_id: Optional[str] = None
                best_past_action: Optional[str] = None
                best_past_title: str = ""
                for past_id, action in past_actions.items():
                    if past_id == ev.event_id:
                        continue
                    lookup_item = resolved_lookup.get(past_id)
                    if lookup_item is None:
                        continue
                    past_title, past_vec = lookup_item
                    p_cos = _cosine_similarity(ev_vec, past_vec)
                    if p_cos is None:
                        continue
                    is_better = False
                    if best_past_cos is None or p_cos > best_past_cos + 1e-12:
                        is_better = True
                    elif abs(p_cos - best_past_cos) <= 1e-12:
                        # Prefer "joined" over "save" on tie
                        if action == "joined" and best_past_action != "joined":
                            is_better = True
                    if is_better:
                        best_past_cos = p_cos
                        best_past_id = past_id
                        best_past_action = action
                        best_past_title = past_title

                if (
                    best_past_cos is not None
                    and best_past_id is not None
                    and best_past_cos >= min_similar_event_cos
                ):
                    similar_event_id = best_past_id
                    similar_action = best_past_action
                    similar_event_cos = best_past_cos
                    similar_title = _truncate_title(best_past_title, similar_title_max_chars) or None

        matched_format_chips: List[Dict[str, Any]] = []
        if user_format_chips:
            ev_fmt_vals = [str(x).strip().lower() for x in ((ev.metadata or {}).get("format") or []) if str(x).strip()]
            ev_fmt_blob = " ".join([*ev_fmt_vals, str(ev.title or "").lower()])
            fmt_seen: Set[str] = set()
            for raw_fid in user_format_chips:
                canon_fid = fmt_alias_map.get(raw_fid.lower(), raw_fid)
                if canon_fid not in fmt_chips_cfg:
                    continue
                fmt_entry = fmt_chips_cfg[canon_fid]
                fmt_label = str((fmt_entry or {}).get("label", canon_fid))
                if fmt_label in fmt_seen:
                    continue
                is_fmt_match = False
                if canon_fid == "fmt_online" and (ev.online_mode == "online" or ev.is_online is True):
                    is_fmt_match = True
                else:
                    keywords = _FORMAT_CHIP_KEYWORDS.get(canon_fid, ())
                    if any(kw in ev_fmt_blob for kw in keywords):
                        is_fmt_match = True
                if is_fmt_match:
                    fmt_seen.add(fmt_label)
                    matched_format_chips.append(
                        {
                            "id": canon_fid,
                            "label": fmt_label,
                            "kind": "format",
                            "score": 1.0,
                        }
                    )

        matched_chips = matched_topic_chips + matched_format_chips

        interest_evidence: Dict[str, Any] = {
            "cos_raw": sc.interest_cos_raw,
            "interest_source": interest_source,
            "source_cosines": {
                "chip": best_chip_cos,
                "learned": learned_cos,
                "free_text": free_text_cos,
            },
            "best_chip_id": best_chip_id,
            "best_chip_label": best_chip_label,
            "matched_chips": matched_chips,
            "similar_event_id": similar_event_id,
            "similar_title": similar_title,
            "similar_action": similar_action,
            "similar_event_cos": similar_event_cos,
        }

        # Evidence: fit (§3.3) — support both DemoFitAssessment and production Module4FitAssessment
        raw_sub_scores = getattr(fit_res, "sub_scores", None)
        sub_scores = raw_sub_scores if isinstance(raw_sub_scores, dict) else {}
        nearest_slack = getattr(fit_res, "nearest_slack_min", None)
        online_mode = (
            ev.online_mode
            if ev.online_mode is not None
            else ("online" if ev.is_online is True else ("offline" if ev.is_online is False else None))
        )
        fit_evidence: Dict[str, Any] = {
            "online_mode": online_mode,
            "estimated_travel_min": fit_res.estimated_travel_min,
            "nearest_slack_min": nearest_slack,
            "in_exam_week": bool(fit_res.in_exam_week),
            "f_pref": sub_scores.get("f_pref"),
            "location": ev.location or "",
        }

        # Evidence: urgency (§3.3)
        eff_dl = cand.effective_deadline
        urgency_evidence: Dict[str, Any] = {
            "days_to_deadline": sc.days_to_deadline,
            "deadline_date": eff_dl.strftime("%d/%m/%Y") if eff_dl is not None else None,
        }

        # Evidence: mandatory (§3.3)
        mandatory_evidence: Dict[str, Any] = {
            "is_mandatory": bool(mi.is_mandatory),
            "penalty_if_missed": mi.penalty_if_missed,
            "reason": mi.reason,
        }

        trace = ScoreTrace(
            raw=raw,
            weights=weights_dict,
            contrib=contrib,
            share=share,
            prio_rank=prio_rank,
            is_high_priority=is_high_priority,
            level=level,
            pct=pct,
            is_missing_default=dict(flags),
            evidence={
                "gain": gain_evidence,
                "interest": interest_evidence,
                "fit": fit_evidence,
                "urgency": urgency_evidence,
                "mandatory": mandatory_evidence,
            },
        )
        sc.score_trace = trace
        traces.append(trace)

    return traces


class MultiCriteriaScorer:
    """P6 Multi-Criteria Event Scorer (`w1·Gain + w2·Interest + w3·Fit + w4·Urgency + Penalty`)."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        cfg = config if config is not None else load_recommendation_config()
        self._scoring_cfg: Dict[str, Any] = dict(cfg.get("scoring") or {})
        self._profile_cfg: Dict[str, Any] = dict(cfg.get("profile") or {})
        self._interest_chips_cfg: Dict[str, Any] = dict(cfg.get("interest_chips") or {})
        self._interest_chip_aliases_cfg: Dict[str, Any] = dict(cfg.get("interest_chip_aliases") or {})
        self._explain_cfg: Dict[str, Any] = dict(cfg.get("explain") or {})
        sched_cfg = cfg.get("schedule") or {}
        tz_hours = int(sched_cfg.get("default_timezone_offset_hours", 7))
        self._default_tz = timezone(timedelta(hours=tz_hours))
        self._default_credit_calc: Optional[CreditCalculator] = None

    def _get_credit_calculator(
        self,
        credit_provider: Optional[CreditCalculatorProtocol] = None,
    ) -> CreditCalculator:
        """Return active Module 6 `CreditCalculator` instance (using injected provider when compatible)."""
        if isinstance(credit_provider, CreditCalculator) or (
            credit_provider is not None and hasattr(credit_provider, "gain_calc_with_details")
        ):
            return credit_provider  # type: ignore[return-value]
        if self._default_credit_calc is None:
            self._default_credit_calc = CreditCalculator()
        return self._default_credit_calc

    def compute_gain(
        self,
        credit: Union[CreditEstimate, CalculatorCreditEstimate],
        shortfall: GroupShortfall,
        group_caps: Dict[str, float],
        *,
        credit_provider: Optional[CreditCalculatorProtocol] = None,
        user_id: Optional[str] = None,
        event: Optional[EventNormalized] = None,
    ) -> Tuple[float, Dict[str, Any]]:
        """Compute normalized Gain in [0, 1] by delegating to `CreditCalculator.gain_calc_with_details`."""
        gain_cfg = self._scoring_cfg.get("gain") or {}
        p_ref = max(1e-6, float(gain_cfg.get("p_ref", 10.0)))
        gap_floor = max(0.0, min(1.0, float(gain_cfg.get("gap_floor", 0.5))))
        fallback_min_w = max(0.0, min(1.0, float(gain_cfg.get("fallback_min_weight", 0.7))))
        src_rel_map = gain_cfg.get("source_reliability") or {}

        calc = self._get_credit_calculator(credit_provider)
        default_caps = calc.group_caps
        m_creds: List[float] = [
            max(1.0, float(group_caps.get(grp, default_caps[grp])))
            for grp in ("C1", "C2", "C3", "C4", "C5")
        ]

        # Reconstruct 5-slot user/target vectors from `GroupShortfall` while preserving
        # `credit.effective_points` already capped against `UserLedger` in P5.
        cur_map = shortfall.current_by_group or {}
        rem_map = shortfall.remaining_cap_by_group or {}
        gap_map = shortfall.target_gap_by_group or {}
        has_cur = bool(cur_map) or bool(rem_map)

        if has_cur:
            u_creds_raw: List[float] = []
            for idx, grp in enumerate(("C1", "C2", "C3", "C4", "C5")):
                m_c = m_creds[idx]
                if grp in cur_map:
                    cur_c = max(0.0, float(cur_map[grp]))
                elif grp in rem_map:
                    cur_c = max(0.0, m_c - max(0.0, float(rem_map[grp])))
                else:
                    cur_c = 0.0
                u_creds_raw.append(cur_c)
            cur_total = sum(min(m_creds[i], u_creds_raw[i]) for i in range(5))
            rem_total = float(calc.total_max) - cur_total
            # Guard against negative ledger penalties or partial synthetic fixtures where sum(u_creds)
            # leaves less headroom than `credit.effective_points` already approved by P5.
            if (
                credit.is_credit_eligible
                and credit.effective_points > 0
                and rem_total + 1e-6 < float(credit.effective_points)
            ):
                u_creds = [0.0, 0.0, 0.0, 0.0, 0.0]
                t_creds = [
                    min(m_creds[i], max(0.0, float(gap_map.get(f"C{i + 1}", 0.0))))
                    for i in range(5)
                ]
            else:
                u_creds = u_creds_raw
                t_creds = [
                    min(m_creds[i], u_creds[i] + max(0.0, float(gap_map.get(f"C{i + 1}", 0.0))))
                    for i in range(5)
                ]
        else:
            u_creds = [0.0, 0.0, 0.0, 0.0, 0.0]
            t_creds = [
                min(m_creds[i], max(0.0, float(gap_map.get(f"C{i + 1}", 0.0))))
                for i in range(5)
            ]

        raw_db_min: Optional[int] = None
        if event is not None and isinstance(event.metadata, dict):
            mc_val = event.metadata.get("db_min_credit")
            if isinstance(mc_val, (int, float)) and not isinstance(mc_val, bool):
                raw_db_min = int(mc_val)

        return calc.gain_calc_with_details(
            credit,
            user_id,
            user_credits=u_creds,
            max_credit=m_creds,
            target_credits=t_creds,
            p_ref=p_ref,
            gap_floor=gap_floor,
            fallback_min_weight=fallback_min_w,
            source_reliability=src_rel_map,
            db_min_credit=raw_db_min,
        )

    def compute_interest(
        self,
        user_vec: Optional[Sequence[float]],
        event_vec: Optional[Sequence[float]],
        cal_range: InterestCalibrationRange,
        *,
        proto_matrix: Optional[np.ndarray] = None,
        u_declared: Optional[Sequence[float]] = None,
        u_learned: Optional[Sequence[float]] = None,
        blend_beta: float = 0.70,
        max_weight: float = 0.70,
    ) -> Tuple[float, Optional[float]]:
        """Compute Clipped Min-Max Interest in [0, 1] from E5 cosine or multi-prototype Max-Sim."""
        int_cfg = self._scoring_cfg.get("interest") or {}
        cold_default = float(int_cfg.get("cold_start_default", 0.50))

        cos_sim = _compute_multi_prototype_similarity(
            event_vec,
            user_vec=user_vec,
            proto_matrix=proto_matrix,
            u_declared=u_declared,
            u_learned=u_learned,
            blend_beta=blend_beta,
            max_weight=max_weight,
        )
        if cos_sim is None:
            return cold_default, None
        return scale_interest_clipped_minmax(cos_sim, cal_range), cos_sim

    def compute_urgency(
        self,
        effective_deadline: Optional[datetime],
        reference_now: datetime,
    ) -> Tuple[float, Optional[float]]:
        """Compute time-only Urgency in [0, 1]: `exp(-days_left / tau)` (no seat scarcity)."""
        urg_cfg = self._scoring_cfg.get("urgency") or {}
        tau = max(1e-6, float(urg_cfg.get("tau_days", 5.0)))
        missing_default = float(urg_cfg.get("missing_deadline_default", 0.20))

        if effective_deadline is None:
            return round(missing_default, 6), None

        delta_sec = (effective_deadline - reference_now).total_seconds()
        days_left = max(0.0, delta_sec / 86400.0)
        urg = math.exp(-days_left / tau)
        return round(max(0.0, min(1.0, urg)), 6), days_left

    def compute_penalty_mandatory(
        self,
        mandatory_info: MandatoryPenaltyInfo,
    ) -> Tuple[float, Dict[str, Any]]:
        """Compute additive Penalty intervention strictly for high-mandatory events."""
        if not mandatory_info.is_mandatory:
            return 0.0, {"is_mandatory": False, "boost_applied": 0.0}

        pen_cfg = self._scoring_cfg.get("penalty_mandatory") or {}
        ref_pts = max(1e-6, float(pen_cfg.get("penalty_ref_points", 20.0)))
        max_boost = max(0.0, float(pen_cfg.get("max_boost", 1.00)))
        default_boost = max(0.0, float(pen_cfg.get("default_mandatory_boost", 0.50)))

        if mandatory_info.penalty_if_missed is not None and abs(mandatory_info.penalty_if_missed) > 0:
            boost = min(max_boost, abs(float(mandatory_info.penalty_if_missed)) / ref_pts)
        else:
            boost = min(max_boost, default_boost)

        boost = round(boost, 6)
        return boost, {
            "is_mandatory": True,
            "penalty_if_missed": mandatory_info.penalty_if_missed,
            "boost_applied": boost,
            "reason": mandatory_info.reason,
        }

    @staticmethod
    def _level_tag(score: float) -> str:
        if score >= 0.75:
            return "cao"
        if score >= 0.50:
            return "khá"
        if score >= 0.25:
            return "trung bình"
        return "thấp"

    def _build_grounded_reasoning(
        self,
        *,
        scored_event: ScoredEvent,
        cand: EligibleCandidate,
        profile: DemoUserProfile,
        cal_range: InterestCalibrationRange,
        gain_details: Dict[str, Any],
        cos_raw: Optional[float],
        fit_res: FitAssessment,
        days_left: Optional[float],
        pen_details: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build strictly data-grounded, deterministic reasoning for each criterion & total score."""
        w = scored_event.weights
        ce = cand.credit_estimate
        mi = cand.mandatory_info
        total = scored_event.score_total

        wc_gain = round(w.w1_gain * scored_event.gain, 6)
        wc_int = round(w.w2_interest * scored_event.interest, 6)
        wc_fit = round(w.w3_fit * scored_event.fit, 6)
        wc_urg = round(w.w4_urgency * scored_event.urgency, 6)
        wc_pen = round(scored_event.penalty, 6)

        def _share(val: float) -> float:
            if total <= 1e-9:
                return 0.0
            return round((val / total) * 100.0, 1)

        # 1. Gain reasoning (grounded in Module 6 CreditEstimate + GroupShortfall)
        if mi.is_mandatory and ce.effective_points <= 0.0:
            gain_reason = (
                f"Mục {ce.rubric_item_id or '6.4'} thuộc nhóm P không cộng điểm (+0đ); "
                "giá trị ưu tiên được xử lý riêng ở cột Penalty bắt buộc."
            )
            gain_verdict = "không cộng điểm"
        elif ce.effective_points <= 0.0 or not ce.is_credit_eligible:
            gain_reason = f"Điểm thực nhận bằng 0đ (capped_by={ce.capped_by or 'ineligible'})."
            gain_verdict = "thấp"
        else:
            grp = ce.group_id or "?"
            ref = ce.rubric_item_id or "?"
            gap_pts = gain_details.get("group_gap_points", 0.0)
            grp_cap = gain_details.get("group_cap", 0.0)
            r_src = gain_details.get("r_src", 0.9)
            cap_note = f", bị chạm trần {ce.capped_by}" if ce.capped_by else ""
            gap_note = (
                f"nhóm {grp} còn thiếu {gap_pts:g}/{grp_cap:g}đ so với mục tiêu"
                if gap_pts > 0
                else f"nhóm {grp} đã đủ mục tiêu (nhưng chưa chạm trần {grp_cap:g}đ nên vẫn cộng được)"
            )
            db_mc = gain_details.get("db_min_credit")
            min_note = f", min_credit={db_mc}" if db_mc is not None else ""
            gain_reason = (
                f"Cộng dự kiến +{ce.effective_points:g}đ vào mục {ref} ({grp}{cap_note}{min_note}); "
                f"{gap_note}; nguồn {ce.source} (×{r_src:.2f})."
            )
            gain_verdict = self._level_tag(scored_event.gain)

        # 2. Interest reasoning (grounded in E5 cosine + 908-sample range)
        chip_labels = [
            str((self._interest_chips_cfg.get(cid) or {}).get("label", cid))
            for cid in (profile.interest_chips or [])
        ]
        pref_desc = ", ".join(chip_labels)
        if profile.free_text:
            pref_desc = f"{pref_desc} + '{profile.free_text}'" if pref_desc else f"'{profile.free_text}'"

        if cos_raw is None:
            int_reason = "Chưa khai báo sở thích (hoặc thiếu vector sự kiện) → áp mức trung tính 0.50."
            int_verdict = "trung tính"
        else:
            clip_note = ""
            if cos_raw <= cal_range.c_min:
                clip_note = " (bị chặn dưới về 0.00)"
            elif cos_raw >= cal_range.c_max:
                clip_note = " (chạm trần 1.00)"
            int_verdict = self._level_tag(scored_event.interest)
            target_txt = f" với sở thích [{pref_desc}]" if pref_desc else ""
            int_reason = (
                f"Tương đồng E5 đạt cos={cos_raw:.4f}{target_txt}, ở mức {int_verdict} trong dải "
                f"[{cal_range.c_min:.3f}, {cal_range.c_max:.3f}] của {cal_range.sample_count} mẫu{clip_note}."
            )

        # 3. Fit reasoning (grounded in Module 4 FitAssessment & sub_scores)
        sub = dict(getattr(fit_res, "sub_scores", None) or {})
        slack_min = getattr(fit_res, "nearest_slack_min", None)
        inbound = getattr(fit_res, "inbound", None)
        outbound = getattr(fit_res, "outbound", None)
        flex_overlaps = tuple(getattr(fit_res, "flexible_overlaps", ()) or ())
        fit_parts: List[str] = []
        if cand.event.online_mode == "online" or cand.event.is_online is True:
            fit_parts.append("trực tuyến (0 phút di chuyển)")
        else:
            t_max = profile.max_travel_min or 45
            cmp_txt = "≤" if fit_res.estimated_travel_min <= t_max else ">"
            fit_parts.append(f"di chuyển ~{fit_res.estimated_travel_min}p ({cmp_txt} {t_max}p)")
            if slack_min is None:
                fit_parts.append("không có tiết kề cận trong ngày")
            else:
                fit_parts.append(f"cách tiết gần nhất {slack_min}p")
            if inbound is not None and getattr(inbound, "shortage_min", None):
                fit_parts.append(f"thiếu ~{inbound.shortage_min}p di chuyển đến")
            if outbound is not None and getattr(outbound, "shortage_min", None):
                fit_parts.append(f"thiếu ~{outbound.shortage_min}p tới lịch kế tiếp")
        f_pref_val = sub.get("f_pref")
        if f_pref_val is not None:
            if f_pref_val >= 0.99:
                fit_parts.append("trong khung giờ rảnh")
            elif f_pref_val >= 0.65:
                fit_parts.append("lệch nhẹ ≤1h so với khung giờ rảnh")
            elif abs(f_pref_val - 0.5) < 1e-6:
                fit_parts.append("thiếu giờ diễn ra (trung tính)")
            else:
                fit_parts.append("ngoài khung giờ rảnh")
        if fit_res.in_exam_week:
            f_exam_val = sub.get("f_exam", 1.0)
            fit_parts.append(f"diễn ra trong tuần thi (×{f_exam_val:.2f})")
        else:
            fit_parts.append("ngoài tuần thi")
        if flex_overlaps:
            fit_parts.append(f"trùng lịch linh hoạt ({', '.join(flex_overlaps)})")
        fit_reason = "Không trùng lịch; " + "; ".join(fit_parts) + "."
        fit_verdict = self._level_tag(scored_event.fit)

        # 4. Urgency reasoning (grounded in time-only decay exp(-d / tau))
        tau = float((self._scoring_cfg.get("urgency") or {}).get("tau_days", 5.0))
        if days_left is None:
            urg_reason = f"Thiếu cả hạn đăng ký lẫn giờ bắt đầu → áp mức mặc định {scored_event.urgency:.2f}."
            urg_verdict = "trung tính"
        else:
            dl_txt = (
                cand.effective_deadline.strftime("%d/%m/%Y %H:%M")
                if cand.effective_deadline is not None
                else "—"
            )
            if days_left <= 2.0:
                urg_stage = "rất gấp"
            elif days_left <= 7.0:
                urg_stage = "sắp tới hạn"
            else:
                urg_stage = "còn khá xa"
            urg_reason = (
                f"Còn {days_left:.1f} ngày đến hạn ({dl_txt}) — {urg_stage}; "
                f"tính thuần thời gian exp(-{days_left:.1f}/{tau:g}) = {scored_event.urgency:.3f}."
            )
            urg_verdict = self._level_tag(scored_event.urgency)

        # 5. Penalty reasoning (grounded in mandatory flag only)
        if mi.is_mandatory and scored_event.penalty > 0.0:
            pen_reason = (
                f"{mi.reason} → cộng thẳng +{scored_event.penalty:.3f} (không nhân trọng số) "
                "để ưu tiên tránh bị trừ điểm ĐRL."
            )
            pen_verdict = "bắt buộc"
        else:
            pen_reason = "Sự kiện thường (không bắt buộc) → không can thiệp (+0.000)."
            pen_verdict = "không áp dụng"

        criteria = [
            {
                "key": "gain",
                "label": "Gain (Điểm ĐRL)",
                "raw_score": scored_event.gain,
                "weight": w.w1_gain,
                "weighted_score": wc_gain,
                "share_pct": _share(wc_gain),
                "verdict": gain_verdict,
                "reason": gain_reason,
            },
            {
                "key": "interest",
                "label": "Interest (Sở thích)",
                "raw_score": scored_event.interest,
                "weight": w.w2_interest,
                "weighted_score": wc_int,
                "share_pct": _share(wc_int),
                "verdict": int_verdict,
                "reason": int_reason,
            },
            {
                "key": "fit",
                "label": "Fit (Lịch & Di chuyển)",
                "raw_score": scored_event.fit,
                "weight": w.w3_fit,
                "weighted_score": wc_fit,
                "share_pct": _share(wc_fit),
                "verdict": fit_verdict,
                "reason": fit_reason,
            },
            {
                "key": "urgency",
                "label": "Urgency (Độ gấp)",
                "raw_score": scored_event.urgency,
                "weight": w.w4_urgency,
                "weighted_score": wc_urg,
                "share_pct": _share(wc_urg),
                "verdict": urg_verdict,
                "reason": urg_reason,
            },
            {
                "key": "penalty",
                "label": "Penalty (Bắt buộc)",
                "raw_score": scored_event.penalty,
                "weight": None,
                "weighted_score": wc_pen,
                "share_pct": _share(wc_pen),
                "verdict": pen_verdict,
                "reason": pen_reason,
            },
        ]

        # Concise grounded headline explaining the top 1-2 actual score drivers
        if mi.is_mandatory and wc_pen > 0.0:
            headline = (
                f"Ưu tiên hàng đầu nhờ can thiệp Bắt buộc (+{wc_pen:.3f}, chiếm {_share(wc_pen):.0f}% điểm) "
                f"để tránh bị trừ {abs(mi.penalty_if_missed or 20):.0f}đ ĐRL."
            )
        else:
            ranked_drivers = sorted(
                [c for c in criteria if c["key"] != "penalty" and c["weighted_score"] > 0.0],
                key=lambda x: -x["weighted_score"],
            )
            if len(ranked_drivers) >= 2:
                d1, d2 = ranked_drivers[0], ranked_drivers[1]
                headline = (
                    f"Động lực chính ({profile.weight_preset}): "
                    f"{d1['label'].split(' ')[0]} (+{d1['weighted_score']:.3f} · {d1['share_pct']:.0f}%) "
                    f"và {d2['label'].split(' ')[0]} (+{d2['weighted_score']:.3f} · {d2['share_pct']:.0f}%)."
                )
            elif len(ranked_drivers) == 1:
                d1 = ranked_drivers[0]
                headline = (
                    f"Động lực chính ({profile.weight_preset}): "
                    f"{d1['label'].split(' ')[0]} (+{d1['weighted_score']:.3f} · {d1['share_pct']:.0f}%)."
                )
            else:
                headline = "Tất cả thành phần điểm đều bằng 0."

        formula_check = (
            f"({w.w1_gain:.2f}×{scored_event.gain:.3f}) + "
            f"({w.w2_interest:.2f}×{scored_event.interest:.3f}) + "
            f"({w.w3_fit:.2f}×{scored_event.fit:.3f}) + "
            f"({w.w4_urgency:.2f}×{scored_event.urgency:.3f}) + "
            f"{scored_event.penalty:.3f} = {total:.3f}"
        )

        return {
            "headline": headline,
            "formula_check": formula_check,
            "criteria": criteria,
        }

    def score_candidates(
        self,
        eligible_candidates: Sequence[EligibleCandidate],
        *,
        profile: DemoUserProfile,
        schedule_provider: ScheduleProvider,
        credit_provider: CreditCalculatorProtocol,
        shortfall: GroupShortfall,
        sample_embeddings: Optional[np.ndarray],
        reference_now: Optional[datetime] = None,
        interest_mode_override: Optional[str] = None,
        chip_vec_cache: Optional[Dict[str, Sequence[float]]] = None,
        u_learned: Optional[Sequence[float]] = None,
        u_free_text: Optional[Sequence[float]] = None,
        u_declared: Optional[Sequence[float]] = None,
        blend_beta: Optional[float] = None,
        saved_event_ids: Optional[Sequence[str]] = None,
        participated_event_ids: Optional[Sequence[str]] = None,
        event_lookup: Optional[Any] = None,
    ) -> Tuple[List[ScoredCandidate], InterestCalibrationRange]:
        ref_now = (
            parse_reference_now(reference_now, self._default_tz)
            if reference_now is not None
            else parse_reference_now(profile.reference_now, self._default_tz)
        )

        int_cfg = self._scoring_cfg.get("interest") or {}
        cal_mode = interest_mode_override or str(int_cfg.get("calibration_mode", "per_user_samples_minmax"))
        multi_enabled = bool(int_cfg.get("multi_prototype_enabled", True))
        multi_max_w = float(int_cfg.get("multi_prototype_max_weight", 0.70))
        eff_beta = float(
            blend_beta
            if blend_beta is not None
            else self._profile_cfg.get("declared_blend_weight", 0.70)
        )
        proto_matrix = (
            _collect_declared_prototype_matrix(
                profile.interest_chips,
                chip_vec_cache,
                u_free_text,
                aliases_cfg=self._interest_chip_aliases_cfg,
            )
            if multi_enabled
            else None
        )
        effective_u_decl = u_declared if u_declared is not None else profile.user_vec
        cal_range = compute_interest_calibration_range(
            user_vec=profile.user_vec,
            sample_embeddings=sample_embeddings,
            mode=cal_mode,
            fixed_c_min=float(int_cfg.get("fixed_c_min", 0.72)),
            fixed_c_max=float(int_cfg.get("fixed_c_max", 0.90)),
            proto_matrix=proto_matrix,
            u_declared=effective_u_decl,
            u_learned=u_learned,
            blend_beta=eff_beta,
            max_weight=multi_max_w,
        )

        weights: ScoringWeights = profile.weights
        group_caps = credit_provider.group_caps
        scored_list: List[ScoredCandidate] = []

        for cand in eligible_candidates:
            gain, gain_details = self.compute_gain(
                cand.credit_estimate,
                shortfall,
                group_caps,
                credit_provider=credit_provider,
                user_id=profile.user_id,
                event=cand.event,
            )
            interest, cos_raw = self.compute_interest(
                profile.user_vec,
                cand.event_vec,
                cal_range,
                proto_matrix=proto_matrix,
                u_declared=effective_u_decl,
                u_learned=u_learned,
                blend_beta=eff_beta,
                max_weight=multi_max_w,
            )

            if cand.fit_assessment is not None:
                fit_res: Union[FitAssessment, Module4FitAssessment] = cand.fit_assessment
            elif isinstance(schedule_provider, (DemoScheduleProvider, ScheduleEngine)):
                fit_res = schedule_provider.compute_fit(
                    cand.event,
                    home_campus=profile.home_campus,
                    max_travel_min=profile.max_travel_min,
                    pref_hours=profile.pref_hours,
                )
            else:
                fit_res = schedule_provider.compute_fit(
                    cand.event,
                    home_campus=profile.home_campus,
                    max_travel_min=profile.max_travel_min,
                )
            fit = round(max(0.0, min(1.0, float(fit_res.fit_score))), 6)

            urgency, days_left = self.compute_urgency(cand.effective_deadline, ref_now)
            penalty, pen_details = self.compute_penalty_mandatory(cand.mandatory_info)

            score_total = round(
                weights.w1_gain * gain
                + weights.w2_interest * interest
                + weights.w3_fit * fit
                + weights.w4_urgency * urgency
                + penalty,
                6,
            )

            se = ScoredEvent(
                event_id=cand.event.event_id,
                score_total=score_total,
                gain=gain,
                interest=interest,
                fit=fit,
                urgency=urgency,
                penalty=penalty,
                weights=weights,
                rubric_item_id=cand.rubric_item_id,
                parent_group_id=cand.parent_group_id,
            )
            reasoning = self._build_grounded_reasoning(
                scored_event=se,
                cand=cand,
                profile=profile,
                cal_range=cal_range,
                gain_details=gain_details,
                cos_raw=cos_raw,
                fit_res=fit_res,
                days_left=days_left,
                pen_details=pen_details,
            )
            scored_list.append(
                ScoredCandidate(
                    scored_event=se,
                    candidate=cand,
                    fit_assessment=fit_res,
                    interest_cos_raw=cos_raw,
                    days_to_deadline=days_left,
                    gain_details=gain_details,
                    penalty_details=pen_details,
                    reasoning=reasoning,
                )
            )

        scored_list.sort(
            key=lambda x: (
                -x.scored_event.score_total,
                -x.scored_event.gain,
                -x.scored_event.urgency,
                x.scored_event.event_id,
            )
        )
        build_score_traces(
            scored_list,
            profile=profile,
            shortfall=shortfall,
            cal_range=cal_range,
            explain_config=self._explain_cfg,
            interest_chips_config=self._interest_chips_cfg,
            interest_chip_aliases_config=self._interest_chip_aliases_cfg,
            chip_vec_cache=chip_vec_cache,
            u_learned=u_learned,
            u_free_text=u_free_text,
            saved_event_ids=saved_event_ids,
            participated_event_ids=participated_event_ids,
            event_lookup=event_lookup,
        )
        return scored_list, cal_range
