"""Standardized JSON-serializable output serializer for Only-Rubric v3.2 predictions."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from src.classification.only_rubric.boundary_reranker import BoundaryRerankEvent
from src.classification.only_rubric.criterion_retriever import CriterionRetrievalResult
from src.classification.only_rubric.decision_handler import OnlyRubricDecision
from src.classification.only_rubric.group_scorer import GroupScoringResult
from src.classification.only_rubric.rubric_loader import ValidatedRubric
from src.classification.only_rubric.rule_validator import RuleValidationReport

EVENT_ONLY_DISCLAIMER = (
    "Classifies announcement event type against Rubric v3.2 only. Does NOT verify "
    "individual student attendance, completion, role, labor hours, certificates, or DRL point awards."
)


def serialize_only_rubric_result(
    *,
    decision: OnlyRubricDecision,
    rubric: ValidatedRubric,
    group_result: Optional[GroupScoringResult],
    criterion_result: Optional[CriterionRetrievalResult],
    rule_report: Optional[RuleValidationReport],
    embedding_model: str,
    embedding_model_revision: str,
    config_hash: str,
    query_profile: str,
    top_k_groups: int = 4,
    top_k_criteria: int = 5,
    event_id: Optional[Any] = None,
    boundary_rerank_events: Sequence[BoundaryRerankEvent] = (),
) -> Dict[str, Any]:
    """Serialize all Only-Rubric v3.2 decision, score, evidence, and provenance fields."""
    top1 = criterion_result.top_criterion if criterion_result else None
    top2 = criterion_result.second_criterion if criterion_result else None

    top_groups_list: List[Dict[str, Any]] = (
        [g.to_dict() for g in group_result.ranked_groups[:top_k_groups]] if group_result else []
    )
    top_criteria_list: List[Dict[str, Any]] = (
        [c.to_dict() for c in criterion_result.ranked_criteria[:top_k_criteria]] if criterion_result else []
    )

    supporting_evidence: List[Dict[str, Any]] = (
        [h.to_dict() for h in top1.top_positive_hits] if top1 else []
    )
    contrastive_evidence: List[Dict[str, Any]] = (
        [h.to_dict() for h in top1.top_negative_hits] if top1 else []
    )

    triggered_rules: List[Dict[str, Any]] = (
        [r.to_dict() for r in rule_report.triggered_rules] if rule_report else []
    )

    return {
        "event_id": event_id,
        "status": decision.status,
        "predicted_group": decision.predicted_group,
        "predicted_criterion": decision.predicted_criterion,
        "predicted_criterion_name": decision.predicted_criterion_name,
        "top1_candidate_group": decision.top1_candidate_group,
        "top1_candidate_criterion": decision.top1_candidate_criterion,
        "top_k_groups": top_groups_list,
        "top_k_criteria": top_criteria_list,
        "scores": {
            "top1_score": round(float(top1.final_score), 6) if top1 else None,
            "top2_score": round(float(top2.final_score), 6) if top2 else None,
            "top1_positive_score": round(float(top1.positive_score), 6) if top1 else None,
            "top1_raw_similarity": round(float(top1.max_raw_positive_similarity), 6) if top1 else None,
            "top1_negative_similarity": (
                round(float(top1.max_negative_similarity), 6)
                if (top1 and top1.max_negative_similarity is not None)
                else None
            ),
            "top1_contrastive_penalty": round(float(top1.contrastive_penalty), 6) if top1 else None,
            "group_margin": round(float(group_result.group_margin), 6) if group_result else 0.0,
            "criterion_margin": round(float(criterion_result.criterion_margin), 6) if criterion_result else 0.0,
            "score_semantics": "cosine_similarity_proxy_not_probability",
        },
        "calibration": {
            "calibrated": decision.calibrated,
            "calibrated_probability": (
                round(float(decision.calibrated_probability), 6)
                if decision.calibrated_probability is not None
                else None
            ),
            "calibrator_id": decision.calibrator_id,
            "policy_name": decision.policy_name,
            "threshold_status": decision.threshold_status,
        },
        "evidence": {
            "supporting_rubric_prototypes": supporting_evidence,
            "contrastive_rubric_prototypes": contrastive_evidence,
            "family_scores": (
                {k: round(float(v), 6) for k, v in sorted(top1.family_scores.items())} if top1 else {}
            ),
            "family_contributions": (
                {k: round(float(v), 6) for k, v in sorted(top1.family_contributions.items())} if top1 else {}
            ),
            "observable_cues": (
                {k: list(v) for k, v in rule_report.observable_cues_detected.items() if v}
                if rule_report
                else {}
            ),
            "boundary_rerank_events": [ev.to_dict() for ev in boundary_rerank_events],
        },
        "triggered_rules": triggered_rules,
        "review_reasons": list(decision.review_reasons),
        "no_match_reasons": list(decision.no_match_reasons),
        "metadata": {
            "classifier": "only_rubric_v3_2",
            "sample_branch_used": False,
            "rubric_version": rubric.version,
            "rubric_sha256": rubric.rubric_sha256,
            "anchor_bank_sha256": rubric.anchor_bank_sha256,
            "eligible_groups": list(rubric.eligible_groups),
            "eligible_criteria_count": len(rubric.eligible_criteria),
            "embedding_model": embedding_model,
            "embedding_model_revision": embedding_model_revision,
            "classifier_config_hash": config_hash,
            "query_profile": query_profile,
            "selected_groups": list(group_result.selected_groups) if group_result else [],
            "pruned_global_top1": bool(criterion_result.pruned_global_top1) if criterion_result else False,
            "event_classification_only_disclaimer": EVENT_ONLY_DISCLAIMER,
        },
    }
