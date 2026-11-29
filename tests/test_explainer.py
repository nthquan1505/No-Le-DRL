"""Unit tests for P8 EXPLAIN v3.1 Core Engine (`src/recommendation/explainer.py`, §9.1 #4)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from src.recommendation.demo_module4 import DemoFitAssessment
from src.recommendation.demo_module6 import MandatoryPenaltyInfo
from src.recommendation.explain_smoother import ExplainSmoother, SmoothConfig
from src.recommendation.explainer import Explainer
from src.recommendation.filter import DroppedCandidate, EligibleCandidate
from src.recommendation.schedule_adapter import ConflictCheckResult
from src.recommendation.scoring import ScoreTrace, ScoredCandidate
from src.recommendation.selector import SelectedCandidate, SelectionTrace
from src.recommendation.user_profile import AttributionEntry
from src.schemas import CreditEstimate, DropReason, EventNormalized, ScoredEvent, ScoringWeights

_NUM_OR_DATE_RE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}|\d+(?:\.\d+)?")
_FORBIDDEN_RANK_TERMS = ("rank_declared", "rank_delta", "hạng #", "từ hạng")


# -----------------------------------------------------------------------------
# Helpers to build clean synthetic candidates & traces
# -----------------------------------------------------------------------------


def _make_selected(
    *,
    event_id: str,
    title: str = "Hội thảo công nghệ HCMUS",
    slot_type: str = "relevance",
    exploration_is_unseen_group: Optional[bool] = None,
    weights: Optional[ScoringWeights] = None,
    raw: Optional[Dict[str, float]] = None,
    share: Optional[Dict[str, float]] = None,
    level: Optional[Dict[str, str]] = None,
    is_missing_default: Optional[Dict[str, bool]] = None,
    gain_ev: Optional[Dict[str, Any]] = None,
    interest_ev: Optional[Dict[str, Any]] = None,
    fit_ev: Optional[Dict[str, Any]] = None,
    urgency_ev: Optional[Dict[str, Any]] = None,
    mandatory_ev: Optional[Dict[str, Any]] = None,
) -> SelectedCandidate:
    w = weights or ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    raw_d = {
        "gain": 0.70,
        "interest": 0.65,
        "fit": 0.80,
        "urgency": 0.40,
        "penalty": 0.0,
        **(raw or {}),
    }
    w_map = {
        "w1_gain": w.w1_gain,
        "w2_interest": w.w2_interest,
        "w3_fit": w.w3_fit,
        "w4_urgency": w.w4_urgency,
    }
    contrib = {
        "gain": w.w1_gain * raw_d["gain"],
        "interest": w.w2_interest * raw_d["interest"],
        "fit": w.w3_fit * raw_d["fit"],
        "urgency": w.w4_urgency * raw_d["urgency"],
    }
    denom = sum(contrib.values()) or 1.0
    share_d = share or {k: contrib[k] / denom for k in contrib}
    level_d = {
        "gain": "mid",
        "interest": "mid",
        "fit": "mid",
        "urgency": "mid",
        **(level or {}),
    }
    missing_d = {
        "gain": False,
        "interest": False,
        "fit": False,
        "urgency": False,
        **(is_missing_default or {}),
    }

    g_ev = {
        "effective_points": 5.0,
        "expected_points": 5.0,
        "rubric_item_id": "3.1",
        "group_id": "C3",
        "criterion_name": "Hoạt động văn hóa xã hội",
        "credit_source": "explicit",
        "capped_by": None,
        "group_gap_points": 8.0,
        "remaining_cap_group": 12.0,
        **(gain_ev or {}),
    }
    i_ev = {
        "cos_raw": 0.85,
        "interest_source": "chip",
        "source_cosines": {"chip": 0.86, "learned": None, "free_text": None},
        "best_chip_id": "ai_tech",
        "best_chip_label": "AI & Công nghệ",
        "similar_event_id": None,
        "similar_title": None,
        "similar_action": None,
        "similar_event_cos": None,
        **(interest_ev or {}),
    }
    f_ev = {
        "online_mode": "offline",
        "estimated_travel_min": 10,
        "nearest_slack_min": 60,
        "in_exam_week": False,
        "f_pref": 0.85,
        "location": "Cơ sở 1",
        **(fit_ev or {}),
    }
    u_ev = {
        "days_to_deadline": 5.0,
        "deadline_date": "15/04/2026",
        **(urgency_ev or {}),
    }
    m_ev = {
        "is_mandatory": False,
        "penalty_if_missed": None,
        "reason": None,
        **(mandatory_ev or {}),
    }

    trace = ScoreTrace(
        raw=raw_d,
        weights=w_map,
        contrib=contrib,
        share=share_d,
        prio_rank={"gain": 1, "interest": 2, "fit": 3, "urgency": 4},
        is_high_priority={
            "gain": w.w1_gain >= 0.25,
            "interest": w.w2_interest >= 0.25,
            "fit": w.w3_fit >= 0.25,
            "urgency": w.w4_urgency >= 0.25,
        },
        level=level_d,
        pct={k: (None if missing_d[k] else 0.5) for k in contrib},
        is_missing_default=missing_d,
        evidence={
            "gain": g_ev,
            "interest": i_ev,
            "fit": f_ev,
            "urgency": u_ev,
            "mandatory": m_ev,
        },
    )

    event = EventNormalized(
        event_id=event_id,
        title=title,
        online_mode=f_ev["online_mode"],
        location=f_ev["location"],
    )
    eligible = EligibleCandidate(
        event=event,
        classification={"status": "PREDICTED", "predicted_criterion_name": g_ev["criterion_name"]},
        event_vec=None,
        rubric_item_id=g_ev["rubric_item_id"],
        parent_group_id=g_ev["group_id"],
        credit_estimate=CreditEstimate(
            event_id=event_id,
            rubric_item_id=g_ev["rubric_item_id"],
            group_id=g_ev["group_id"],
            min_points=float(g_ev["expected_points"]),
            max_points=float(g_ev["expected_points"]),
            expected_points=float(g_ev["expected_points"]),
            effective_points=float(g_ev["effective_points"]),
            capped_by=g_ev["capped_by"],
            source=str(g_ev["credit_source"]),
            is_credit_eligible=True,
        ),
        mandatory_info=MandatoryPenaltyInfo(
            is_mandatory=bool(m_ev["is_mandatory"]),
            penalty_if_missed=m_ev["penalty_if_missed"],
            reason=m_ev["reason"],
        ),
        conflict_result=ConflictCheckResult(has_conflict=False),
        estimated_travel_min=int(f_ev["estimated_travel_min"] or 0),
        effective_deadline=None,
    )
    scored_event = ScoredEvent(
        event_id=event_id,
        score_total=sum(contrib.values()) + raw_d["penalty"],
        gain=raw_d["gain"],
        interest=raw_d["interest"],
        fit=raw_d["fit"],
        urgency=raw_d["urgency"],
        penalty=raw_d["penalty"],
        weights=w,
    )
    scored = ScoredCandidate(
        scored_event=scored_event,
        candidate=eligible,
        fit_assessment=DemoFitAssessment(
            fit_score=raw_d["fit"],
            has_conflict=False,
            in_exam_week=bool(f_ev["in_exam_week"]),
            estimated_travel_min=int(f_ev["estimated_travel_min"] or 0),
            nearest_slack_min=f_ev["nearest_slack_min"],
            sub_scores={"f_pref": f_ev["f_pref"]} if f_ev["f_pref"] is not None else {},
        ),
        interest_cos_raw=i_ev["cos_raw"],
        days_to_deadline=u_ev["days_to_deadline"],
        score_trace=trace,
    )
    sel_trace = SelectionTrace(
        slot_type=slot_type,
        is_exploration_slot=(slot_type == "exploration"),
        mmr_rank=1,
        p6_rank=3,
        rank_delta=2,
        relevance_score=scored_event.score_total,
        mmr_score=scored_event.score_total,
        max_redundancy=0.1,
        exploration_is_unseen_group=exploration_is_unseen_group,
    )
    return SelectedCandidate(scored=scored, trace=sel_trace)


def _assert_numeric_grounding(text: str, facts: Dict[str, Any]) -> None:
    """Every number/date appearing in P8 text must be grounded in formatted `facts`."""
    fact_values = [str(v) for v in facts.values() if v is not None]
    for match in _NUM_OR_DATE_RE.findall(text):
        assert any(
            match == fv or match in fv for fv in fact_values
        ), f"Ungrounded number {match!r} in text={text!r}, facts={facts!r}"


# -----------------------------------------------------------------------------
# Tier 1: Banner Tests (§4.2)
# -----------------------------------------------------------------------------


def test_banner_declared_priority_2_and_priority_1() -> None:
    explainer = Explainer()
    w_bal = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    res_bal = explainer.explain_list(
        [],
        current_weights=w_bal,
        declared_weights=w_bal,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={},
    )
    assert res_bal.banner.code == "BANNER.PRIORITY_2+DECLARED"
    assert res_bal.banner.show_reset_button is False
    assert "40%" in res_bal.banner.text and "25%" in res_bal.banner.text
    assert "Cân bằng" in res_bal.banner.text

    # Single high-priority criterion (55/15/15/15) -> PRIORITY_1
    w_pts = ScoringWeights(w1_gain=0.55, w2_interest=0.15, w3_fit=0.15, w4_urgency=0.15)
    res_pts = explainer.explain_list(
        [],
        current_weights=w_pts,
        declared_weights=w_pts,
        weight_preset="need_points",
        preset_label="Cần đủ điểm ĐRL",
        weight_attribution={},
    )
    assert res_pts.banner.code == "BANNER.PRIORITY_1+DECLARED"
    assert "55%" in res_pts.banner.text
    assert res_pts.banner.show_reset_button is False


def test_banner_prioritizes_up_shift_and_filters_same_sign_non_adjust_bucket() -> None:
    explainer = Explainer()
    w_decl = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    # gain dropped -0.08, fit rose +0.07 -> must prioritize UP (fit), NOT DOWN (gain)
    w_now = ScoringWeights(w1_gain=0.32, w2_interest=0.26, w3_fit=0.27, w4_urgency=0.15)
    attribution = {
        # Huge internal 'adjust' must be ignored!
        "adjust": AttributionEntry(acc=[0.0, 0.0, 0.50, 0.0], count=5),
        "manual_override": AttributionEntry(acc=[0.0, 0.0, 0.40, 0.0], count=1),
        # Opposite sign on fit (-0.09) must be ignored for UP shift!
        "dismiss:low_points": AttributionEntry(acc=[0.12, -0.01, -0.09, -0.02], count=4),
        # True same-sign driver for fit (+0.07)
        "dismiss:too_far": AttributionEntry(acc=[-0.04, -0.02, 0.07, -0.01], count=3),
    }

    res = explainer.explain_list(
        [],
        current_weights=w_now,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution=attribution,
    )
    assert res.banner.code == "BANNER.PRIORITY_2+SHIFT_UP.DISMISS"
    assert res.banner.show_reset_button is True
    assert "sự thuận tiện" in res.banner.text
    assert "20%" in res.banner.text and "27%" in res.banner.text
    assert "3" in res.banner.text and "đường đi xa" in res.banner.text


def test_banner_shift_up_learn_with_and_without_title_and_down_and_generic() -> None:
    explainer = Explainer()
    w_decl = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    w_up = ScoringWeights(w1_gain=0.33, w2_interest=0.32, w3_fit=0.20, w4_urgency=0.15)

    # SHIFT_UP.LEARN with example_title
    res_learn = explainer.explain_list(
        [],
        current_weights=w_up,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={
            "learn:save": AttributionEntry(
                acc=[-0.04, 0.07, -0.02, -0.01],
                count=2,
                last_example_event_id="ev_9",
                last_example_title="Workshop AI thực chiến",
            )
        },
    )
    assert res_learn.banner.code == "BANNER.PRIORITY_2+SHIFT_UP.LEARN"
    assert "Workshop AI thực chiến" in res_learn.banner.text
    assert "lưu" in res_learn.banner.text

    # SHIFT_UP.LEARN_NO_TITLE when last_example_title is empty
    res_no_title = explainer.explain_list(
        [],
        current_weights=w_up,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={
            "learn:joined": AttributionEntry(
                acc=[-0.04, 0.07, -0.02, -0.01],
                count=2,
                last_example_title=None,
            )
        },
    )
    assert res_no_title.banner.code == "BANNER.PRIORITY_2+SHIFT_UP.LEARN_NO_TITLE"
    assert "tham gia" in res_no_title.banner.text

    # SHIFT_DOWN.DISMISS (no criterion rose >= 0.05; gain dropped -0.06)
    w_down = ScoringWeights(w1_gain=0.34, w2_interest=0.27, w3_fit=0.22, w4_urgency=0.17)
    res_down_dismiss = explainer.explain_list(
        [],
        current_weights=w_down,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={
            "dismiss:not_interested": AttributionEntry(
                acc=[-0.06, 0.02, 0.02, 0.02], count=2
            )
        },
    )
    assert res_down_dismiss.banner.code == "BANNER.PRIORITY_2+SHIFT_DOWN.DISMISS"
    assert "giảm từ 40% xuống 34%" in res_down_dismiss.banner.text

    # SHIFT_DOWN.LEARN
    res_down_learn = explainer.explain_list(
        [],
        current_weights=w_down,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={
            "learn:click": AttributionEntry(acc=[-0.06, 0.02, 0.02, 0.02], count=5)
        },
    )
    assert res_down_learn.banner.code == "BANNER.PRIORITY_2+SHIFT_DOWN.LEARN"

    # SHIFT_UP.GENERIC (only adjust present -> no eligible attribution bucket)
    res_generic = explainer.explain_list(
        [],
        current_weights=w_up,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={"adjust": AttributionEntry(acc=[0.0, 0.07, 0.0, 0.0], count=1)},
    )
    assert res_generic.banner.code == "BANNER.PRIORITY_2+SHIFT_UP.GENERIC"
    assert res_generic.banner.show_reset_button is True


# -----------------------------------------------------------------------------
# Tier 2: Selection Slots, Priority/Strength, Secondary, Tradeoff (§4.3)
# -----------------------------------------------------------------------------


def test_mandatory_and_exploration_slot_rules_and_exemptions() -> None:
    explainer = Explainer()
    w = ScoringWeights(w1_gain=0.40, w2_interest=0.30, w3_fit=0.20, w4_urgency=0.10)

    # Mandatory event with gain=low (0 pts) & interest=high & fit=high ->
    # 1. primary = SEL_MANDATORY
    # 2. secondary capped at max 1
    # 3. TRADEOFF.GAIN.* skipped (even though w_gain=0.40 and gain level=low!)
    # 4. WARN_MANDATORY_PENALTY deduped
    mand_item = _make_selected(
        event_id="ev_shcd",
        slot_type="mandatory",
        weights=w,
        raw={"gain": 0.0, "interest": 0.90, "fit": 0.95, "urgency": 0.30, "penalty": 0.50},
        share={"gain": 0.0, "interest": 0.45, "fit": 0.45, "urgency": 0.10},
        level={"gain": "low", "interest": "high", "fit": "high", "urgency": "mid"},
        gain_ev={"effective_points": 0.0, "criterion_name": "Tuần Sinh hoạt Công dân"},
        mandatory_ev={"is_mandatory": True, "penalty_if_missed": -10.0, "reason": "SHCD bắt buộc"},
    )

    # Exploration (unseen group) with interest=low (w_interest=0.30) & gain=high & fit=high ->
    # 1. primary = SEL_EXPLORATION.UNSEEN_GROUP
    # 2. secondary capped at max 1
    # 3. TRADEOFF.INTEREST.* skipped!
    exp_unseen = _make_selected(
        event_id="ev_exp_grp",
        slot_type="exploration",
        exploration_is_unseen_group=True,
        weights=w,
        share={"gain": 0.50, "interest": 0.05, "fit": 0.40, "urgency": 0.05},
        level={"gain": "high", "interest": "low", "fit": "high", "urgency": "low"},
        gain_ev={"group_id": "C5"},
    )

    # Exploration (novel topic)
    exp_novel = _make_selected(
        event_id="ev_exp_topic",
        slot_type="exploration",
        exploration_is_unseen_group=False,
        weights=w,
        level={"gain": "mid", "interest": "low", "fit": "mid", "urgency": "mid"},
    )

    out = explainer.explain_list(
        [mand_item, exp_unseen, exp_novel],
        current_weights=w,
        declared_weights=w,
        weight_preset="balanced",
        preset_label="Cân bằng",
    )

    e_mand = out.events["ev_shcd"]
    assert e_mand.primary.code == "SEL_MANDATORY"
    assert "10" in e_mand.primary.text and "-10" not in e_mand.primary.text
    assert len(e_mand.secondary) == 1  # capped at 1 for SEL_MANDATORY
    assert e_mand.tradeoff is None     # TRADEOFF.GAIN.* skipped
    assert all(wi.code != "WARN_MANDATORY_PENALTY" for wi in e_mand.warnings)

    e_unseen = out.events["ev_exp_grp"]
    assert e_unseen.primary.code == "SEL_EXPLORATION.UNSEEN_GROUP"
    assert "C5" in e_unseen.primary.text
    assert len(e_unseen.secondary) == 1  # capped at 1 for SEL_EXPLORATION
    assert e_unseen.tradeoff is None     # TRADEOFF.INTEREST.* skipped

    e_novel = out.events["ev_exp_topic"]
    assert e_novel.primary.code == "SEL_EXPLORATION.NOVEL_TOPIC"
    assert e_novel.tradeoff is None


def test_priority_vs_strength_behavior_suffix_secondary_and_tradeoff() -> None:
    explainer = Explainer()
    w_decl = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    # fit shifted up by +0.08 -> now >= 0.25 AND delta >= 0.05 -> behavior_suffix applies!
    w_now = ScoringWeights(w1_gain=0.34, w2_interest=0.26, w3_fit=0.28, w4_urgency=0.12)

    # Item 1: fit is primary (MATCH_PRIORITY + behavior_suffix), urgency & interest are secondary (max 2), gain is low (TRADEOFF.GAIN.LOW_POINTS)
    item1 = _make_selected(
        event_id="ev_fit_prio",
        weights=w_now,
        share={"gain": 0.05, "interest": 0.25, "fit": 0.50, "urgency": 0.20},
        level={"gain": "low", "interest": "high", "fit": "high", "urgency": "high"},
        gain_ev={"effective_points": 2.0, "group_gap_points": 0.0},
        fit_ev={"online_mode": "online", "estimated_travel_min": 0},
        urgency_ev={"days_to_deadline": 1.5, "deadline_date": "03/04/2026"},
    )

    # Item 2: urgency is primary, but w_urgency=0.12 < 0.25 -> STRENGTH.* (NO behavior_suffix, NO "khớp với ưu tiên")
    item2 = _make_selected(
        event_id="ev_urg_strength",
        weights=w_now,
        share={"gain": 0.10, "interest": 0.10, "fit": 0.10, "urgency": 0.70},
        level={"gain": "low", "interest": "low", "fit": "mid", "urgency": "high"},
        raw={"gain": 0.20, "interest": 0.10, "fit": 0.60, "urgency": 0.95},
        urgency_ev={"days_to_deadline": 1.0, "deadline_date": "02/04/2026"},
    )

    out = explainer.explain_list(
        [item1, item2],
        current_weights=w_now,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
    )

    e1 = out.events["ev_fit_prio"]
    assert e1.primary.code == "MATCH_PRIORITY.FIT.ONLINE"
    assert "(theo thói quen gần đây của bạn)" in e1.primary.text
    assert len(e1.secondary) == 2
    assert e1.secondary[0].code == "MATCH_PRIORITY.INTEREST.MATCH_CHIP"  # w_interest=0.26 >= 0.25
    assert e1.secondary[1].code == "BONUS.URGENCY.VERY_SOON"            # w_urgency=0.12 < 0.25
    assert e1.tradeoff is not None and e1.tradeoff.code == "TRADEOFF.GAIN.LOW_POINTS"
    assert "Cộng thêm:" in e1.summary_text

    e2 = out.events["ev_urg_strength"]
    assert e2.primary.code == "STRENGTH.URGENCY.VERY_SOON"
    assert "khớp với ưu tiên" not in e2.primary.text
    assert "(theo thói quen gần đây của bạn)" not in e2.primary.text
    # Both gain (w=0.34) and interest (w=0.26) are low & >= 0.25 -> picks highest w (gain)!
    assert e2.tradeoff is not None and e2.tradeoff.code == "TRADEOFF.GAIN.LOW_POINTS"


def test_all_five_c4_interest_branches() -> None:
    explainer = Explainer()
    w = ScoringWeights(w1_gain=0.20, w2_interest=0.50, w3_fit=0.20, w4_urgency=0.10)
    base_share = {"gain": 0.10, "interest": 0.70, "fit": 0.10, "urgency": 0.10}

    items = [
        _make_selected(
            event_id="ev_chip",
            weights=w,
            share=base_share,
            interest_ev={"interest_source": "chip", "best_chip_label": "AI & Công nghệ"},
        ),
        _make_selected(
            event_id="ev_sim_save",
            weights=w,
            share=base_share,
            interest_ev={
                "interest_source": "learned",
                "best_chip_label": None,
                "similar_title": "Workshop Machine Learning cơ bản",
                "similar_action": "save",
            },
        ),
        _make_selected(
            event_id="ev_sim_joined",
            weights=w,
            share=base_share,
            interest_ev={
                "interest_source": "learned",
                "best_chip_label": None,
                "similar_title": "Cuộc thi CTF An toàn thông tin",
                "similar_action": "joined",
            },
        ),
        _make_selected(
            event_id="ev_learned_only",
            weights=w,
            share=base_share,
            interest_ev={
                "interest_source": "learned",
                "best_chip_label": None,
                "similar_title": None,
            },
        ),
        _make_selected(
            event_id="ev_free_text",
            weights=w,
            share=base_share,
            interest_ev={
                "interest_source": "free_text",
                "best_chip_label": None,
            },
        ),
        _make_selected(
            event_id="ev_profile",
            weights=w,
            share=base_share,
            interest_ev={
                "interest_source": "profile",
                "best_chip_label": None,
            },
        ),
    ]

    out = explainer.explain_list(
        items,
        current_weights=w,
        declared_weights=w,
        weight_preset="interest_first",
        preset_label="Ưu tiên sở thích",
    )

    assert out.events["ev_chip"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_CHIP"
    assert "AI & Công nghệ" in out.events["ev_chip"].primary.text

    assert out.events["ev_sim_save"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT"
    assert "Workshop Machine Learning cơ bản" in out.events["ev_sim_save"].primary.text
    assert "lưu" in out.events["ev_sim_save"].primary.text

    assert out.events["ev_sim_joined"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT"
    assert "Cuộc thi CTF An toàn thông tin" in out.events["ev_sim_joined"].primary.text
    assert "tham gia" in out.events["ev_sim_joined"].primary.text

    assert out.events["ev_learned_only"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_LEARNED"
    assert out.events["ev_free_text"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_TEXT"
    assert out.events["ev_profile"].primary.code == "MATCH_PRIORITY.INTEREST.MATCH_PROFILE"


def test_fit_gain_urgency_detail_and_tradeoff_branches() -> None:
    explainer = Explainer()
    w = ScoringWeights(w1_gain=0.35, w2_interest=0.15, w3_fit=0.35, w4_urgency=0.15)

    # FIT positive details: ONLINE > NEARBY > FREE_TIME > CONVENIENT
    fit_pos = [
        _make_selected(
            event_id="f_online",
            weights=w,
            share={"gain": 0.1, "interest": 0.1, "fit": 0.7, "urgency": 0.1},
            fit_ev={"online_mode": "online", "estimated_travel_min": 0, "f_pref": 1.0},
        ),
        _make_selected(
            event_id="f_nearby",
            weights=w,
            share={"gain": 0.1, "interest": 0.1, "fit": 0.7, "urgency": 0.1},
            fit_ev={"online_mode": "offline", "estimated_travel_min": 10, "f_pref": 1.0},
        ),
        _make_selected(
            event_id="f_free",
            weights=w,
            share={"gain": 0.1, "interest": 0.1, "fit": 0.7, "urgency": 0.1},
            fit_ev={"online_mode": "offline", "estimated_travel_min": 25, "f_pref": 1.0},
        ),
        _make_selected(
            event_id="f_conv",
            weights=w,
            share={"gain": 0.1, "interest": 0.1, "fit": 0.7, "urgency": 0.1},
            fit_ev={"online_mode": "offline", "estimated_travel_min": 25, "f_pref": 0.7},
        ),
    ]
    out_pos = explainer.explain_list(
        fit_pos, current_weights=w, declared_weights=w, weight_preset="balanced", preset_label="Cân bằng"
    )
    assert out_pos.events["f_online"].primary.code == "MATCH_PRIORITY.FIT.ONLINE"
    assert out_pos.events["f_nearby"].primary.code == "MATCH_PRIORITY.FIT.NEARBY"
    assert out_pos.events["f_free"].primary.code == "MATCH_PRIORITY.FIT.FREE_TIME"
    assert out_pos.events["f_conv"].primary.code == "MATCH_PRIORITY.FIT.CONVENIENT"

    # FIT tradeoffs: EXAM_WEEK > LONG_TRAVEL > TIGHT_SLACK > OUTSIDE_PREF > GENERAL
    fit_td = [
        _make_selected(
            event_id="td_exam",
            weights=w,
            share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
            level={"gain": "high", "interest": "mid", "fit": "low", "urgency": "mid"},
            fit_ev={"in_exam_week": True, "estimated_travel_min": 45, "nearest_slack_min": 15},
        ),
        _make_selected(
            event_id="td_travel",
            weights=w,
            share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
            level={"gain": "high", "interest": "mid", "fit": "low", "urgency": "mid"},
            fit_ev={"in_exam_week": False, "estimated_travel_min": 45, "nearest_slack_min": 15},
        ),
        _make_selected(
            event_id="td_slack",
            weights=w,
            share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
            level={"gain": "high", "interest": "mid", "fit": "low", "urgency": "mid"},
            fit_ev={"in_exam_week": False, "estimated_travel_min": 20, "nearest_slack_min": 15},
        ),
        _make_selected(
            event_id="td_pref",
            weights=w,
            share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
            level={"gain": "high", "interest": "mid", "fit": "low", "urgency": "mid"},
            fit_ev={"in_exam_week": False, "estimated_travel_min": 20, "nearest_slack_min": 60, "f_pref": 0.3},
        ),
        _make_selected(
            event_id="td_gen",
            weights=w,
            share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
            level={"gain": "high", "interest": "mid", "fit": "low", "urgency": "mid"},
            fit_ev={"in_exam_week": False, "estimated_travel_min": 20, "nearest_slack_min": 60, "f_pref": 0.8},
        ),
    ]
    out_td = explainer.explain_list(
        fit_td, current_weights=w, declared_weights=w, weight_preset="balanced", preset_label="Cân bằng"
    )
    assert out_td.events["td_exam"].tradeoff.code == "TRADEOFF.FIT.EXAM_WEEK"
    assert all(wi.code != "WARN_EXAM_WEEK" for wi in out_td.events["td_exam"].warnings)

    assert out_td.events["td_travel"].tradeoff.code == "TRADEOFF.FIT.LONG_TRAVEL"
    assert all(wi.code != "WARN_LONG_TRAVEL" for wi in out_td.events["td_travel"].warnings)

    assert out_td.events["td_slack"].tradeoff.code == "TRADEOFF.FIT.TIGHT_SLACK"
    assert all(wi.code != "WARN_TIGHT_SLACK" for wi in out_td.events["td_slack"].warnings)

    assert out_td.events["td_pref"].tradeoff.code == "TRADEOFF.FIT.OUTSIDE_PREF"
    assert out_td.events["td_gen"].tradeoff.code == "TRADEOFF.FIT.GENERAL"

    # URGENCY tradeoff FAR_DEADLINE & GAIN POINTS (gap=0)
    w_u = ScoringWeights(w1_gain=0.40, w2_interest=0.20, w3_fit=0.10, w4_urgency=0.30)
    ev_u = _make_selected(
        event_id="td_far_dl",
        weights=w_u,
        share={"gain": 0.7, "interest": 0.1, "fit": 0.1, "urgency": 0.1},
        level={"gain": "high", "interest": "mid", "fit": "mid", "urgency": "low"},
        gain_ev={"effective_points": 4.0, "group_gap_points": 0.0},
        urgency_ev={"days_to_deadline": 20.0, "deadline_date": "21/04/2026"},
    )
    out_u = explainer.explain_list(
        [ev_u], current_weights=w_u, declared_weights=w_u, weight_preset="balanced", preset_label="Cân bằng"
    )
    assert out_u.events["td_far_dl"].primary.code == "MATCH_PRIORITY.GAIN.POINTS"
    assert out_u.events["td_far_dl"].tradeoff.code == "TRADEOFF.URGENCY.FAR_DEADLINE"


# -----------------------------------------------------------------------------
# Tier 3: Warnings, Severity Sorting & Cap (§4.4)
# -----------------------------------------------------------------------------


def test_warnings_severity_sorting_cap_and_all_codes() -> None:
    explainer = Explainer()
    w = ScoringWeights(w1_gain=0.40, w2_interest=0.30, w3_fit=0.15, w4_urgency=0.15)

    # Trigger 6 warnings at once -> must sort high > medium > low and cap to 3!
    heavy = _make_selected(
        event_id="ev_heavy_warn",
        weights=w,
        share={"gain": 0.6, "interest": 0.2, "fit": 0.1, "urgency": 0.1},
        level={"gain": "high", "interest": "mid", "fit": "mid", "urgency": "mid"},
        gain_ev={
            "effective_points": 3.0,
            "remaining_cap_group": 5.0,  # 5 - 3 = 2.0 <= 2.0 -> WARN_GROUP_CAP_NEAR
            "credit_source": "rule_fallback",  # WARN_POINTS_ESTIMATED
        },
        fit_ev={
            "in_exam_week": True,        # WARN_EXAM_WEEK (medium)
            "nearest_slack_min": 15,     # WARN_TIGHT_SLACK (low)
            "estimated_travel_min": 45,  # WARN_LONG_TRAVEL (low)
        },
        urgency_ev={"days_to_deadline": 2.0, "deadline_date": "03/04/2026"},  # WARN_DEADLINE_SOON (high)
    )

    # Trigger WARN_GROUP_CAP_REACHED + WARN_MISSING_DEADLINE + WARN_TIGHT_SLACK + WARN_LONG_TRAVEL
    cap_missing = _make_selected(
        event_id="ev_cap_missing",
        weights=w,
        share={"gain": 0.6, "interest": 0.2, "fit": 0.1, "urgency": 0.1},
        level={"gain": "high", "interest": "mid", "fit": "mid", "urgency": "na"},
        is_missing_default={"urgency": True},
        gain_ev={"capped_by": "group", "remaining_cap_group": 0.0},
        fit_ev={"nearest_slack_min": 20, "estimated_travel_min": 45},
        urgency_ev={"days_to_deadline": None, "deadline_date": None},
    )

    out = explainer.explain_list(
        [heavy, cap_missing],
        current_weights=w,
        declared_weights=w,
        weight_preset="balanced",
        preset_label="Cân bằng",
    )

    w_heavy = out.events["ev_heavy_warn"].warnings
    assert len(w_heavy) == 3  # capped at max_shown=3
    assert [x.severity for x in w_heavy] == ["high", "medium", "medium"]
    assert w_heavy[0].code == "WARN_DEADLINE_SOON"
    assert w_heavy[1].code == "WARN_GROUP_CAP_NEAR"
    assert w_heavy[2].code == "WARN_EXAM_WEEK"

    w_cm = out.events["ev_cap_missing"].warnings
    assert len(w_cm) == 3
    assert w_cm[0].code == "WARN_GROUP_CAP_REACHED"
    assert w_cm[1].code == "WARN_TIGHT_SLACK"
    assert w_cm[2].code == "WARN_LONG_TRAVEL"

    # Separate item with ONLY missing deadline verifies WARN_MISSING_DEADLINE
    miss_only = _make_selected(
        event_id="ev_miss_only",
        weights=w,
        level={"gain": "high", "interest": "mid", "fit": "mid", "urgency": "na"},
        is_missing_default={"urgency": True},
        urgency_ev={"days_to_deadline": None, "deadline_date": None},
    )
    out_m = explainer.explain_list(
        [miss_only], current_weights=w, declared_weights=w, weight_preset="balanced", preset_label="Cân bằng"
    )
    assert [x.code for x in out_m.events["ev_miss_only"].warnings] == ["WARN_MISSING_DEADLINE"]


# -----------------------------------------------------------------------------
# P5 Why Not? Tests (§4.5)
# -----------------------------------------------------------------------------


def test_why_not_all_eight_codes_and_empty_pool_summary() -> None:
    explainer = Explainer()
    all_codes = [
        "already_participated",
        "hidden_by_user",
        "expired",
        "audience_mismatch",
        "schedule_conflict",
        "over_budget",
        "too_far",
        "no_credit_gain",
    ]
    dropped: List[DroppedCandidate] = []
    for idx, code in enumerate(all_codes):
        ev = EventNormalized(event_id=f"drop_{idx}", title=f"Event {idx}")
        reasons = [DropReason(code=code, message=f"Chi tiết lỗi {code}")]
        if code in ("schedule_conflict", "too_far"):
            reasons.append(DropReason(code="expired", message="Hết hạn kèm theo"))
        dropped.append(
            DroppedCandidate(
                event=ev,
                classification={"status": "PREDICTED"},
                rubric_item_id="3.1",
                parent_group_id="C3",
                reasons=reasons,
            )
        )

    # When eligible_count > 0 -> summary is None
    by_ev, summary_none = explainer.explain_why_not(dropped, eligible_count=5)
    assert summary_none is None
    assert len(by_ev) == 8
    for idx, code in enumerate(all_codes):
        exp = by_ev[f"drop_{idx}"]
        assert exp.items[0].code == code
        assert exp.items[0].label
        assert exp.items[0].detail == f"Chi tiết lỗi {code}"
        assert exp.items[0].suggestion

    # When eligible_count == 0 -> top-3 summary returned
    _, summary_zero = explainer.explain_why_not(dropped, eligible_count=0)
    assert summary_zero is not None
    assert summary_zero["eligible_count"] == 0
    assert summary_zero["dropped_count"] == 8
    assert len(summary_zero["top_reasons"]) == 3
    assert summary_zero["top_reasons"][0]["code"] == "expired"
    assert summary_zero["top_reasons"][0]["count"] == 3


# -----------------------------------------------------------------------------
# Layer 3 Smoother Scope & Numeric Grounding (§5.4, §9.1 #4)
# -----------------------------------------------------------------------------


def test_smoother_applies_only_to_tier2_summary_never_banner_or_warnings() -> None:
    class CountingStubProvider:
        model_id = "stub-v1"

        def __init__(self) -> None:
            self.calls: List[str] = []

        def smooth(self, masked_text: str, *, timeout_ms: int) -> str:
            self.calls.append(masked_text)
            return masked_text  # valid identity rewrite preserving all tokens

    provider = CountingStubProvider()
    smoother = ExplainSmoother(config=SmoothConfig(enabled=True), provider=provider)
    explainer = Explainer(smoother=smoother)

    w = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    items = [
        _make_selected(
            event_id="ev_s1",
            weights=w,
            urgency_ev={"days_to_deadline": 2.0, "deadline_date": "03/04/2026"},
        ),
        _make_selected(
            event_id="ev_s2",
            weights=w,
            gain_ev={"effective_points": 3.0, "group_id": "C2", "group_gap_points": 4.0},
            urgency_ev={"days_to_deadline": 1.0, "deadline_date": "02/04/2026"},
        ),
    ]
    out = explainer.explain_list(
        items,
        current_weights=w,
        declared_weights=w,
        weight_preset="balanced",
        preset_label="Cân bằng",
    )
    # Called strictly once per event's Tier 2 summary_text (2 calls total; 0 for Banner, 0 for Warnings)
    assert len(provider.calls) == 2
    assert len(out.events["ev_s1"].warnings) >= 1
    assert out.banner.code == "BANNER.PRIORITY_2+DECLARED"


def test_numeric_grounding_and_zero_rank_comparison_across_full_list() -> None:
    explainer = Explainer()
    w_decl = ScoringWeights(w1_gain=0.40, w2_interest=0.25, w3_fit=0.20, w4_urgency=0.15)
    w_now = ScoringWeights(w1_gain=0.33, w2_interest=0.26, w3_fit=0.27, w4_urgency=0.14)

    items = [
        _make_selected(
            event_id="ev_1",
            slot_type="mandatory",
            weights=w_now,
            mandatory_ev={"is_mandatory": True, "penalty_if_missed": -15.0},
            gain_ev={"criterion_name": "Sinh hoạt công dân", "effective_points": 0.0},
            urgency_ev={"days_to_deadline": 2.0, "deadline_date": "03/04/2026"},
        ),
        _make_selected(
            event_id="ev_2",
            slot_type="relevance",
            weights=w_now,
            share={"gain": 0.45, "interest": 0.30, "fit": 0.20, "urgency": 0.05},
            level={"gain": "high", "interest": "high", "fit": "low", "urgency": "mid"},
            gain_ev={"effective_points": 5.0, "group_id": "C3", "group_gap_points": 8.0, "remaining_cap_group": 6.5},
            fit_ev={"estimated_travel_min": 45, "nearest_slack_min": 15},
            urgency_ev={"days_to_deadline": 2.5, "deadline_date": "04/04/2026"},
        ),
        _make_selected(
            event_id="ev_3",
            slot_type="exploration",
            exploration_is_unseen_group=True,
            weights=w_now,
            gain_ev={"group_id": "C5", "effective_points": 3.0},
        ),
    ]

    result = explainer.explain_list(
        items,
        current_weights=w_now,
        declared_weights=w_decl,
        weight_preset="balanced",
        preset_label="Cân bằng",
        weight_attribution={
            "dismiss:too_far": AttributionEntry(acc=[-0.04, -0.02, 0.07, -0.01], count=3)
        },
    )

    # Verify JSON serializability
    as_json = json.dumps(result.to_dict(), ensure_ascii=False)
    assert as_json

    # Banner numeric grounding & no rank wording
    _assert_numeric_grounding(result.banner.text, result.banner.facts)
    for bad in _FORBIDDEN_RANK_TERMS:
        assert bad not in result.banner.text.lower()

    # Event-level numeric grounding & no rank wording
    for ev_exp in result.events.values():
        merged_facts: Dict[str, Any] = dict(ev_exp.primary.facts)
        _assert_numeric_grounding(ev_exp.primary.text, ev_exp.primary.facts)
        for sec in ev_exp.secondary:
            _assert_numeric_grounding(sec.text, sec.facts)
            merged_facts.update(sec.facts)
        if ev_exp.tradeoff is not None:
            _assert_numeric_grounding(ev_exp.tradeoff.text, ev_exp.tradeoff.facts)
            merged_facts.update(ev_exp.tradeoff.facts)
        _assert_numeric_grounding(ev_exp.summary_text, merged_facts)

        for wi in ev_exp.warnings:
            _assert_numeric_grounding(wi.text, wi.facts)

        all_texts = [ev_exp.primary.text, ev_exp.summary_text] + [
            s.text for s in ev_exp.secondary
        ] + [wi.text for wi in ev_exp.warnings]
        if ev_exp.tradeoff is not None:
            all_texts.append(ev_exp.tradeoff.text)

        for txt in all_texts:
            lowered = txt.lower()
            for bad in _FORBIDDEN_RANK_TERMS:
                assert bad not in lowered, f"Forbidden rank text {bad!r} in {txt!r}"


def test_accepts_scored_candidate_directly_and_interest_off_topic_tradeoff() -> None:
    explainer = Explainer()
    w = ScoringWeights(w1_gain=0.45, w2_interest=0.30, w3_fit=0.15, w4_urgency=0.10)
    sel = _make_selected(
        event_id="ev_direct_scored",
        weights=w,
        share={"gain": 0.65, "interest": 0.05, "fit": 0.20, "urgency": 0.10},
        level={"gain": "high", "interest": "low", "fit": "mid", "urgency": "mid"},
    )
    # Pass ScoredCandidate directly (not wrapped in SelectedCandidate)
    res = explainer.explain_list(
        [sel.scored],
        current_weights=w,
        declared_weights=w,
        weight_preset="balanced",
        preset_label="Cân bằng",
    )
    ev_exp = res.events["ev_direct_scored"]
    assert ev_exp.primary.code == "MATCH_PRIORITY.GAIN.FILL_SHORTFALL"
    assert ev_exp.tradeoff is not None
    assert ev_exp.tradeoff.code == "TRADEOFF.INTEREST.OFF_TOPIC"

