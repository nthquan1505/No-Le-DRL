"""Unit tests for P6 `ScoreTrace` and C4 multi-source `Interest` attribution (§3 & §9.1 item 3)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pytest

from src.recommendation.demo_module4 import DemoFitAssessment, DemoScheduleProvider
from src.recommendation.demo_module6 import DemoCreditProvider, MandatoryPenaltyInfo
from src.recommendation.demo_profile import DemoUserProfile
from src.recommendation.filter import EligibleCandidate, RecommendationCandidateInput
from src.recommendation.schedule_adapter import ConflictCheckResult
from src.recommendation.scoring import (
    InterestCalibrationRange,
    MultiCriteriaScorer,
    ScoreTrace,
    ScoredCandidate,
    build_score_traces,
    scale_interest_clipped_minmax,
)
from src.schemas import CreditEstimate, EventNormalized, GroupShortfall, ScoredEvent, ScoringWeights

TZ = timezone(timedelta(hours=7))


def _unit_vec_with_cos(target_cos: float, dim: int = 8, axis: int = 1) -> List[float]:
    """Return a unit vector whose dot product with e_0 = [1, 0, ...] equals `target_cos`."""
    vec = [0.0] * dim
    vec[0] = float(target_cos)
    rem = max(0.0, 1.0 - float(target_cos) ** 2)
    vec[axis] = math.sqrt(rem)
    return vec


def _make_scored_candidate(
    event_id: str,
    *,
    title: str = "Sự kiện mẫu",
    gain: float = 0.5,
    interest: float = 0.5,
    fit: float = 0.8,
    urgency: float = 0.4,
    penalty: float = 0.0,
    weights: Optional[ScoringWeights] = None,
    interest_cos_raw: Optional[float] = 0.81,
    days_to_deadline: Optional[float] = 4.0,
    effective_deadline: Optional[datetime] = None,
    event_vec: Optional[List[float]] = None,
    group_id: Optional[str] = "C3",
    rubric_item_id: Optional[str] = "3.1",
    effective_points: float = 5.0,
    expected_points: float = 5.0,
    credit_source: str = "rule",
    capped_by: Optional[str] = None,
    group_gap_points: float = 8.0,
    is_mandatory: bool = False,
    penalty_if_missed: Optional[float] = None,
    mandatory_reason: str = "",
    online_mode: Optional[str] = "offline",
    location: str = "227 Nguyễn Văn Cừ",
    estimated_travel_min: int = 10,
    nearest_slack_min: Optional[int] = 45,
    in_exam_week: bool = False,
    f_pref: Optional[float] = 1.0,
) -> ScoredCandidate:
    w = weights or ScoringWeights(0.40, 0.25, 0.20, 0.15)
    dl = (
        effective_deadline
        if effective_deadline is not None
        else (datetime(2026, 4, 10, 18, 0, tzinfo=TZ) if days_to_deadline is not None else None)
    )
    ev = EventNormalized(
        event_id=event_id,
        title=title,
        online_mode=online_mode,
        location=location,
    )
    ce = CreditEstimate(
        event_id=event_id,
        rubric_item_id=rubric_item_id,
        group_id=group_id,
        is_credit_eligible=(effective_points > 0.0),
        expected_points=expected_points,
        min_points=effective_points,
        max_points=expected_points,
        effective_points=effective_points,
        capped_by=capped_by,
        source=credit_source,
    )
    mi = MandatoryPenaltyInfo(
        is_mandatory=is_mandatory,
        penalty_if_missed=penalty_if_missed,
        reason=mandatory_reason,
    )
    cand = EligibleCandidate(
        event=ev,
        classification={
            "status": "PREDICTED",
            "predicted_group_id": group_id,
            "predicted_criterion_ref": rubric_item_id,
            "predicted_criterion_name": "Hoạt động chính trị - xã hội",
        },
        event_vec=event_vec,
        rubric_item_id=rubric_item_id,
        parent_group_id=group_id,
        credit_estimate=ce,
        mandatory_info=mi,
        conflict_result=ConflictCheckResult(has_conflict=False),
        estimated_travel_min=estimated_travel_min,
        effective_deadline=dl,
    )
    fit_res = DemoFitAssessment(
        fit_score=fit,
        has_conflict=False,
        in_exam_week=in_exam_week,
        estimated_travel_min=estimated_travel_min,
        nearest_slack_min=nearest_slack_min,
        sub_scores={"f_pref": f_pref} if f_pref is not None else {},
    )
    total = round(
        w.w1_gain * gain
        + w.w2_interest * interest
        + w.w3_fit * fit
        + w.w4_urgency * urgency
        + penalty,
        6,
    )
    se = ScoredEvent(
        event_id=event_id,
        score_total=total,
        gain=gain,
        interest=interest,
        fit=fit,
        urgency=urgency,
        penalty=penalty,
        weights=w,
        rubric_item_id=rubric_item_id,
        parent_group_id=group_id,
    )
    return ScoredCandidate(
        scored_event=se,
        candidate=cand,
        fit_assessment=fit_res,
        interest_cos_raw=interest_cos_raw,
        days_to_deadline=days_to_deadline,
        gain_details={"group_gap_points": group_gap_points} if effective_points > 0 else {},
    )


class TestSharePrioRankAndPriority:
    def test_share_excludes_penalty_on_mandatory_event(self) -> None:
        w = ScoringWeights(0.40, 0.25, 0.20, 0.15)
        sc_mand = _make_scored_candidate(
            "mand_1",
            gain=0.0,
            interest=0.2,
            fit=0.8,
            urgency=0.6,
            penalty=1.0,
            weights=w,
            is_mandatory=True,
            penalty_if_missed=-20.0,
            mandatory_reason="Bắt buộc 6.4",
            effective_points=0.0,
            group_id="P",
            rubric_item_id="6.4",
        )
        traces = build_score_traces([sc_mand])
        tr = traces[0]
        assert sc_mand.score_trace is tr

        c_gain = 0.40 * 0.0
        c_int = 0.25 * 0.2
        c_fit = 0.20 * 0.8
        c_urg = 0.15 * 0.6
        denom = c_gain + c_int + c_fit + c_urg  # penalty=1.0 MUST be excluded

        assert tr.raw["penalty"] == pytest.approx(1.0)
        assert set(tr.contrib.keys()) == {"gain", "interest", "fit", "urgency"}
        assert set(tr.share.keys()) == {"gain", "interest", "fit", "urgency"}
        assert sum(tr.share.values()) == pytest.approx(1.0, abs=1e-9)
        assert tr.share["gain"] == pytest.approx(c_gain / denom)
        assert tr.share["interest"] == pytest.approx(c_int / denom)
        assert tr.share["fit"] == pytest.approx(c_fit / denom)
        assert tr.share["urgency"] == pytest.approx(c_urg / denom)

    def test_share_is_zero_when_all_four_contribs_zero_even_with_penalty(self) -> None:
        sc = _make_scored_candidate(
            "zero_all",
            gain=0.0,
            interest=0.0,
            fit=0.0,
            urgency=0.0,
            penalty=1.0,
            is_mandatory=True,
            effective_points=0.0,
        )
        tr = build_score_traces([sc])[0]
        assert tr.share == {"gain": 0.0, "interest": 0.0, "fit": 0.0, "urgency": 0.0}

    def test_prio_rank_tie_break_order_gain_interest_fit_urgency(self) -> None:
        # 4-way tie -> gain > interest > fit > urgency
        sc_all_tie = _make_scored_candidate("e1", weights=ScoringWeights(0.25, 0.25, 0.25, 0.25))
        tr = build_score_traces([sc_all_tie])[0]
        assert tr.prio_rank == {"gain": 1, "interest": 2, "fit": 3, "urgency": 4}
        assert tr.is_high_priority == {"gain": True, "interest": True, "fit": True, "urgency": True}

        # Partial tie: interest == fit == 0.30, gain == urgency == 0.20
        sc_partial = _make_scored_candidate("e2", weights=ScoringWeights(0.20, 0.30, 0.30, 0.20))
        tr2 = build_score_traces([sc_partial])[0]
        assert tr2.prio_rank == {"interest": 1, "fit": 2, "gain": 3, "urgency": 4}
        assert tr2.is_high_priority == {"gain": False, "interest": True, "fit": True, "urgency": False}

        # Custom high_priority_min_weight threshold
        tr3 = build_score_traces(
            [_make_scored_candidate("e3", weights=ScoringWeights(0.40, 0.25, 0.20, 0.15))],
            explain_config={"high_priority_min_weight": 0.30},
        )[0]
        assert tr3.is_high_priority == {"gain": True, "interest": False, "fit": False, "urgency": False}


class TestLevelAndPercentileRules:
    def test_percentile_mode_on_large_spread_pool(self) -> None:
        # 6 candidates with distinct gain scores spanning 0.10..0.60 (span=0.50 >= 0.05, N=6 >= 5)
        gains = [0.10, 0.20, 0.30, 0.40, 0.50, 0.60]
        cands = [_make_scored_candidate(f"e{i}", gain=g) for i, g in enumerate(gains)]
        traces = build_score_traces(cands)

        # Expected pct = (idx + 0.5) / 6: 0.0833, 0.25, 0.4167, 0.5833, 0.75, 0.9167
        expected_levels = ["low", "low", "mid", "mid", "high", "high"]
        for idx, (tr, exp_lvl) in enumerate(zip(traces, expected_levels)):
            assert tr.pct["gain"] == pytest.approx((idx + 0.5) / 6.0)
            assert tr.level["gain"] == exp_lvl

    def test_percentile_ties_formula(self) -> None:
        # 6 candidates: [0.10, 0.30, 0.30, 0.30, 0.50, 0.80]
        # For 0.30: n_less=1, n_equal=3 -> pct = (1 + 1.5) / 6 = 2.5 / 6 = 0.416667 -> mid
        gains = [0.10, 0.30, 0.30, 0.30, 0.50, 0.80]
        cands = [_make_scored_candidate(f"e{i}", gain=g) for i, g in enumerate(gains)]
        traces = build_score_traces(cands)
        for idx in (1, 2, 3):
            assert traces[idx].pct["gain"] == pytest.approx(2.5 / 6.0)
            assert traces[idx].level["gain"] == "mid"

    def test_small_pool_under_5_uses_absolute_thresholds(self) -> None:
        # N=4 < 5: [0.25, 0.50, 0.72, 0.90]
        # Under percentile, 0.72 would have pct = 2.5/4 = 0.625 (mid),
        # but absolute threshold >= 0.70 makes it "high"!
        fits = [0.25, 0.50, 0.72, 0.90]
        cands = [_make_scored_candidate(f"e{i}", fit=f) for i, f in enumerate(fits)]
        traces = build_score_traces(cands)
        assert [t.level["fit"] for t in traces] == ["low", "mid", "high", "high"]
        assert traces[2].pct["fit"] == pytest.approx(2.5 / 4.0)

    def test_small_span_under_0_05_uses_absolute_thresholds(self) -> None:
        # N=6 >= 5, but span = 0.03 < 0.05
        high_cands = [_make_scored_candidate(f"h{i}", fit=0.88 + 0.006 * i) for i in range(6)]
        mid_cands = [_make_scored_candidate(f"m{i}", fit=0.48 + 0.006 * i) for i in range(6)]
        low_cands = [_make_scored_candidate(f"l{i}", fit=0.20 + 0.006 * i) for i in range(6)]

        assert all(t.level["fit"] == "high" for t in build_score_traces(high_cands))
        assert all(t.level["fit"] == "mid" for t in build_score_traces(mid_cands))
        assert all(t.level["fit"] == "low" for t in build_score_traces(low_cands))

    def test_floor_low_0_05_overrides_percentile_and_uniform_zero_pool(self) -> None:
        # Case 1: All 6 events have urgency=0.0 -> pct=0.50, but floor_low forces "low" (never "mid")
        zero_pool = [_make_scored_candidate(f"u{i}", urgency=0.0) for i in range(6)]
        traces_zero = build_score_traces(zero_pool)
        for tr in traces_zero:
            assert tr.pct["urgency"] == pytest.approx(0.50)
            assert tr.level["urgency"] == "low"

        # Case 2: Large span (0.85) with 5 events at 0.05 (pct = 2.5/6 = 0.4167 -> would be "mid")
        # and 1 event at 0.90 -> the 5 events at <= 0.05 MUST be forced to "low"
        mixed = [_make_scored_candidate(f"m{i}", urgency=0.05) for i in range(5)]
        mixed.append(_make_scored_candidate("m5", urgency=0.90))
        traces_mixed = build_score_traces(mixed)
        for tr in traces_mixed[:5]:
            assert tr.pct["urgency"] == pytest.approx(2.5 / 6.0)
            assert tr.level["urgency"] == "low"
        assert traces_mixed[5].level["urgency"] == "high"

    def test_missing_default_marks_na_and_excludes_from_valid_pool(self) -> None:
        # 6 candidates: 2 missing deadline -> N_valid = 4 (< 5, triggers absolute fallback!)
        # 4 valid urgencies: [0.25, 0.50, 0.72, 0.90]
        cands = [
            _make_scored_candidate("v0", urgency=0.25, days_to_deadline=7.0),
            _make_scored_candidate("v1", urgency=0.50, days_to_deadline=3.5),
            _make_scored_candidate("v2", urgency=0.72, days_to_deadline=1.6),
            _make_scored_candidate("v3", urgency=0.90, days_to_deadline=0.5),
            _make_scored_candidate("na1", urgency=0.20, days_to_deadline=None, interest_cos_raw=None),
            _make_scored_candidate("na2", urgency=0.20, days_to_deadline=None),
        ]
        profile = DemoUserProfile(user_vec=[1.0] + [0.0] * 7)
        traces = build_score_traces(cands, profile=profile)

        # Valid 4 use N_valid=4 -> absolute fallback -> 0.72 is "high"
        assert [traces[i].level["urgency"] for i in range(4)] == ["low", "mid", "high", "high"]
        assert traces[2].pct["urgency"] == pytest.approx(2.5 / 4.0)

        # Missing deadline -> na & pct=None
        assert traces[4].is_missing_default["urgency"] is True
        assert traces[4].level["urgency"] == "na"
        assert traces[4].pct["urgency"] is None
        assert traces[5].is_missing_default["urgency"] is True
        assert traces[5].level["urgency"] == "na"
        assert traces[5].pct["urgency"] is None

        # Missing interest_cos_raw -> na & pct=None
        assert traces[4].is_missing_default["interest"] is True
        assert traces[4].level["interest"] == "na"
        assert traces[4].pct["interest"] is None

        # user_vec=None marks interest as missing default for all candidates
        no_vec_profile = DemoUserProfile(user_vec=None)
        traces_no_vec = build_score_traces(cands[:2], profile=no_vec_profile)
        for tr in traces_no_vec:
            assert tr.is_missing_default["interest"] is True
            assert tr.level["interest"] == "na"
            assert tr.pct["interest"] is None


class TestC4MultiSourceInterestAttribution:
    """Verify §3.3 & §9.1 item 3 C4 Interest source separation and similar_event lookup."""

    CAL_RANGE = InterestCalibrationRange(c_min=0.72, c_max=0.90, mode="fixed", sample_count=100)
    CHIPS_CFG = {
        "ai_tech": {"label": "AI & Công nghệ", "text": "AI ML"},
        "volunteering": {"label": "Tình nguyện & Cộng đồng", "text": "Volunteering"},
    }

    def test_chip_source_selected_when_chip_cos_highest(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        chip_cache = {
            "ai_tech": _unit_vec_with_cos(0.88, axis=1),      # scaled = 0.8889
            "volunteering": _unit_vec_with_cos(0.75, axis=2),  # scaled = 0.1667
        }
        u_learned = _unit_vec_with_cos(0.82, axis=3)           # scaled = 0.5556
        u_free_text = _unit_vec_with_cos(0.80, axis=4)         # scaled = 0.4444

        profile = DemoUserProfile(interest_chips=["ai_tech", "volunteering"], user_vec=ev_vec)
        sc = _make_scored_candidate("e_chip", event_vec=ev_vec, interest_cos_raw=0.86)

        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache=chip_cache,
            u_learned=u_learned,
            u_free_text=u_free_text,
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "chip"
        assert ie["best_chip_id"] == "ai_tech"
        assert ie["best_chip_label"] == "AI & Công nghệ"
        assert ie["source_cosines"]["chip"] == pytest.approx(0.88, abs=1e-5)
        assert ie["source_cosines"]["learned"] == pytest.approx(0.82, abs=1e-5)
        assert ie["source_cosines"]["free_text"] == pytest.approx(0.80, abs=1e-5)

    def test_learned_wins_over_chip_and_weak_chip_cleared_below_min_source_scaled(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        # chip cos=0.76 -> scaled=(0.76-0.72)/0.18 = 0.2222 < 0.35 -> MUST clear best_chip_id & label!
        chip_cache = {"ai_tech": _unit_vec_with_cos(0.76, axis=1)}
        # learned cos=0.86 -> scaled=0.7778 >= 0.35 -> interest_source MUST be "learned"
        u_learned = _unit_vec_with_cos(0.86, axis=2)

        assert scale_interest_clipped_minmax(0.76, self.CAL_RANGE) < 0.35
        assert scale_interest_clipped_minmax(0.86, self.CAL_RANGE) >= 0.35

        profile = DemoUserProfile(interest_chips=["ai_tech"], user_vec=ev_vec)
        sc = _make_scored_candidate("e_learned", event_vec=ev_vec, interest_cos_raw=0.83)

        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache=chip_cache,
            u_learned=u_learned,
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "learned"
        assert ie["best_chip_id"] is None
        assert ie["best_chip_label"] is None
        # Raw chip cosine is still preserved in source_cosines for audit/debug
        assert ie["source_cosines"]["chip"] == pytest.approx(0.76, abs=1e-5)
        assert ie["source_cosines"]["learned"] == pytest.approx(0.86, abs=1e-5)

    def test_learned_wins_even_when_chip_also_above_threshold(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        chip_cache = {"ai_tech": _unit_vec_with_cos(0.80, axis=1)}   # scaled = 0.444 >= 0.35
        u_learned = _unit_vec_with_cos(0.87, axis=2)                 # scaled = 0.833 >= 0.35

        profile = DemoUserProfile(interest_chips=["ai_tech"], user_vec=ev_vec)
        sc = _make_scored_candidate("e_l2", event_vec=ev_vec)

        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache=chip_cache,
            u_learned=u_learned,
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "learned"
        # Chip passed min_source_scaled, so its label remains available
        assert ie["best_chip_id"] == "ai_tech"
        assert ie["best_chip_label"] == "AI & Công nghệ"

    def test_free_text_source_selected(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        chip_cache = {"ai_tech": _unit_vec_with_cos(0.75, axis=1)}   # scaled < 0.35
        u_free_text = _unit_vec_with_cos(0.87, axis=3)               # scaled = 0.833 >= 0.35

        profile = DemoUserProfile(interest_chips=["ai_tech"], user_vec=ev_vec)
        sc = _make_scored_candidate("e_ft", event_vec=ev_vec)

        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache=chip_cache,
            u_free_text=u_free_text,
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "free_text"
        assert ie["best_chip_id"] is None
        assert ie["best_chip_label"] is None
        assert ie["source_cosines"]["free_text"] == pytest.approx(0.87, abs=1e-5)

    def test_profile_fallback_when_all_sources_below_min_source_scaled(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        chip_cache = {"ai_tech": _unit_vec_with_cos(0.74, axis=1)}   # scaled = 0.111 < 0.35
        u_learned = _unit_vec_with_cos(0.76, axis=2)                 # scaled = 0.222 < 0.35
        u_free_text = _unit_vec_with_cos(0.77, axis=3)               # scaled = 0.278 < 0.35

        profile = DemoUserProfile(interest_chips=["ai_tech"], user_vec=ev_vec)
        sc = _make_scored_candidate("e_weak", event_vec=ev_vec)

        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache=chip_cache,
            u_learned=u_learned,
            u_free_text=u_free_text,
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "profile"
        assert ie["best_chip_id"] is None
        assert ie["best_chip_label"] is None

    def test_source_tie_break_chip_over_learned_over_free_text(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        v_same = _unit_vec_with_cos(0.85, axis=1)
        profile = DemoUserProfile(interest_chips=["ai_tech"], user_vec=ev_vec)

        # 3-way tie -> chip wins
        sc1 = _make_scored_candidate("t1", event_vec=ev_vec)
        tr1 = build_score_traces(
            [sc1],
            profile=profile,
            cal_range=self.CAL_RANGE,
            interest_chips_config=self.CHIPS_CFG,
            chip_vec_cache={"ai_tech": v_same},
            u_learned=v_same,
            u_free_text=v_same,
        )[0]
        assert tr1.evidence["interest"]["interest_source"] == "chip"

        # 2-way tie (learned vs free_text) -> learned wins
        sc2 = _make_scored_candidate("t2", event_vec=ev_vec)
        tr2 = build_score_traces(
            [sc2],
            profile=DemoUserProfile(interest_chips=[], user_vec=ev_vec),
            cal_range=self.CAL_RANGE,
            u_learned=v_same,
            u_free_text=v_same,
        )[0]
        assert tr2.evidence["interest"]["interest_source"] == "learned"

    def test_similar_event_lookup_prefers_joined_skips_self_and_truncates_60_chars(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        long_title = (
            "Chiến dịch Xuân Tình Nguyện HCMUS 2026 cấp Trường hỗ trợ cộng đồng vùng sâu vùng xa"
        )
        assert len(long_title) > 60
        exact_60_title = "A" * 60

        # Candidate is also in saved_event_ids -> must NOT self-match!
        sc = _make_scored_candidate("cand_1", title="Current event", event_vec=ev_vec)

        past_both = RecommendationCandidateInput(
            event=EventNormalized(event_id="past_both", title=long_title),
            classification={"status": "PREDICTED"},
            event_vec=_unit_vec_with_cos(0.91, axis=2),
        )
        past_saved_lower = RecommendationCandidateInput(
            event=EventNormalized(event_id="past_saved", title="Sự kiện đã lưu thấp hơn"),
            classification={"status": "PREDICTED"},
            event_vec=_unit_vec_with_cos(0.84, axis=3),
        )
        past_below_thresh = RecommendationCandidateInput(
            event=EventNormalized(event_id="past_low", title="Quá xa"),
            classification={"status": "PREDICTED"},
            event_vec=_unit_vec_with_cos(0.79, axis=4),
        )

        # Case 1: past_both is in BOTH saved & participated -> prefers "joined" and truncates to <= 60 with "…"
        tr = build_score_traces(
            [sc],
            profile=DemoUserProfile(interest_chips=[], user_vec=ev_vec),
            cal_range=self.CAL_RANGE,
            u_learned=_unit_vec_with_cos(0.88, axis=1),
            saved_event_ids=["cand_1", "past_both", "past_saved"],
            participated_event_ids=["past_both"],
            event_lookup=[past_both, past_saved_lower, past_below_thresh],
        )[0]
        ie = tr.evidence["interest"]
        assert ie["interest_source"] == "learned"
        assert ie["similar_event_id"] == "past_both"
        assert ie["similar_action"] == "joined"
        assert ie["similar_event_cos"] == pytest.approx(0.91, abs=1e-5)
        assert ie["similar_title"] is not None
        assert len(ie["similar_title"]) <= 60
        assert ie["similar_title"].endswith("…")

        # Case 2: exact 60-char title is NOT truncated and has no "…"
        sc2 = _make_scored_candidate("cand_2", event_vec=ev_vec)
        tr2 = build_score_traces(
            [sc2],
            profile=DemoUserProfile(interest_chips=[], user_vec=ev_vec),
            cal_range=self.CAL_RANGE,
            saved_event_ids=["past_60"],
            event_lookup={"past_60": {"title": exact_60_title, "event_vec": _unit_vec_with_cos(0.85, axis=2)}},
        )[0]
        ie2 = tr2.evidence["interest"]
        assert ie2["similar_event_id"] == "past_60"
        assert ie2["similar_action"] == "save"
        assert ie2["similar_title"] == exact_60_title
        assert not ie2["similar_title"].endswith("…")

        # Case 3: only past event below min_similar_event_cos (0.80) -> all similar_* are None
        sc3 = _make_scored_candidate("cand_3", event_vec=ev_vec)
        tr3 = build_score_traces(
            [sc3],
            profile=DemoUserProfile(interest_chips=[], user_vec=ev_vec),
            cal_range=self.CAL_RANGE,
            saved_event_ids=["past_low"],
            event_lookup={"past_low": past_below_thresh},
        )[0]
        ie3 = tr3.evidence["interest"]
        assert ie3["similar_event_id"] is None
        assert ie3["similar_action"] is None
        assert ie3["similar_event_cos"] is None
        assert ie3["similar_title"] is None


class TestEvidenceFieldsAndScorerIntegration:
    def test_evidence_sections_and_to_dict_serialization(self) -> None:
        shortfall = GroupShortfall(
            current_by_group={"C3": 10.0},
            remaining_cap_by_group={"C3": 10.0},
            target_gap_by_group={"C3": 12.0},
            current_total=57.0,
            target_total=85.0,
        )
        sc = _make_scored_candidate(
            "ev_full",
            gain=0.33,
            interest=0.80,
            fit=0.92,
            urgency=0.65,
            group_id="C3",
            rubric_item_id="3.1",
            effective_points=4.0,
            expected_points=5.0,
            credit_source="explicit",
            capped_by=None,
            group_gap_points=12.0,
            online_mode="hybrid",
            location="Hội trường I",
            estimated_travel_min=10,
            nearest_slack_min=60,
            in_exam_week=True,
            f_pref=0.7,
            days_to_deadline=2.5,
            effective_deadline=datetime(2026, 4, 3, 20, 0, tzinfo=TZ),
        )
        # Before build_score_traces, to_dict omits score_trace cleanly
        assert "score_trace" not in sc.to_dict()

        tr = build_score_traces([sc], shortfall=shortfall)[0]
        assert isinstance(tr, ScoreTrace)

        ev_g = tr.evidence["gain"]
        assert ev_g["effective_points"] == 4.0
        assert ev_g["expected_points"] == 5.0
        assert ev_g["rubric_item_id"] == "3.1"
        assert ev_g["group_id"] == "C3"
        assert ev_g["credit_source"] == "explicit"
        assert ev_g["group_gap_points"] == 12.0
        assert ev_g["remaining_cap_group"] == 10.0

        ev_f = tr.evidence["fit"]
        assert ev_f["online_mode"] == "hybrid"
        assert ev_f["estimated_travel_min"] == 10
        assert ev_f["nearest_slack_min"] == 60
        assert ev_f["in_exam_week"] is True
        assert ev_f["f_pref"] == 0.7
        assert ev_f["location"] == "Hội trường I"

        ev_u = tr.evidence["urgency"]
        assert ev_u["days_to_deadline"] == 2.5
        assert ev_u["deadline_date"] == "03/04/2026"

        ev_m = tr.evidence["mandatory"]
        assert ev_m["is_mandatory"] is False
        assert ev_m["penalty_if_missed"] is None

        d = sc.to_dict()
        assert "score_trace" in d
        assert d["score_trace"]["evidence"]["gain"]["remaining_cap_group"] == 10.0
        assert d["score_trace"]["evidence"]["urgency"]["deadline_date"] == "03/04/2026"

    def test_multi_criteria_scorer_attaches_score_trace_without_altering_p6_scores(self) -> None:
        scorer = MultiCriteriaScorer()
        credit_provider = DemoCreditProvider()
        sched = DemoScheduleProvider.from_preset("light_schedule")
        ref_now = datetime(2026, 4, 1, 8, 0, tzinfo=TZ)

        u_vec = [1.0] + [0.0] * 7
        profile = DemoUserProfile(
            interest_chips=["ai_tech"],
            user_vec=u_vec,
            current_by_group={"C1": 20.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
            target_by_group={"C1": 25.0, "C2": 18.0, "C3": 22.0, "C4": 20.0, "C5": 0.0},
            reference_now=ref_now.isoformat(),
        )
        ledger = credit_provider.build_ledger_from_group_totals(
            profile.current_by_group,
            target_total=profile.target_total,
            target_by_group=profile.target_by_group,
        )
        shortfall = credit_provider.compute_group_shortfall(ledger)

        sample_emb = np.asarray(
            [
                _unit_vec_with_cos(0.72, axis=1),
                _unit_vec_with_cos(0.90, axis=1),
            ],
            dtype=np.float32,
        )

        ev = EventNormalized(
            event_id="e_int_1",
            title="Hội thảo AI 2026",
            start_datetime="2026-04-05T14:00:00+07:00",
            end_datetime="2026-04-05T16:00:00+07:00",
            reg_end_datetime="2026-04-03T08:00:00+07:00",
            online_mode="online",
        )
        ce = CreditEstimate(
            event_id="e_int_1",
            rubric_item_id="1.6",
            group_id="C1",
            is_credit_eligible=True,
            expected_points=5.0,
            min_points=5.0,
            max_points=5.0,
            effective_points=5.0,
            source="rule",
        )
        elig = EligibleCandidate(
            event=ev,
            classification={
                "status": "PREDICTED",
                "predicted_group_id": "C1",
                "predicted_criterion_ref": "1.6",
                "predicted_criterion_name": "Hội thảo khoa học",
            },
            event_vec=_unit_vec_with_cos(0.86, axis=1),
            rubric_item_id="1.6",
            parent_group_id="C1",
            credit_estimate=ce,
            mandatory_info=MandatoryPenaltyInfo(is_mandatory=False),
            conflict_result=ConflictCheckResult(has_conflict=False),
            estimated_travel_min=0,
            effective_deadline=datetime(2026, 4, 3, 8, 0, tzinfo=TZ),
        )

        # Backward-compatible call (without optional C4 kwargs)
        scored_plain, _ = scorer.score_candidates(
            [elig],
            profile=profile,
            schedule_provider=sched,
            credit_provider=credit_provider,
            shortfall=shortfall,
            sample_embeddings=sample_emb,
            reference_now=ref_now,
        )
        assert len(scored_plain) == 1
        assert scored_plain[0].score_trace is not None
        assert scored_plain[0].reasoning["headline"]  # legacy reasoning intact
        assert scored_plain[0].score_trace.evidence["gain"]["remaining_cap_group"] == pytest.approx(
            shortfall.remaining_cap_by_group["C1"]
        )

        # Full C4 call with chip_vec_cache
        scored_c4, _ = scorer.score_candidates(
            [elig],
            profile=profile,
            schedule_provider=sched,
            credit_provider=credit_provider,
            shortfall=shortfall,
            sample_embeddings=sample_emb,
            reference_now=ref_now,
            chip_vec_cache={"ai_tech": _unit_vec_with_cos(0.86, axis=1)},
        )
        # Scores & legacy reasoning MUST be identical regardless of C4 trace kwargs (D-P8-2 & D-P8-3)
        assert scored_c4[0].scored_event == scored_plain[0].scored_event
        assert scored_c4[0].reasoning == scored_plain[0].reasoning
        assert scored_c4[0].score_trace is not None
        assert scored_c4[0].score_trace.evidence["interest"]["interest_source"] == "chip"
        assert scored_c4[0].score_trace.evidence["interest"]["best_chip_label"] == "CNTT, AI & Công nghệ số"

    def test_build_score_traces_preserves_module4_fit_assessment_evidence(self) -> None:
        from src.schedule.engine import FitAssessment as Module4FitAssessment

        sc = _make_scored_candidate("e_m4", gain=0.70, interest=0.65, fit=0.85, urgency=0.40)
        sc.fit_assessment = Module4FitAssessment(
            fit_score=0.85,
            has_conflict=False,
            in_exam_week=False,
            estimated_travel_min=15,
            nearest_slack_min=45,
            sub_scores={"f_travel": 0.85, "f_slack": 0.90, "f_pref": 1.0, "f_exam": 1.0},
        )
        traces = build_score_traces([sc])
        fit_ev = traces[0].evidence["fit"]
        assert fit_ev["f_pref"] == pytest.approx(1.0)
        assert fit_ev["nearest_slack_min"] == 45
        assert fit_ev["estimated_travel_min"] == 15

    def test_build_score_traces_collects_all_matched_profile_tags(self) -> None:
        ev_vec = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        sc = _make_scored_candidate(
            "e_tags",
            gain=0.60,
            interest=0.80,
            fit=0.85,
            urgency=0.40,
            event_vec=ev_vec,
        )
        sc.candidate.event.metadata["format"] = ["workshop", "offline"]
        profile = DemoUserProfile(
            interest_chips=["it_ai", "academic_nckh", "sports_games"],
            format_chips=["fmt_workshop", "fmt_online"],
            user_vec=ev_vec,
        )
        chip_cache = {
            "it_ai": _unit_vec_with_cos(0.88, axis=1),         # scaled = 0.889 >= 0.35
            "academic_nckh": _unit_vec_with_cos(0.82, axis=2), # scaled = 0.556 >= 0.35
            "sports_games": _unit_vec_with_cos(0.74, axis=3),  # scaled = 0.111 < 0.35
        }
        tr = build_score_traces(
            [sc],
            profile=profile,
            cal_range=InterestCalibrationRange(c_min=0.72, c_max=0.90, mode="fixed_fallback", sample_count=0),
            chip_vec_cache=chip_cache,
        )[0]
        matched = tr.evidence["interest"]["matched_chips"]
        labels = [m["label"] for m in matched]
        assert labels == [
            "CNTT, AI & Công nghệ số",
            "Học thuật, NCKH & Học bổng",
            "Workshop / Tập huấn",
        ]
        assert [m["kind"] for m in matched] == ["topic", "topic", "format"]
        serialized = sc.to_dict()
        assert [m["label"] for m in serialized["matched_profile_tags"]] == labels
