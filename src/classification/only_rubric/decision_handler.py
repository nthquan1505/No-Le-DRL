"""Standalone native decision policy for the Only-Rubric v3.2 classifier.

Does NOT use `CONSERVATIVE_SHADOW_FALLBACK` and does NOT depend on Sample branch
agreement or Two-Branch thresholds.

Evaluates seven independent decision axes:
  1. Top-1 absolute score (`no_match_score_threshold`, `min_predict_score`)
  2. Top-1 vs Top-2 criterion margin (`min_criterion_margin`)
  3. Stage-1 group margin (`min_group_margin`)
  4. Multi-family prototype support (`min_supporting_families`, capped at available families)
  5. Positive vs negative/contrastive evidence separation
  6. Blocking vs advisory guards from `RubricRuleValidator`
  7. Optional validated calibrator probability (ONLY when a validated calibrator is provided;
     cosine similarities, scores, and margins are NEVER represented as probabilities).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol, Tuple

from src.classification.only_rubric.criterion_retriever import CriterionRetrievalResult
from src.classification.only_rubric.group_scorer import GroupScoringResult
from src.classification.only_rubric.rubric_loader import ValidatedRubric
from src.classification.only_rubric.rule_validator import RuleValidationReport


class ValidatedCalibrator(Protocol):
    """Protocol for an out-of-fold validated probability calibrator."""

    calibrator_id: str

    def predict_probability(self, features: Dict[str, float]) -> float:
        """Return calibrated P(top1_correct | features) in [0, 1]."""


@dataclass(frozen=True)
class DecisionPolicyConfig:
    """Configuration for the standalone Only-Rubric decision policy."""

    policy_name: str = "only_rubric_native_v3_2"
    threshold_status: str = "experimental_validation_selected_not_ctsv_approved"
    no_match_score_threshold: float = 0.72
    min_predict_score: float = 0.80
    min_criterion_margin: float = 0.015
    min_group_margin: float = 0.005
    min_supporting_families: int = 2
    min_positive_vs_negative_gap: float = 0.0
    require_group_criterion_alignment: bool = True
    min_calibrated_probability: Optional[float] = None


@dataclass(frozen=True)
class OnlyRubricDecision:
    """Final status decision produced by `OnlyRubricDecisionHandler`."""

    status: str  # "PREDICTED" | "NEEDS_REVIEW" | "NO_MATCH" | "SKIPPED_NOT_EVENT"
    predicted_group: Optional[str]
    predicted_criterion: Optional[str]
    predicted_criterion_name: Optional[str]
    top1_candidate_group: Optional[str]
    top1_candidate_criterion: Optional[str]
    calibrated: bool
    calibrated_probability: Optional[float]
    calibrator_id: Optional[str]
    policy_name: str
    threshold_status: str
    review_reasons: Tuple[str, ...]
    no_match_reasons: Tuple[str, ...]


class OnlyRubricDecisionHandler:
    """Native Only-Rubric decision handler producing PREDICTED / NEEDS_REVIEW / NO_MATCH."""

    def __init__(
        self,
        *,
        config: Optional[DecisionPolicyConfig] = None,
        calibrator: Optional[ValidatedCalibrator] = None,
    ) -> None:
        self.config = config or DecisionPolicyConfig()
        self.calibrator = calibrator

    def build_skipped(self, reason: str) -> OnlyRubricDecision:
        return OnlyRubricDecision(
            status="SKIPPED_NOT_EVENT",
            predicted_group=None,
            predicted_criterion=None,
            predicted_criterion_name=None,
            top1_candidate_group=None,
            top1_candidate_criterion=None,
            calibrated=False,
            calibrated_probability=None,
            calibrator_id=None,
            policy_name=self.config.policy_name,
            threshold_status=self.config.threshold_status,
            review_reasons=(reason,),
            no_match_reasons=(),
        )

    def decide(
        self,
        *,
        rubric: ValidatedRubric,
        group_result: GroupScoringResult,
        criterion_result: CriterionRetrievalResult,
        rule_report: RuleValidationReport,
    ) -> OnlyRubricDecision:
        """Apply standalone Only-Rubric decision rules."""
        cfg = self.config
        top1 = criterion_result.top_criterion

        # Case 1: Explicit non-event mandatory signal (e.g. Q-002 Tuần SHCD, Q-013 Đánh giá môn học)
        if rule_report.has_force_no_match:
            reasons = tuple(
                r.message for r in rule_report.triggered_rules if r.severity == "force_no_match"
            )
            return OnlyRubricDecision(
                status="NO_MATCH",
                predicted_group=None,
                predicted_criterion=None,
                predicted_criterion_name=None,
                top1_candidate_group=top1.group_ref if top1 else None,
                top1_candidate_criterion=top1.criterion_ref if top1 else None,
                calibrated=False,
                calibrated_probability=None,
                calibrator_id=None,
                policy_name=cfg.policy_name,
                threshold_status=cfg.threshold_status,
                review_reasons=(),
                no_match_reasons=reasons,
            )

        # Case 2: No eligible candidate or below NO_MATCH floor
        if top1 is None:
            return OnlyRubricDecision(
                status="NO_MATCH",
                predicted_group=None,
                predicted_criterion=None,
                predicted_criterion_name=None,
                top1_candidate_group=None,
                top1_candidate_criterion=None,
                calibrated=False,
                calibrated_probability=None,
                calibrator_id=None,
                policy_name=cfg.policy_name,
                threshold_status=cfg.threshold_status,
                review_reasons=(),
                no_match_reasons=("no_eligible_rubric_criterion_candidate",),
            )

        if top1.final_score < cfg.no_match_score_threshold:
            return OnlyRubricDecision(
                status="NO_MATCH",
                predicted_group=None,
                predicted_criterion=None,
                predicted_criterion_name=None,
                top1_candidate_group=top1.group_ref,
                top1_candidate_criterion=top1.criterion_ref,
                calibrated=False,
                calibrated_probability=None,
                calibrator_id=None,
                policy_name=cfg.policy_name,
                threshold_status=cfg.threshold_status,
                review_reasons=(),
                no_match_reasons=(
                    f"top1_score_below_no_match_threshold "
                    f"(score={top1.final_score:.4f} < {cfg.no_match_score_threshold:.4f})",
                ),
            )

        # Optional validated calibrator (NEVER fakes probability from raw cosine)
        cal_prob: Optional[float] = None
        cal_id: Optional[str] = None
        is_calibrated = False
        if self.calibrator is not None:
            feats = {
                "top1_score": float(top1.final_score),
                "positive_score": float(top1.positive_score),
                "max_raw_similarity": float(top1.max_raw_positive_similarity),
                "criterion_margin": float(criterion_result.criterion_margin),
                "group_margin": float(group_result.group_margin),
                "supporting_families": float(top1.supporting_families_count),
                "contrastive_penalty": float(top1.contrastive_penalty),
                "group_aligned": 1.0 if (group_result.top_group == top1.group_ref) else 0.0,
            }
            cal_prob = float(max(0.0, min(1.0, self.calibrator.predict_probability(feats))))
            cal_id = str(getattr(self.calibrator, "calibrator_id", "validated_calibrator"))
            is_calibrated = True

        # Accumulate review reasons across all standalone Only-Rubric criteria
        review_reasons: List[str] = []

        # Axis 1: Blocking guards from RubricRuleValidator
        for tr in rule_report.triggered_rules:
            if tr.severity == "block_predict":
                if tr.rule_id == "GUARD_GROUP_CRITERION_DISAGREEMENT" and not cfg.require_group_criterion_alignment:
                    continue
                review_reasons.append(f"{tr.rule_id}: {tr.message}")

        # Axis 2: Top-1 absolute score threshold
        if top1.final_score < cfg.min_predict_score:
            review_reasons.append(
                f"LOW_TOP1_SCORE: top1_score={top1.final_score:.4f} < min_predict_score={cfg.min_predict_score:.4f}"
            )

        # Axis 3: Criterion margin threshold
        if criterion_result.criterion_margin < cfg.min_criterion_margin:
            review_reasons.append(
                f"NARROW_CRITERION_MARGIN: criterion_margin={criterion_result.criterion_margin:.4f} "
                f"< min_criterion_margin={cfg.min_criterion_margin:.4f}"
            )

        # Axis 4: Group margin threshold (only when >= 2 eligible groups exist)
        if len(group_result.ranked_groups) >= 2 and group_result.group_margin < cfg.min_group_margin:
            review_reasons.append(
                f"NARROW_GROUP_MARGIN: group_margin={group_result.group_margin:.4f} "
                f"< min_group_margin={cfg.min_group_margin:.4f}"
            )

        # Axis 5: Multi-family support (capped at number of families actually present for this criterion)
        available_families = len(top1.family_scores)
        req_fams = min(int(cfg.min_supporting_families), max(1, available_families))
        if top1.supporting_families_count < req_fams:
            review_reasons.append(
                f"INSUFFICIENT_FAMILY_SUPPORT: supporting_families={top1.supporting_families_count} "
                f"< required={req_fams} (available={available_families})"
            )

        # Axis 6: Positive vs negative/contrastive gap
        if top1.max_negative_similarity is not None:
            gap = top1.positive_score - top1.max_negative_similarity
            if gap < cfg.min_positive_vs_negative_gap and not any(
                "GUARD_CONTRASTIVE_CONFLICT" in r for r in review_reasons
            ):
                review_reasons.append(
                    f"WEAK_POSITIVE_VS_NEGATIVE_GAP: pos_neg_gap={gap:.4f} "
                    f"< min_positive_vs_negative_gap={cfg.min_positive_vs_negative_gap:.4f}"
                )

        # Axis 7: Calibrated probability threshold (only when a validated calibrator is attached)
        if is_calibrated and cfg.min_calibrated_probability is not None and cal_prob is not None:
            if cal_prob < cfg.min_calibrated_probability:
                review_reasons.append(
                    f"LOW_CALIBRATED_PROBABILITY: p={cal_prob:.4f} < {cfg.min_calibrated_probability:.4f}"
                )

        # Final status resolution
        if review_reasons:
            return OnlyRubricDecision(
                status="NEEDS_REVIEW",
                predicted_group=None,
                predicted_criterion=None,
                predicted_criterion_name=None,
                top1_candidate_group=top1.group_ref,
                top1_candidate_criterion=top1.criterion_ref,
                calibrated=is_calibrated,
                calibrated_probability=cal_prob,
                calibrator_id=cal_id,
                policy_name=cfg.policy_name,
                threshold_status=cfg.threshold_status,
                review_reasons=tuple(review_reasons),
                no_match_reasons=(),
            )

        # Final hard safety: ensure predicted criterion is strictly event_matchable=True
        spec = rubric.get_criterion(top1.criterion_ref)
        if spec is None or spec.event_matchable is not True:
            return OnlyRubricDecision(
                status="NEEDS_REVIEW",
                predicted_group=None,
                predicted_criterion=None,
                predicted_criterion_name=None,
                top1_candidate_group=top1.group_ref,
                top1_candidate_criterion=top1.criterion_ref,
                calibrated=is_calibrated,
                calibrated_probability=cal_prob,
                calibrator_id=cal_id,
                policy_name=cfg.policy_name,
                threshold_status=cfg.threshold_status,
                review_reasons=("ELIGIBILITY_SAFETY_FALLBACK: criterion is not event_matchable=true",),
                no_match_reasons=(),
            )

        return OnlyRubricDecision(
            status="PREDICTED",
            predicted_group=spec.group_ref,
            predicted_criterion=spec.ref,
            predicted_criterion_name=spec.official_name,
            top1_candidate_group=spec.group_ref,
            top1_candidate_criterion=spec.ref,
            calibrated=is_calibrated,
            calibrated_probability=cal_prob,
            calibrator_id=cal_id,
            policy_name=cfg.policy_name,
            threshold_status=cfg.threshold_status,
            review_reasons=(),
            no_match_reasons=(),
        )
