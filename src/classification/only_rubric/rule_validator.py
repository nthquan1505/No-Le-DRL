"""Explainable rule-based validation & Rubric v3.2 boundary guards.

Rules act as an explainable control layer — NEVER a brittle keyword-only classifier:
  - Enforces `event_matchable: true` eligibility dynamically from Rubric v3.2.
  - Routes `event_matchable: false` / `null` / invalid cleanly (never auto-predicted).
  - Checks ONLY observable announcement signals (never requires non-observable personal
    participation, role confirmation, completion, or certificate evidence).
  - Handles Rubric v3.2 boundary pairs (`1.9 vs 3.5`, `1.6 vs 3.5`, `3.1 vs 3.5`,
    `4.3 vs 4.5`, `3.8 vs 1.9`), open question `Q-009` (`3.3` mobilization cue),
    edge-case priority (`4.6`, `Q-012`), insufficient evidence, contrastive conflict,
    and explicit non-event announcements (`6.4`, `2.2`, `3.6`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from src.classification.embeddings.event_text_builder import normalize_event_text
from src.classification.only_rubric.criterion_retriever import CriterionRetrievalResult, CriterionScoreEntry
from src.classification.only_rubric.group_scorer import GroupScoringResult
from src.classification.only_rubric.rubric_loader import ValidatedRubric


# Observable event-announcement cues aligned with Rubric v3.2 rules & resolved questions
_MOBILIZATION_CUES: Tuple[str, ...] = (
    "huy động lực lượng",
    "huy động sinh viên",
    "lực lượng hỗ trợ",
    "kêu gọi sinh viên tham gia hỗ trợ",
    "cổ vũ theo phân công",
    "huy động cổ vũ",
    "triệu tập tham dự",
    "triệu tập sinh viên",
    "điều động lực lượng",
    "huy động cổ động viên",
    "huy động lực lượng sinh viên",
)

_NON_EVENT_MANDATORY_CUES: Tuple[Tuple[str, str], ...] = (
    ("tuần sinh hoạt công dân", "6.4 (Q-002 mandatory non-event)"),
    ("sinh hoạt công dân đầu khóa", "6.4 (Q-002 mandatory non-event)"),
    ("sinh hoạt công dân giữa khóa", "6.4 (Q-002 mandatory non-event)"),
    ("sinh hoạt công dân cuối khóa", "6.4 (Q-002 mandatory non-event)"),
    ("đánh giá môn học", "2.2 (Q-013 mandatory non-event)"),
    ("khảo sát lấy ý kiến sinh viên về hoạt động giảng dạy", "2.2 (Q-013 mandatory non-event)"),
    ("tuyển thành viên câu lạc bộ", "1.8/3.4 (Q-017 open membership recruitment)"),
    ("tuyển thành viên clb", "1.8/3.4 (Q-017 open membership recruitment)"),
    ("tuyển cộng tác viên ban chấp hành", "3.14/4.4 (Q-010 personal role non-event)"),
)

_CUES_3_8_EXPLICIT: Tuple[str, ...] = (
    "tư vấn tuyển sinh",
    "ngày hội việc làm",
    "job fair",
    "career fair",
    "my jobs",
    "hướng nghiệp tuyển sinh",
)

_CUES_4_5_DONATION: Tuple[str, ...] = (
    "quyên góp",
    "gây quỹ",
    "ủng hộ đồng bào",
    "ủng hộ lũ lụt",
    "mua hàng gây quỹ",
    "bán hàng gây quỹ",
    "đóng góp quỹ",
    "gian hàng gây quỹ",
)

_CUES_4_3_DIRECT_VOLUNTEER: Tuple[str, ...] = (
    "chiến dịch tình nguyện",
    "mùa hè xanh",
    "xuân tình nguyện",
    "chủ nhật xanh",
    "tiếp sức mùa thi",
    "tình nguyện viên",
    "ra quân tình nguyện",
    "thiện nguyện tại",
    "dọn rác",
)

_CUES_1_6_LARGE_ACADEMIC_COMP: Tuple[str, ...] = (
    "olympic",
    "icpc",
    "hackathon",
    "lập trình sinh viên",
    "cuộc thi học thuật",
    "cuộc thi nghiên cứu khoa học",
    "thi học thuật cấp khoa",
    "thi học thuật cấp trường",
    "kỳ thi toán sinh viên",
    "kỳ thi vật lý sinh viên",
)


@dataclass(frozen=True)
class TriggeredRule:
    """One explainable rule/guard evaluation outcome."""

    rule_id: str
    severity: str  # "block_predict" | "force_no_match" | "advisory"
    criterion_ref: Optional[str]
    message: str
    related_question: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "criterion_ref": self.criterion_ref,
            "message": self.message,
            "related_question": self.related_question,
        }


@dataclass(frozen=True)
class RuleValidationReport:
    """Aggregated rule validation report for one event."""

    triggered_rules: Tuple[TriggeredRule, ...]
    has_blocking_review_guard: bool
    has_force_no_match: bool
    non_event_signals: Tuple[str, ...]
    observable_cues_detected: Dict[str, Tuple[str, ...]]


class RubricRuleValidator:
    """Evaluates Rubric v3.2 eligibility, boundary, and insufficient-evidence rules."""

    def __init__(
        self,
        *,
        boundary_margin_19_35: float = 0.020,
        boundary_margin_16_35: float = 0.020,
        boundary_margin_31_35: float = 0.025,
        boundary_margin_43_45: float = 0.020,
        boundary_margin_38_19: float = 0.020,
        edge_case_min_margin: float = 0.035,
        contrastive_conflict_gap: float = 0.0,
        require_3_3_mobilization_cue: bool = True,
        min_text_tokens_for_auto_predict: int = 3,
        enforce_non_event_guard: bool = True,
    ) -> None:
        self.boundary_margin_19_35 = float(boundary_margin_19_35)
        self.boundary_margin_16_35 = float(boundary_margin_16_35)
        self.boundary_margin_31_35 = float(boundary_margin_31_35)
        self.boundary_margin_43_45 = float(boundary_margin_43_45)
        self.boundary_margin_38_19 = float(boundary_margin_38_19)
        self.edge_case_min_margin = float(edge_case_min_margin)
        self.contrastive_conflict_gap = float(contrastive_conflict_gap)
        self.require_3_3_mobilization_cue = bool(require_3_3_mobilization_cue)
        self.min_text_tokens_for_auto_predict = int(min_text_tokens_for_auto_predict)
        self.enforce_non_event_guard = bool(enforce_non_event_guard)

    @staticmethod
    def _find_cues(text_lower: str, cues: Tuple[str, ...]) -> Tuple[str, ...]:
        return tuple(c for c in cues if c in text_lower)

    def validate(
        self,
        *,
        event: Dict[str, Any],
        rubric: ValidatedRubric,
        group_result: GroupScoringResult,
        criterion_result: CriterionRetrievalResult,
    ) -> RuleValidationReport:
        """Run all Rubric v3.2 observable rule checks on the retrieved candidates."""
        title = normalize_event_text(event.get("title"))
        desc = normalize_event_text(event.get("description"))
        combined = f"{title} {desc}".strip()
        combined_lower = combined.lower()
        title_lower = title.lower()
        token_count = len(combined.split())

        rules: List[TriggeredRule] = []
        non_event_hits: List[str] = []

        # Detect observable semantic cues (auxiliary evidence only; never standalone hard classification)
        cues_detected: Dict[str, Tuple[str, ...]] = {
            "mobilization_3_3": self._find_cues(combined_lower, _MOBILIZATION_CUES),
            "admissions_or_job_fair_3_8": self._find_cues(combined_lower, _CUES_3_8_EXPLICIT),
            "donation_fundraising_4_5": self._find_cues(combined_lower, _CUES_4_5_DONATION),
            "direct_volunteer_4_3": self._find_cues(combined_lower, _CUES_4_3_DIRECT_VOLUNTEER),
            "large_academic_comp_1_6": self._find_cues(combined_lower, _CUES_1_6_LARGE_ACADEMIC_COMP),
        }

        # 1. Explicit non-event / mandatory activity signals (Q-002, Q-013, Q-010, Q-017)
        if self.enforce_non_event_guard:
            for cue, tag in _NON_EVENT_MANDATORY_CUES:
                if cue in title_lower or (cue in combined_lower and len(desc) < 220):
                    non_event_hits.append(f"{cue} -> {tag}")
            if non_event_hits:
                is_strict_mandatory = any(("6.4" in h or "2.2" in h) for h in non_event_hits)
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_NON_EVENT_SIGNAL",
                        severity="force_no_match" if is_strict_mandatory else "block_predict",
                        criterion_ref=criterion_result.top_criterion.criterion_ref
                        if criterion_result.top_criterion
                        else None,
                        message=(
                            "Observable non-event / mandatory-activity signal detected: "
                            + "; ".join(non_event_hits)
                        ),
                        related_question="Q-002/Q-013/Q-017",
                    )
                )

        top1: Optional[CriterionScoreEntry] = criterion_result.top_criterion
        top2: Optional[CriterionScoreEntry] = criterion_result.second_criterion
        margin = criterion_result.criterion_margin

        if top1 is None:
            return RuleValidationReport(
                triggered_rules=tuple(rules),
                has_blocking_review_guard=any(r.severity == "block_predict" for r in rules),
                has_force_no_match=any(r.severity == "force_no_match" for r in rules),
                non_event_signals=tuple(non_event_hits),
                observable_cues_detected=cues_detected,
            )

        spec = rubric.get_criterion(top1.criterion_ref)

        # 2. Strict eligibility filter (dynamically checked from Rubric v3.2)
        if spec is None or spec.event_matchable is not True:
            status_label = spec.event_matchable_status if spec else "missing"
            rules.append(
                TriggeredRule(
                    rule_id="GUARD_ELIGIBILITY",
                    severity="block_predict",
                    criterion_ref=top1.criterion_ref,
                    message=(
                        f"Criterion {top1.criterion_ref} has event_matchable={status_label}; "
                        "ineligible for automatic event prediction."
                    ),
                )
            )

        # 3. Insufficient observable text evidence
        if token_count < self.min_text_tokens_for_auto_predict:
            rules.append(
                TriggeredRule(
                    rule_id="GUARD_INSUFFICIENT_EVIDENCE",
                    severity="block_predict",
                    criterion_ref=top1.criterion_ref,
                    message=(
                        f"Input text has only {token_count} tokens (< {self.min_text_tokens_for_auto_predict}); "
                        "insufficient observable evidence for auto-prediction."
                    ),
                )
            )

        # 4. Edge-case criterion guard (e.g. 4.6 marked `edge_case: true` per Q-012)
        if spec is not None and spec.edge_case and margin < self.edge_case_min_margin:
            rules.append(
                TriggeredRule(
                    rule_id="GUARD_EDGE_CASE",
                    severity="block_predict",
                    criterion_ref=top1.criterion_ref,
                    message=(
                        f"Criterion {top1.criterion_ref} is marked edge_case=true (Q-012) and "
                        f"margin={margin:.4f} < {self.edge_case_min_margin:.3f}."
                    ),
                    related_question="Q-012",
                )
            )

        # 5. Criterion 3.3 explicit mobilization cue guard (Q-009 open)
        if self.require_3_3_mobilization_cue and top1.criterion_ref == "3.3":
            if not cues_detected["mobilization_3_3"]:
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_3_3_MOBILIZATION",
                        severity="block_predict",
                        criterion_ref="3.3",
                        message=(
                            "Criterion 3.3 predicted without observable mobilization cue "
                            "('huy động lực lượng / huy động sinh viên / triệu tập'); requires human review."
                        ),
                        related_question="Q-009",
                    )
                )

        # 6. Contrastive / negative evidence conflict guard
        if top1.max_negative_similarity is not None:
            gap = top1.positive_score - top1.max_negative_similarity
            if gap < self.contrastive_conflict_gap:
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_CONTRASTIVE_CONFLICT",
                        severity="block_predict",
                        criterion_ref=top1.criterion_ref,
                        message=(
                            f"Negative/contrastive similarity ({top1.max_negative_similarity:.4f}) rivals "
                            f"positive score ({top1.positive_score:.4f}, gap={gap:.4f} < {self.contrastive_conflict_gap:.3f})."
                        ),
                    )
                )

        # 7. Boundary pair guards (only when competing pair is Top-1 vs Top-2 with narrow margin)
        if top2 is not None:
            pair = {top1.criterion_ref, top2.criterion_ref}
            if pair == {"1.9", "3.5"} and margin < self.boundary_margin_19_35:
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_BOUNDARY_1_9_VS_3_5",
                        severity="block_predict",
                        criterion_ref=top1.criterion_ref,
                        message=(
                            f"Narrow 1.9 vs 3.5 boundary (margin={margin:.4f} < {self.boundary_margin_19_35:.3f}): "
                            "distinguish academic/career seminar (1.9) from class/club movement activity (3.5)."
                        ),
                        related_question="Q-001",
                    )
                )
            elif pair == {"1.6", "3.5"} and margin < self.boundary_margin_16_35:
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_BOUNDARY_1_6_VS_3_5",
                        severity="block_predict",
                        criterion_ref=top1.criterion_ref,
                        message=(
                            f"Narrow 1.6 vs 3.5 boundary (margin={margin:.4f} < {self.boundary_margin_16_35:.3f}): "
                            "verify recurring faculty/school academic competition (1.6) vs short club/class activity (3.5)."
                        ),
                        related_question="Q-001",
                    )
                )
            elif pair == {"3.1", "3.5"} and margin < self.boundary_margin_31_35:
                rules.append(
                    TriggeredRule(
                        rule_id="GUARD_BOUNDARY_3_1_VS_3_5",
                        severity="block_predict",
                        criterion_ref=top1.criterion_ref,
                        message=(
                            f"Narrow 3.1 vs 3.5 boundary (margin={margin:.4f} < {self.boundary_margin_31_35:.3f}): "
                            "verify political/history/arts/sports competition scope (3.1) vs movement activity (3.5; Q-005 open)."
                        ),
                        related_question="Q-005",
                    )
                )
            elif pair == {"4.3", "4.5"} and margin < self.boundary_margin_43_45:
                # Only block if observable cues don't unambiguously resolve the pair
                has_don = bool(cues_detected["donation_fundraising_4_5"])
                has_vol = bool(cues_detected["direct_volunteer_4_3"])
                resolved_by_cue = (
                    (top1.criterion_ref == "4.5" and has_don and not has_vol)
                    or (top1.criterion_ref == "4.3" and has_vol and not has_don)
                )
                if not resolved_by_cue:
                    rules.append(
                        TriggeredRule(
                            rule_id="GUARD_BOUNDARY_4_3_VS_4_5",
                            severity="block_predict",
                            criterion_ref=top1.criterion_ref,
                            message=(
                                f"Narrow 4.3 vs 4.5 boundary (margin={margin:.4f} < {self.boundary_margin_43_45:.3f}): "
                                "verify direct volunteering (4.3) vs donation/fundraising-only (4.5)."
                            ),
                            related_question="Q-011",
                        )
                    )
            elif pair == {"3.8", "1.9"} and margin < self.boundary_margin_38_19:
                has_38 = bool(cues_detected["admissions_or_job_fair_3_8"])
                if not (top1.criterion_ref == "3.8" and has_38):
                    rules.append(
                        TriggeredRule(
                            rule_id="GUARD_BOUNDARY_3_8_VS_1_9",
                            severity="block_predict",
                            criterion_ref=top1.criterion_ref,
                            message=(
                                f"Narrow 3.8 vs 1.9 boundary (margin={margin:.4f} < {self.boundary_margin_38_19:.3f}): "
                                "verify admissions counseling/Job Fair (3.8) vs career orientation workshop (1.9)."
                            ),
                            related_question="Q-014",
                        )
                    )

        # 8. Advisory: group-criterion disagreement check (soft warning; handled in decision handler too)
        if group_result.top_group is not None and top1.group_ref != group_result.top_group:
            rules.append(
                TriggeredRule(
                    rule_id="GUARD_GROUP_CRITERION_DISAGREEMENT",
                    severity="block_predict",
                    criterion_ref=top1.criterion_ref,
                    message=(
                        f"Top group ({group_result.top_group}) disagrees with Top criterion group "
                        f"({top1.criterion_ref} in {top1.group_ref})."
                    ),
                )
            )

        # 9. Advisory: record if top candidate has open Rubric questions (informational, does not auto-block all events)
        open_qs = rubric.get_open_questions_for_criterion(top1.criterion_ref)
        specific_open = [q for q in open_qs if "ALL" not in (q.get("affected") or [])]
        if specific_open:
            q_ids = ", ".join(str(q.get("id")) for q in specific_open)
            rules.append(
                TriggeredRule(
                    rule_id="ADVISORY_OPEN_POLICY_QUESTION",
                    severity="advisory",
                    criterion_ref=top1.criterion_ref,
                    message=f"Criterion {top1.criterion_ref} references open policy question(s): {q_ids}.",
                    related_question=q_ids,
                )
            )

        return RuleValidationReport(
            triggered_rules=tuple(rules),
            has_blocking_review_guard=any(r.severity == "block_predict" for r in rules),
            has_force_no_match=any(r.severity == "force_no_match" for r in rules),
            non_event_signals=tuple(non_event_hits),
            observable_cues_detected=cues_detected,
        )
