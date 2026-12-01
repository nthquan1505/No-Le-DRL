"""Student-level DRL classification (Article 7) and disciplinary/enrollment overrides (Article 8).

Strictly separated from event-level scoring (`calculate_event_score`).
"""

from __future__ import annotations

from typing import List, Optional

from src.scoring.models import (
    DisciplineLevel,
    DRLRank,
    EnrollmentStatus,
    SourceReference,
    StudentPolicyInput,
    StudentPolicyResult,
)
from src.scoring.rule_loader import ScoringRuleCatalog, load_scoring_rules

_ARTICLE_7_8_REF = SourceReference(
    document="res/drl2025.pdf",
    section="Article 7 & Article 8",
    page=120,
    pdf_page=5,
)

# Rank ordering from lowest to highest for disciplinary rank capping
_RANK_ORDER = {
    DRLRank.KEM: 0,
    DRLRank.YEU: 1,
    DRLRank.TRUNG_BINH: 2,
    DRLRank.KHA: 3,
    DRLRank.TOT: 4,
    DRLRank.XUAT_SAC: 5,
}


def classify_drl_rank(score: Optional[float]) -> DRLRank:
    """Classify a semester/year/course numeric DRL score under Article 7.2."""
    if score is None:
        return DRLRank.NOT_EVALUATED
    val = float(score)
    if val >= 90.0:
        return DRLRank.XUAT_SAC
    if val >= 80.0:
        return DRLRank.TOT
    if val >= 65.0:
        return DRLRank.KHA
    if val >= 50.0:
        return DRLRank.TRUNG_BINH
    if val >= 35.0:
        return DRLRank.YEU
    return DRLRank.KEM


class StudentEvaluationPolicy:
    """Applies Article 7 & Article 8 student-level and disciplinary policies."""

    def __init__(self, rules: Optional[ScoringRuleCatalog] = None) -> None:
        self.rules = rules if rules is not None else load_scoring_rules()

    def should_waive_deductions(self, policy_input: StudentPolicyInput) -> bool:
        """Article 8.8: Late-graduation students with no law violation/discipline incur no deductions."""
        return (
            policy_input.enrollment_status == EnrollmentStatus.LATE_GRADUATION
            and not policy_input.has_law_violation
            and policy_input.discipline_level == DisciplineLevel.NONE
        )

    def apply_semester_policy(
        self,
        semester_score: Optional[float],
        policy_input: StudentPolicyInput,
    ) -> StudentPolicyResult:
        """Apply Article 8 disciplinary & enrollment overrides to a semester DRL score."""
        overrides: List[str] = []
        overrides_cfg = self.rules.aggregation.get("article8_overrides") or {}
        pre_rank = classify_drl_rank(semester_score)

        # Article 8.3 & 8.4: Suspension / Expulsion -> not evaluated
        if policy_input.discipline_level == DisciplineLevel.SUSPENSION:
            return StudentPolicyResult(
                evaluated=False,
                pre_policy_score=semester_score,
                final_score=None,
                pre_policy_rank=pre_rank.value,
                final_rank=DRLRank.NOT_EVALUATED.value,
                deductions_waived=False,
                overrides_applied=["ARTICLE_8_3_SUSPENSION_NOT_EVALUATED"],
                source_reference=_ARTICLE_7_8_REF,
                reason="Student under academic suspension is not evaluated during the suspension period (Article 8.3).",
            )
        if policy_input.discipline_level == DisciplineLevel.EXPULSION:
            return StudentPolicyResult(
                evaluated=False,
                pre_policy_score=semester_score,
                final_score=None,
                pre_policy_rank=pre_rank.value,
                final_rank=DRLRank.NOT_EVALUATED.value,
                deductions_waived=False,
                overrides_applied=["ARTICLE_8_4_EXPULSION_NOT_EVALUATED"],
                source_reference=_ARTICLE_7_8_REF,
                reason="Expelled student receives no DRL evaluation (Article 8.4).",
            )

        # Article 8.8 (second sentence): Completed curriculum awaiting graduation -> not evaluated
        if policy_input.enrollment_status == EnrollmentStatus.COMPLETED_AWAITING_GRADUATION:
            return StudentPolicyResult(
                evaluated=False,
                pre_policy_score=semester_score,
                final_score=None,
                pre_policy_rank=pre_rank.value,
                final_rank=DRLRank.NOT_EVALUATED.value,
                deductions_waived=False,
                overrides_applied=["ARTICLE_8_8_COMPLETED_CURRICULUM_NOT_EVALUATED"],
                source_reference=_ARTICLE_7_8_REF,
                reason="Student who completed curriculum but has not met graduation conditions is not evaluated (Article 8.8).",
            )

        # Article 8.5: Temporary leave or no registered courses -> fixed 50 (Average / Trung bình)
        if policy_input.enrollment_status in (
            EnrollmentStatus.TEMPORARY_LEAVE,
            EnrollmentStatus.NO_REGISTERED_COURSES,
        ):
            fixed_score = float(overrides_cfg.get("temporary_leave_or_no_courses_score", 50))
            return StudentPolicyResult(
                evaluated=True,
                pre_policy_score=semester_score,
                final_score=fixed_score,
                pre_policy_rank=pre_rank.value,
                final_rank=DRLRank.TRUNG_BINH.value,
                deductions_waived=False,
                overrides_applied=["ARTICLE_8_5_FIXED_50_TRUNG_BINH"],
                source_reference=_ARTICLE_7_8_REF,
                reason=(
                    f"Enrollment status '{policy_input.enrollment_status.value}' sets semester DRL "
                    f"to {fixed_score:g} (Trung bình) under Article 8.5."
                ),
            )

        deductions_waived = self.should_waive_deductions(policy_input)
        if deductions_waived:
            overrides.append("ARTICLE_8_8_LATE_GRADUATION_NO_DEDUCTIONS")

        final_score = semester_score
        final_rank = pre_rank

        # Article 8.1: Reprimand -> cannot exceed Khá (Fair, max 79)
        if policy_input.discipline_level == DisciplineLevel.REPRIMAND and final_score is not None:
            max_score = float(overrides_cfg.get("reprimand_max_score", 79))
            if _RANK_ORDER[final_rank] > _RANK_ORDER[DRLRank.KHA]:
                final_rank = DRLRank.KHA
                final_score = min(final_score, max_score)
                overrides.append("ARTICLE_8_1_REPRIMAND_CAP_KHA")

        # Article 8.2: Warning -> cannot exceed Trung bình (Average, max 64)
        if policy_input.discipline_level == DisciplineLevel.WARNING and final_score is not None:
            max_score = float(overrides_cfg.get("warning_max_score", 64))
            if _RANK_ORDER[final_rank] > _RANK_ORDER[DRLRank.TRUNG_BINH]:
                final_rank = DRLRank.TRUNG_BINH
                final_score = min(final_score, max_score)
                overrides.append("ARTICLE_8_2_WARNING_CAP_TRUNG_BINH")

        if policy_input.council_decision_note:
            overrides.append(f"ARTICLE_8_12_COUNCIL_NOTE:{policy_input.council_decision_note}")

        reason = (
            f"Applied Article 8 overrides: {', '.join(overrides)}."
            if overrides
            else "No Article 8 disciplinary or enrollment overrides triggered."
        )
        return StudentPolicyResult(
            evaluated=final_score is not None,
            pre_policy_score=semester_score,
            final_score=final_score,
            pre_policy_rank=pre_rank.value,
            final_rank=final_rank.value,
            deductions_waived=deductions_waived,
            overrides_applied=overrides,
            source_reference=_ARTICLE_7_8_REF,
            reason=reason,
        )
