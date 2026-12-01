"""P8 EXPLAIN v3.1 Core Engine (`src/recommendation/explainer.py`).

Implements §4 & §5.4 of ``docs/p8_explain_design.md``:
- Tier 1 (`ProfileBanner`): active high-priority criteria (`w >= 0.25`) + origin of
  weight shift (`DECLARED`, `SHIFT_UP/DOWN.DISMISS`, `SHIFT_UP/DOWN.LEARN`, `GENERIC`),
  prioritizing UP shifts (`delta >= 0.05`) and reading `weight_attribution` (excluding
  internal `adjust` / `manual_override` buckets).
- Tier 2 (`EventExplanation`): deterministic Layer 1 grounded Vietnamese clauses for
  `primary` (`SEL_MANDATORY`, `SEL_EXPLORATION.*`, `MATCH_PRIORITY.*`, `STRENGTH.*`),
  `secondary` (0–2; max 1 for `SEL_*`), and `tradeoff` (0–1 with self-contradiction
  exemptions), supporting all 5 C4 Interest details (`MATCH_CHIP`, `MATCH_SIMILAR_EVENT`,
  `MATCH_LEARNED`, `MATCH_TEXT`, `MATCH_PROFILE`) and optional Layer 3 `ExplainSmoother`
  strictly scoped to Tier 2 `summary_text`. Zero rank-comparison text (`D-P8-1`).
- Tier 3 (`WarningItem`): up to 3 severity-sorted warnings (`high > medium > low`) with
  deduplication against `SEL_MANDATORY` and matching `TRADEOFF.FIT.*`.
- P5 "Why not?" (`WhyNotExplanation`): maps all 8 P5 `DropReason` codes and emits a
  top-3 `why_not_summary` when `eligible_count == 0`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from configs.model_config import PROJECT_ROOT
from src.recommendation.config import load_recommendation_config
from src.recommendation.explain_smoother import ExplainSmoother, SmoothConfig
from src.recommendation.explain_templates import (
    DEFAULT_TEMPLATES_PATH,
    format_count,
    format_days,
    format_minutes,
    format_percent,
    format_points,
    get_whynot_template,
    load_templates_config,
    render_clause,
    render_combo,
    render_secondary,
)
from src.recommendation.filter import DroppedCandidate
from src.recommendation.scoring import SCORE_TRACE_CRITERIA, ScoreTrace, ScoredCandidate, build_score_traces
from src.recommendation.selector import SelectedCandidate, SelectionTrace
from src.recommendation.user_profile import AttributionEntry
from src.schemas import ScoringWeights

CRITERIA_ORDER: Tuple[str, ...] = SCORE_TRACE_CRITERIA  # ("gain", "interest", "fit", "urgency")
_SEVERITY_ORDER: Dict[str, int] = {"high": 0, "medium": 1, "low": 2}
_INTERNAL_ATTRIBUTION_BUCKETS = frozenset({"adjust", "manual_override"})
_TRADEOFF_TO_WARNING_DEDUP: Dict[str, str] = {
    "TRADEOFF.FIT.EXAM_WEEK": "WARN_EXAM_WEEK",
    "TRADEOFF.FIT.TIGHT_SLACK": "WARN_TIGHT_SLACK",
    "TRADEOFF.FIT.LONG_TRAVEL": "WARN_LONG_TRAVEL",
}


# -----------------------------------------------------------------------------
# Output Dataclasses (§4.1)
# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ReasonItem:
    """Single grounded reason clause (primary, secondary, or tradeoff)."""

    code: str
    role: str        # "primary" | "secondary" | "tradeoff"
    component: str   # "selection" | "gain" | "interest" | "fit" | "urgency"
    facts: Dict[str, Any]
    text: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "role": self.role,
            "component": self.component,
            "facts": dict(self.facts),
            "text": self.text,
        }


@dataclass(frozen=True)
class WarningItem:
    """Single Tier 3 warning chip."""

    code: str
    severity: str  # "high" | "medium" | "low"
    facts: Dict[str, Any]
    text: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "facts": dict(self.facts),
            "text": self.text,
        }


@dataclass(frozen=True)
class EventExplanation:
    """Complete Tier 2 + Tier 3 explanation for one selected event."""

    event_id: str
    primary: ReasonItem
    secondary: List[ReasonItem]
    tradeoff: Optional[ReasonItem]
    warnings: List[WarningItem]
    summary_text: str
    reason_codes: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "primary": self.primary.to_dict(),
            "secondary": [s.to_dict() for s in self.secondary],
            "tradeoff": self.tradeoff.to_dict() if self.tradeoff is not None else None,
            "warnings": [w.to_dict() for w in self.warnings],
            "summary_text": self.summary_text,
            "reason_codes": list(self.reason_codes),
        }


@dataclass(frozen=True)
class ProfileBanner:
    """Tier 1 list-level priority & weight-adaptation banner."""

    code: str
    facts: Dict[str, Any]
    text: str
    show_reset_button: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "facts": dict(self.facts),
            "text": self.text,
            "show_reset_button": bool(self.show_reset_button),
        }


@dataclass(frozen=True)
class ListExplanation:
    """Complete P8 explanation output for a recommended event list."""

    banner: ProfileBanner
    events: Dict[str, EventExplanation]
    template_version: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "banner": self.banner.to_dict(),
            "events": {eid: exp.to_dict() for eid, exp in self.events.items()},
            "template_version": self.template_version,
        }


@dataclass(frozen=True)
class WhyNotItem:
    """Single P5 hard-filter drop diagnostic."""

    code: str
    label: str
    detail: str
    suggestion: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "label": self.label,
            "detail": self.detail,
            "suggestion": self.suggestion,
        }


@dataclass(frozen=True)
class WhyNotExplanation:
    """All P5 drop diagnostics for a single dropped event."""

    event_id: str
    items: List[WhyNotItem]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "items": [item.to_dict() for item in self.items],
        }


# -----------------------------------------------------------------------------
# Internal Normalization Helpers
# -----------------------------------------------------------------------------


WeightsInput = Union[ScoringWeights, Mapping[str, float]]
AttributionInput = Mapping[str, Union[AttributionEntry, Mapping[str, Any]]]


def _normalize_weights(weights: WeightsInput) -> Dict[str, float]:
    if isinstance(weights, ScoringWeights):
        return {
            "gain": float(weights.w1_gain),
            "interest": float(weights.w2_interest),
            "fit": float(weights.w3_fit),
            "urgency": float(weights.w4_urgency),
        }
    if isinstance(weights, Mapping):
        if "w1_gain" in weights:
            return {
                "gain": float(weights.get("w1_gain", 0.0)),
                "interest": float(weights.get("w2_interest", 0.0)),
                "fit": float(weights.get("w3_fit", 0.0)),
                "urgency": float(weights.get("w4_urgency", 0.0)),
            }
        return {
            "gain": float(weights.get("gain", 0.0)),
            "interest": float(weights.get("interest", 0.0)),
            "fit": float(weights.get("fit", 0.0)),
            "urgency": float(weights.get("urgency", 0.0)),
        }
    raise TypeError(f"Unsupported weights type: {type(weights).__name__}")


def _unpack_attribution_entry(raw: Union[AttributionEntry, Mapping[str, Any]]) -> AttributionEntry:
    if isinstance(raw, AttributionEntry):
        return raw
    if isinstance(raw, Mapping):
        return AttributionEntry.from_dict(dict(raw))
    raise TypeError(f"Unsupported attribution entry type: {type(raw).__name__}")


def _resolve_templates_path(raw_path: Optional[Union[str, Path]]) -> Path:
    if not raw_path:
        return DEFAULT_TEMPLATES_PATH
    p = Path(raw_path)
    if p.is_absolute():
        return p
    return PROJECT_ROOT / p


def _unpack_selected_item(
    item: Union[SelectedCandidate, ScoredCandidate],
) -> Tuple[ScoredCandidate, Optional[SelectionTrace], str, Optional[bool]]:
    if isinstance(item, SelectedCandidate):
        sc = item.scored
        tr = item.trace
        return sc, tr, str(tr.slot_type), tr.exploration_is_unseen_group
    if isinstance(item, ScoredCandidate):
        is_mand = bool(item.candidate.mandatory_info.is_mandatory)
        return item, None, ("mandatory" if is_mand else "relevance"), None
    # Duck-typed fallback for lightweight test stubs
    if hasattr(item, "scored") and hasattr(item, "trace"):
        tr = item.trace
        return item.scored, tr, str(tr.slot_type), getattr(tr, "exploration_is_unseen_group", None)
    raise TypeError(f"Expected SelectedCandidate or ScoredCandidate, got {type(item).__name__}")


# -----------------------------------------------------------------------------
# Core P8 Explainer (§4.1–§4.5)
# -----------------------------------------------------------------------------


class Explainer:
    """Grounded Vietnamese explainer for P7 MMR lists and P5 dropped candidates."""

    def __init__(
        self,
        templates_config: Optional[Union[Mapping[str, Any], Path, str]] = None,
        explain_config: Optional[Mapping[str, Any]] = None,
        smoother: Optional[ExplainSmoother] = None,
    ) -> None:
        if explain_config is None:
            rec_cfg = load_recommendation_config()
            resolved_explain_cfg: Dict[str, Any] = dict(rec_cfg.get("explain") or {})
        elif "explain" in explain_config and isinstance(explain_config.get("explain"), Mapping):
            resolved_explain_cfg = dict(explain_config["explain"])
        else:
            resolved_explain_cfg = dict(explain_config)

        self.explain_config: Dict[str, Any] = resolved_explain_cfg

        if templates_config is None:
            tpl_path = _resolve_templates_path(resolved_explain_cfg.get("templates_path"))
            self.templates_config: Dict[str, Any] = load_templates_config(tpl_path, validate=True)
        elif isinstance(templates_config, (str, Path)):
            self.templates_config = load_templates_config(templates_config, validate=True)
        else:
            self.templates_config = dict(templates_config)

        if smoother is not None:
            self.smoother: Optional[ExplainSmoother] = smoother
        else:
            smooth_cfg = SmoothConfig.from_dict(resolved_explain_cfg.get("smooth"))
            self.smoother = ExplainSmoother(config=smooth_cfg, provider=None)

        # Thresholds (§6 defaults)
        self.high_priority_min_weight: float = float(
            resolved_explain_cfg.get("high_priority_min_weight", 0.25)
        )
        self.weight_shift_min: float = float(resolved_explain_cfg.get("weight_shift_min", 0.05))
        self.behavior_link_min: float = float(resolved_explain_cfg.get("behavior_link_min", 0.05))
        self.secondary_min_share: float = float(resolved_explain_cfg.get("secondary_min_share", 0.15))
        self.max_secondary: int = max(0, int(resolved_explain_cfg.get("max_secondary", 2)))

        warn_cfg = resolved_explain_cfg.get("warnings") or {}
        self.deadline_soon_days: float = float(warn_cfg.get("deadline_soon_days", 3.0))
        self.cap_near_points: float = float(warn_cfg.get("cap_near_points", 2.0))
        self.tight_slack_min: float = float(warn_cfg.get("tight_slack_min", 30))
        self.long_travel_min: float = float(warn_cfg.get("long_travel_min", 30))
        self.max_warnings_shown: int = max(0, int(warn_cfg.get("max_shown", 3)))

        fit_cfg = resolved_explain_cfg.get("fit_detail") or {}
        self.nearby_travel_min: float = float(fit_cfg.get("nearby_travel_min", 15))

    @property
    def template_version(self) -> str:
        return str(self.templates_config.get("version") or "3.1.0")

    # -------------------------------------------------------------------------
    # Public API (§4.1)
    # -------------------------------------------------------------------------

    def explain_list(
        self,
        selected_or_ranked_items: Sequence[Union[SelectedCandidate, ScoredCandidate]],
        *,
        current_weights: WeightsInput,
        declared_weights: WeightsInput,
        weight_preset: str,
        preset_label: str,
        weight_attribution: Optional[AttributionInput] = None,
    ) -> ListExplanation:
        """Build Tier 1 Banner + Tier 2/3 explanations for all selected events."""
        w_now = _normalize_weights(current_weights)
        w_decl = _normalize_weights(declared_weights)
        attr_map = weight_attribution or {}

        banner = self._build_banner(
            w_now=w_now,
            w_decl=w_decl,
            weight_preset=weight_preset,
            preset_label=preset_label,
            weight_attribution=attr_map,
        )

        # Ensure every ScoredCandidate has a ScoreTrace (fallback if caller omitted build_score_traces)
        unpacked = [_unpack_selected_item(item) for item in selected_or_ranked_items]
        missing_trace_cands = [sc for sc, _, _, _ in unpacked if sc.score_trace is None]
        if missing_trace_cands:
            build_score_traces(missing_trace_cands, explain_config=self.explain_config)

        events: Dict[str, EventExplanation] = {}
        for scored, _sel_trace, slot_type, unseen_group in unpacked:
            ev_exp = self._explain_single_event(
                scored=scored,
                slot_type=slot_type,
                exploration_is_unseen_group=unseen_group,
                w_now=w_now,
                w_decl=w_decl,
            )
            events[ev_exp.event_id] = ev_exp

        return ListExplanation(
            banner=banner,
            events=events,
            template_version=self.template_version,
        )

    def explain_why_not(
        self,
        dropped_candidates: Sequence[DroppedCandidate],
        *,
        eligible_count: int,
    ) -> Tuple[Dict[str, WhyNotExplanation], Optional[Dict[str, Any]]]:
        """Format P5 hard-filter DropReasons into Vietnamese 'Why not?' diagnostics (§4.5)."""
        by_event: Dict[str, WhyNotExplanation] = {}
        reason_counter: Counter[str] = Counter()

        for dropped in dropped_candidates:
            event_id = dropped.event.event_id
            items: List[WhyNotItem] = []
            for reason in dropped.reasons:
                code = str(reason.code)
                reason_counter[code] += 1
                tpl = self._safe_whynot_template(code)
                items.append(
                    WhyNotItem(
                        code=code,
                        label=tpl["label"],
                        detail=str(reason.message or ""),
                        suggestion=tpl["suggestion"],
                    )
                )
            by_event[event_id] = WhyNotExplanation(event_id=event_id, items=items)

        if int(eligible_count) > 0:
            return by_event, None

        top3 = sorted(reason_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        top_reasons: List[Dict[str, Any]] = []
        for code, count in top3:
            tpl = self._safe_whynot_template(code)
            top_reasons.append(
                {
                    "code": code,
                    "count": int(count),
                    "label": tpl["label"],
                    "suggestion": tpl["suggestion"],
                }
            )

        summary: Dict[str, Any] = {
            "eligible_count": 0,
            "dropped_count": len(dropped_candidates),
            "top_reasons": top_reasons,
        }
        return by_event, summary

    # -------------------------------------------------------------------------
    # Tier 1: Profile Banner (§4.2)
    # -------------------------------------------------------------------------

    def _build_banner(
        self,
        *,
        w_now: Dict[str, float],
        w_decl: Dict[str, float],
        weight_preset: str,
        preset_label: str,
        weight_attribution: AttributionInput,
    ) -> ProfileBanner:
        labels = self.templates_config["labels"]
        comp_labels = labels["components"]
        dismiss_labels = labels["dismiss_reasons"]
        action_labels = labels["actions"]

        # 1. Part 1 — Active priorities (w >= 0.25; tie-break gain > interest > fit > urgency)
        high_crits = sorted(
            [k for k in CRITERIA_ORDER if w_now[k] >= self.high_priority_min_weight - 1e-12],
            key=lambda k: (-w_now[k], CRITERIA_ORDER.index(k)),
        )
        if len(high_crits) >= 2:
            c_a, c_b = high_crits[0], high_crits[1]
            part1_code = "BANNER.PRIORITY_2"
            part1_facts: Dict[str, Any] = {
                "comp_a": comp_labels[c_a],
                "pct_a": format_percent(w_now[c_a]),
                "comp_b": comp_labels[c_b],
                "pct_b": format_percent(w_now[c_b]),
            }
        else:
            c_a = (
                high_crits[0]
                if len(high_crits) == 1
                else sorted(CRITERIA_ORDER, key=lambda k: (-w_now[k], CRITERIA_ORDER.index(k)))[0]
            )
            part1_code = "BANNER.PRIORITY_1"
            part1_facts = {
                "comp_a": comp_labels[c_a],
                "pct_a": format_percent(w_now[c_a]),
            }

        part1_text = render_clause(self.templates_config, part1_code, part1_facts, event_id=None)

        # 2. Part 2 — Weight shift attribution (prioritize UP >= 0.05 before DOWN <= -0.05)
        deltas = {k: w_now[k] - w_decl[k] for k in CRITERIA_ORDER}
        up_crits = [k for k in CRITERIA_ORDER if deltas[k] >= self.weight_shift_min - 1e-12]
        down_crits = [k for k in CRITERIA_ORDER if deltas[k] <= -self.weight_shift_min + 1e-12]

        target_k: Optional[str] = None
        direction: Optional[str] = None
        if up_crits:
            target_k = sorted(up_crits, key=lambda k: (-deltas[k], CRITERIA_ORDER.index(k)))[0]
            direction = "UP"
        elif down_crits:
            target_k = sorted(down_crits, key=lambda k: (deltas[k], CRITERIA_ORDER.index(k)))[0]
            direction = "DOWN"

        if target_k is None or direction is None:
            part2_suffix = "DECLARED"
            part2_code = "BANNER.DECLARED"
            part2_facts: Dict[str, Any] = {
                "preset_label": str(preset_label or weight_preset),
            }
        else:
            target_idx = CRITERIA_ORDER.index(target_k)
            target_delta = deltas[target_k]
            base_facts: Dict[str, Any] = {
                "component": comp_labels[target_k],
                "from_pct": format_percent(w_decl[target_k]),
                "to_pct": format_percent(w_now[target_k]),
            }

            best_bucket: Optional[str] = None
            best_entry: Optional[AttributionEntry] = None
            best_mag = 0.0
            for bucket, raw_entry in sorted(weight_attribution.items()):
                if bucket in _INTERNAL_ATTRIBUTION_BUCKETS:
                    continue
                entry = _unpack_attribution_entry(raw_entry)
                if len(entry.acc) != 4:
                    continue
                acc_val = float(entry.acc[target_idx])
                if abs(acc_val) <= 1e-6:
                    continue
                if acc_val * target_delta <= 0.0:
                    continue
                if abs(acc_val) > best_mag + 1e-12:
                    best_mag = abs(acc_val)
                    best_bucket = str(bucket)
                    best_entry = entry

            if best_bucket is not None and best_entry is not None and best_bucket.startswith("dismiss:"):
                reason_key = best_bucket.split(":", 1)[1]
                reason_label = dismiss_labels.get(reason_key, reason_key)
                part2_suffix = f"SHIFT_{direction}.DISMISS"
                part2_code = f"BANNER.{part2_suffix}"
                part2_facts = {
                    **base_facts,
                    "n": format_count(max(1, best_entry.count)),
                    "dismiss_reason_label": reason_label,
                }
            elif best_bucket is not None and best_entry is not None and best_bucket.startswith("learn:"):
                action_key = best_bucket.split(":", 1)[1]
                action_label = action_labels.get(action_key, action_key)
                example_title = str(best_entry.last_example_title or "").strip()
                if direction == "UP":
                    if example_title:
                        part2_suffix = "SHIFT_UP.LEARN"
                        part2_code = "BANNER.SHIFT_UP.LEARN"
                        part2_facts = {
                            **base_facts,
                            "action_label": action_label,
                            "example_title": example_title,
                        }
                    else:
                        part2_suffix = "SHIFT_UP.LEARN_NO_TITLE"
                        part2_code = "BANNER.SHIFT_UP.LEARN_NO_TITLE"
                        part2_facts = {
                            **base_facts,
                            "action_label": action_label,
                        }
                else:
                    part2_suffix = "SHIFT_DOWN.LEARN"
                    part2_code = "BANNER.SHIFT_DOWN.LEARN"
                    part2_facts = {
                        **base_facts,
                        "action_label": action_label,
                    }
            else:
                part2_suffix = f"SHIFT_{direction}.GENERIC"
                part2_code = f"BANNER.{part2_suffix}"
                part2_facts = base_facts

        part2_text = render_clause(self.templates_config, part2_code, part2_facts, event_id=None)

        # 3. Reset button condition (§4.2)
        max_abs_delta = max(abs(d) for d in deltas.values())
        show_reset = bool(max_abs_delta >= 0.01 - 1e-12 or len(weight_attribution) > 0)

        return ProfileBanner(
            code=f"{part1_code}+{part2_suffix}",
            facts={**part1_facts, **part2_facts},
            text=f"{part1_text} {part2_text}",
            show_reset_button=show_reset,
        )

    # -------------------------------------------------------------------------
    # Tier 2 & Tier 3: Single Event Explanation (§4.3–§4.4)
    # -------------------------------------------------------------------------

    def _explain_single_event(
        self,
        *,
        scored: ScoredCandidate,
        slot_type: str,
        exploration_is_unseen_group: Optional[bool],
        w_now: Dict[str, float],
        w_decl: Dict[str, float],
    ) -> EventExplanation:
        event_id = scored.candidate.event.event_id
        trace = scored.score_trace
        assert trace is not None  # populated by explain_list if missing

        # (a) Primary reason
        primary = self._select_primary(
            event_id=event_id,
            trace=trace,
            slot_type=slot_type,
            exploration_is_unseen_group=exploration_is_unseen_group,
            w_now=w_now,
            w_decl=w_decl,
        )

        # (b) Secondary reasons (0..2; max 1 if primary is SEL_MANDATORY / SEL_EXPLORATION.*)
        secondary = self._select_secondary(
            event_id=event_id,
            trace=trace,
            primary=primary,
            w_now=w_now,
        )

        # (c) Tradeoff (0..1)
        tradeoff = self._select_tradeoff(
            event_id=event_id,
            trace=trace,
            primary=primary,
            w_now=w_now,
        )

        # (e) Summary text: Layer 1 (+ optional Layer 2 combo) -> optional Layer 3 smoother
        reason_codes = [primary.code] + [s.code for s in secondary]
        if tradeoff is not None:
            reason_codes.append(tradeoff.code)

        merged_facts: Dict[str, Any] = dict(primary.facts)
        for sec in secondary:
            merged_facts.update(sec.facts)
        if tradeoff is not None:
            merged_facts.update(tradeoff.facts)

        base_summary = self._compose_summary_layer1(
            event_id=event_id,
            primary=primary,
            secondary=secondary,
            tradeoff=tradeoff,
            merged_facts=merged_facts,
        )

        # Layer 3 smoother applies ONLY to Tier 2 summary_text (NEVER Banner T1 or Warnings T3)
        if self.smoother is not None:
            summary_text = self.smoother.smooth_text(
                base_summary,
                facts=merged_facts,
                reason_codes=reason_codes,
                template_version=self.template_version,
            )
        else:
            summary_text = base_summary

        # Tier 3: Warnings (deduped against primary & tradeoff, sorted high > medium > low, capped)
        warnings = self._build_warnings(
            event_id=event_id,
            trace=trace,
            primary=primary,
            tradeoff=tradeoff,
        )

        return EventExplanation(
            event_id=event_id,
            primary=primary,
            secondary=secondary,
            tradeoff=tradeoff,
            warnings=warnings,
            summary_text=summary_text,
            reason_codes=reason_codes,
        )

    def _select_primary(
        self,
        *,
        event_id: str,
        trace: ScoreTrace,
        slot_type: str,
        exploration_is_unseen_group: Optional[bool],
        w_now: Dict[str, float],
        w_decl: Dict[str, float],
    ) -> ReasonItem:
        ev = trace.evidence
        mand_ev = ev.get("mandatory") or {}
        gain_ev = ev.get("gain") or {}

        # 1. Mandatory override (D-P8-9)
        if bool(mand_ev.get("is_mandatory")) or slot_type == "mandatory":
            criterion_name = (
                str(gain_ev.get("criterion_name") or "").strip()
                or str(mand_ev.get("reason") or "").strip()
                or "Hoạt động bắt buộc"
            )
            raw_pen = mand_ev.get("penalty_if_missed")
            penalty_pts = format_points(abs(float(raw_pen))) if raw_pen is not None else "0"
            facts: Dict[str, Any] = {
                "criterion_name": criterion_name,
                "penalty_pts": penalty_pts,
            }
            text = render_clause(self.templates_config, "SEL_MANDATORY", facts, event_id=event_id)
            return ReasonItem(
                code="SEL_MANDATORY",
                role="primary",
                component="selection",
                facts=facts,
                text=text,
            )

        # 2. Exploration slot
        if slot_type == "exploration":
            group_id = str(gain_ev.get("group_id") or "").strip()
            if exploration_is_unseen_group is True and group_id:
                code = "SEL_EXPLORATION.UNSEEN_GROUP"
                facts = {"group_id": group_id}
            else:
                code = "SEL_EXPLORATION.NOVEL_TOPIC"
                facts = {}
            text = render_clause(self.templates_config, code, facts, event_id=event_id)
            return ReasonItem(
                code=code,
                role="primary",
                component="selection",
                facts=facts,
                text=text,
            )

        # 3. Highest-share non-na criterion (tie-break: weight desc, then gain > interest > fit > urgency)
        valid_crits = [k for k in CRITERIA_ORDER if trace.level.get(k) != "na"]
        if not valid_crits:
            valid_crits = list(CRITERIA_ORDER)

        comp = sorted(
            valid_crits,
            key=lambda k: (-float(trace.share.get(k, 0.0)), -w_now[k], CRITERIA_ORDER.index(k)),
        )[0]
        detail, detail_facts = self._resolve_positive_detail(comp, trace)

        if w_now[comp] >= self.high_priority_min_weight - 1e-12:
            code = f"MATCH_PRIORITY.{comp.upper()}.{detail}"
            connectors = self.templates_config["connectors"]
            has_behavior_link = (w_now[comp] - w_decl[comp]) >= self.behavior_link_min - 1e-12
            behavior_suffix = connectors["behavior_suffix"] if has_behavior_link else ""
            facts = {**detail_facts, "behavior_suffix": behavior_suffix}
        else:
            code = f"STRENGTH.{comp.upper()}.{detail}"
            facts = dict(detail_facts)

        text = render_clause(self.templates_config, code, facts, event_id=event_id)
        return ReasonItem(
            code=code,
            role="primary",
            component=comp,
            facts=facts,
            text=text,
        )

    def _select_secondary(
        self,
        *,
        event_id: str,
        trace: ScoreTrace,
        primary: ReasonItem,
        w_now: Dict[str, float],
    ) -> List[ReasonItem]:
        max_items = min(1, self.max_secondary) if primary.component == "selection" else self.max_secondary
        if max_items <= 0:
            return []

        eligible = [
            k
            for k in CRITERIA_ORDER
            if k != primary.component
            and trace.level.get(k) == "high"
            and float(trace.share.get(k, 0.0)) >= self.secondary_min_share - 1e-12
        ]
        eligible.sort(
            key=lambda k: (-float(trace.share.get(k, 0.0)), -w_now[k], CRITERIA_ORDER.index(k))
        )

        items: List[ReasonItem] = []
        for comp in eligible[:max_items]:
            detail, detail_facts = self._resolve_positive_detail(comp, trace)
            sec_key = f"{comp.upper()}.{detail}"
            prefix = (
                "MATCH_PRIORITY"
                if w_now[comp] >= self.high_priority_min_weight - 1e-12
                else "BONUS"
            )
            code = f"{prefix}.{sec_key}"
            text = render_secondary(self.templates_config, sec_key, detail_facts, event_id=event_id)
            items.append(
                ReasonItem(
                    code=code,
                    role="secondary",
                    component=comp,
                    facts=dict(detail_facts),
                    text=text,
                )
            )
        return items

    def _select_tradeoff(
        self,
        *,
        event_id: str,
        trace: ScoreTrace,
        primary: ReasonItem,
        w_now: Dict[str, float],
    ) -> Optional[ReasonItem]:
        candidates: List[str] = []
        for k in CRITERIA_ORDER:
            if k == primary.component:
                continue
            if w_now[k] < self.high_priority_min_weight - 1e-12:
                continue
            if trace.level.get(k) != "low":
                continue
            if trace.is_missing_default.get(k, False):
                continue
            # Self-contradiction exemptions (§4.3c)
            if primary.code == "SEL_MANDATORY" and k == "gain":
                continue
            if primary.code.startswith("SEL_EXPLORATION") and k == "interest":
                continue
            candidates.append(k)

        if not candidates:
            return None

        # Choose highest weight; tie-break smallest raw score, then gain > interest > fit > urgency
        comp = sorted(
            candidates,
            key=lambda k: (-w_now[k], float(trace.raw.get(k, 0.0)), CRITERIA_ORDER.index(k)),
        )[0]
        detail, td_facts = self._resolve_tradeoff_detail(comp, trace)
        code = f"TRADEOFF.{comp.upper()}.{detail}"
        text = render_clause(self.templates_config, code, td_facts, event_id=event_id)
        return ReasonItem(
            code=code,
            role="tradeoff",
            component=comp,
            facts=dict(td_facts),
            text=text,
        )

    def _resolve_positive_detail(
        self,
        comp: str,
        trace: ScoreTrace,
    ) -> Tuple[str, Dict[str, Any]]:
        ev = trace.evidence
        action_labels = self.templates_config["labels"]["actions"]

        if comp == "gain":
            g = ev.get("gain") or {}
            pts = format_points(g.get("effective_points", 0.0))
            group_id = str(g.get("group_id") or "ĐRL")
            gap_val = float(g.get("group_gap_points") or 0.0)
            if gap_val > 0.0:
                return "FILL_SHORTFALL", {
                    "points": pts,
                    "group_id": group_id,
                    "gap": format_points(gap_val),
                }
            return "POINTS", {"points": pts, "group_id": group_id}

        if comp == "interest":
            i_ev = ev.get("interest") or {}
            source = str(i_ev.get("interest_source") or "profile")
            chip_label = str(i_ev.get("best_chip_label") or "").strip()
            similar_title = str(i_ev.get("similar_title") or "").strip()
            raw_action = str(i_ev.get("similar_action") or "save")
            similar_action = action_labels.get(raw_action, raw_action)

            if source == "chip" and chip_label:
                return "MATCH_CHIP", {"chip_label": chip_label}
            if source == "learned":
                if similar_title:
                    return "MATCH_SIMILAR_EVENT", {
                        "similar_action": similar_action,
                        "similar_title": similar_title,
                    }
                return "MATCH_LEARNED", {}
            if source == "free_text":
                return "MATCH_TEXT", {}
            return "MATCH_PROFILE", {}

        if comp == "fit":
            f = ev.get("fit") or {}
            online_mode = f.get("online_mode")
            travel = f.get("estimated_travel_min")
            f_pref = f.get("f_pref")
            if online_mode == "online":
                return "ONLINE", {}
            if travel is not None and float(travel) <= self.nearby_travel_min + 1e-9:
                return "NEARBY", {"travel": format_minutes(travel)}
            if f_pref is not None and float(f_pref) >= 0.99 - 1e-9:
                return "FREE_TIME", {}
            return "CONVENIENT", {}

        # urgency
        u = ev.get("urgency") or {}
        days = u.get("days_to_deadline")
        deadline_date = str(u.get("deadline_date") or "").strip()
        days_str = format_days(days) if days is not None else "0"
        if days is not None and float(days) <= 2.0 + 1e-9 and deadline_date:
            return "VERY_SOON", {"days": days_str, "deadline_date": deadline_date}
        return "UPCOMING", {"days": days_str}

    def _resolve_tradeoff_detail(
        self,
        comp: str,
        trace: ScoreTrace,
    ) -> Tuple[str, Dict[str, Any]]:
        ev = trace.evidence

        if comp == "gain":
            g = ev.get("gain") or {}
            return "LOW_POINTS", {"points": format_points(g.get("effective_points", 0.0))}

        if comp == "interest":
            return "OFF_TOPIC", {}

        if comp == "fit":
            f = ev.get("fit") or {}
            online_mode = f.get("online_mode")
            travel = f.get("estimated_travel_min")
            slack = f.get("nearest_slack_min")
            f_pref = f.get("f_pref")
            if bool(f.get("in_exam_week")):
                return "EXAM_WEEK", {}
            if online_mode != "online" and travel is not None and float(travel) > self.long_travel_min:
                return "LONG_TRAVEL", {"travel": format_minutes(travel)}
            if slack is not None and float(slack) < self.tight_slack_min:
                return "TIGHT_SLACK", {"slack": format_minutes(slack)}
            if f_pref is not None and float(f_pref) < 0.65:
                return "OUTSIDE_PREF", {}
            return "GENERAL", {}

        # urgency
        u = ev.get("urgency") or {}
        days = u.get("days_to_deadline")
        days_str = format_days(days) if days is not None else "0"
        return "FAR_DEADLINE", {"days": days_str}

    def _compose_summary_layer1(
        self,
        *,
        event_id: str,
        primary: ReasonItem,
        secondary: Sequence[ReasonItem],
        tradeoff: Optional[ReasonItem],
        merged_facts: Mapping[str, Any],
    ) -> str:
        # Optional Layer 2 combos lookup (empty by default per D-P8-4a)
        combos = self.templates_config.get("combos")
        if isinstance(combos, Mapping) and combos:
            sec_detail_keys = [
                ".".join(s.code.split(".", 1)[1:]) for s in secondary if "." in s.code
            ]
            candidate_keys: List[str] = []
            parts_key = [primary.code]
            if sec_detail_keys:
                parts_key.append(",".join(sec_detail_keys))
            if tradeoff is not None:
                parts_key.append(tradeoff.code)
            candidate_keys.append("|".join(parts_key))
            # Also try explicit 3-slot key with NONE placeholders
            candidate_keys.append(
                f"{primary.code}|{','.join(sec_detail_keys) if sec_detail_keys else 'NONE'}|"
                f"{tradeoff.code if tradeoff is not None else 'NONE'}"
            )
            for combo_key in candidate_keys:
                rendered = render_combo(
                    self.templates_config,
                    combo_key,
                    merged_facts,
                    event_id=event_id,
                )
                if rendered is not None:
                    return rendered

        # Default Layer 1 composition (§4.3e)
        connectors = self.templates_config["connectors"]
        parts: List[str] = [primary.text]
        if secondary:
            sec_joined = connectors["secondary_sep"].join(s.text for s in secondary)
            parts.append(f"{connectors['secondary_prefix']}{sec_joined}.")
        if tradeoff is not None:
            parts.append(tradeoff.text)
        return " ".join(parts)

    # -------------------------------------------------------------------------
    # Tier 3: Warnings (§4.4)
    # -------------------------------------------------------------------------

    def _build_warnings(
        self,
        *,
        event_id: str,
        trace: ScoreTrace,
        primary: ReasonItem,
        tradeoff: Optional[ReasonItem],
    ) -> List[WarningItem]:
        ev = trace.evidence
        mand_ev = ev.get("mandatory") or {}
        gain_ev = ev.get("gain") or {}
        fit_ev = ev.get("fit") or {}
        urg_ev = ev.get("urgency") or {}

        suppressed_codes = set()
        if primary.code == "SEL_MANDATORY":
            suppressed_codes.add("WARN_MANDATORY_PENALTY")
        if tradeoff is not None and tradeoff.code in _TRADEOFF_TO_WARNING_DEDUP:
            suppressed_codes.add(_TRADEOFF_TO_WARNING_DEDUP[tradeoff.code])

        raw_warnings: List[Tuple[str, str, Dict[str, Any]]] = []

        # High severity
        if bool(mand_ev.get("is_mandatory")) and "WARN_MANDATORY_PENALTY" not in suppressed_codes:
            raw_pen = mand_ev.get("penalty_if_missed")
            pen_str = format_points(abs(float(raw_pen))) if raw_pen is not None else "0"
            raw_warnings.append(("WARN_MANDATORY_PENALTY", "high", {"penalty_pts": pen_str}))

        days = urg_ev.get("days_to_deadline")
        if days is not None and float(days) <= self.deadline_soon_days + 1e-9:
            deadline_date = str(urg_ev.get("deadline_date") or "").strip() or "sắp tới"
            raw_warnings.append(
                (
                    "WARN_DEADLINE_SOON",
                    "high",
                    {"days": format_days(days), "deadline_date": deadline_date},
                )
            )

        # Medium severity
        group_id = str(gain_ev.get("group_id") or "ĐRL")
        capped_by = gain_ev.get("capped_by")
        rem_cap = gain_ev.get("remaining_cap_group")
        eff_pts = float(gain_ev.get("effective_points") or 0.0)

        cap_reached = (capped_by == "group") or (rem_cap is not None and float(rem_cap) <= 0.0)
        if cap_reached:
            raw_warnings.append(("WARN_GROUP_CAP_REACHED", "medium", {"group_id": group_id}))
        elif rem_cap is not None:
            cap_after = float(rem_cap) - eff_pts
            if 0.0 < cap_after <= self.cap_near_points + 1e-9:
                raw_warnings.append(
                    (
                        "WARN_GROUP_CAP_NEAR",
                        "medium",
                        {"group_id": group_id, "cap_left": format_points(cap_after)},
                    )
                )

        if bool(fit_ev.get("in_exam_week")) and "WARN_EXAM_WEEK" not in suppressed_codes:
            raw_warnings.append(("WARN_EXAM_WEEK", "medium", {}))

        if gain_ev.get("credit_source") == "rule_fallback":
            raw_warnings.append(("WARN_POINTS_ESTIMATED", "medium", {}))

        # Low severity
        slack = fit_ev.get("nearest_slack_min")
        if (
            slack is not None
            and float(slack) < self.tight_slack_min
            and "WARN_TIGHT_SLACK" not in suppressed_codes
        ):
            raw_warnings.append(("WARN_TIGHT_SLACK", "low", {"slack": format_minutes(slack)}))

        travel = fit_ev.get("estimated_travel_min")
        if (
            fit_ev.get("online_mode") != "online"
            and travel is not None
            and float(travel) > self.long_travel_min
            and "WARN_LONG_TRAVEL" not in suppressed_codes
        ):
            raw_warnings.append(("WARN_LONG_TRAVEL", "low", {"travel": format_minutes(travel)}))

        if days is None:
            raw_warnings.append(("WARN_MISSING_DEADLINE", "low", {}))

        # Stable sort by severity (high > medium > low), cap at max_shown
        indexed = list(enumerate(raw_warnings))
        indexed.sort(key=lambda pair: (_SEVERITY_ORDER[pair[1][1]], pair[0]))

        warnings: List[WarningItem] = []
        for _, (w_code, severity, facts) in indexed[: self.max_warnings_shown]:
            text = render_clause(self.templates_config, w_code, facts, event_id=event_id)
            warnings.append(
                WarningItem(
                    code=w_code,
                    severity=severity,
                    facts=facts,
                    text=text,
                )
            )
        return warnings

    def _safe_whynot_template(self, code: str) -> Dict[str, str]:
        try:
            return get_whynot_template(self.templates_config, code)
        except KeyError:
            return {
                "label": f"Không đáp ứng điều kiện ({code})",
                "suggestion": "Kiểm tra lại các ràng buộc lọc trong hồ sơ của bạn.",
            }
