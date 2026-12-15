"""Independent Only-Rubric v3.2 classifier and AlgorithmRegistry adapter.

Strictly independent of Sample Retrieval, Sample KNN, Sample embeddings, Sample voting,
and Two-Branch outputs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Tuple

import numpy as np

from src.classification.algorithms.base_algorithm import (
    AlgorithmPrediction,
    BaseClassificationAlgorithm,
)
from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    check_event_classifiable,
)
from src.classification.only_rubric.boundary_reranker import BoundaryPairReranker
from src.classification.only_rubric.criterion_retriever import (
    CriterionRetriever,
    DEFAULT_FAMILY_WEIGHTS,
)
from src.classification.only_rubric.decision_handler import (
    DecisionPolicyConfig,
    OnlyRubricDecisionHandler,
    ValidatedCalibrator,
)
from src.classification.only_rubric.embedding_cache import RubricEmbeddingCache
from src.classification.only_rubric.group_scorer import GroupScorer
from src.classification.only_rubric.prototype_builder import RubricPrototypeBuilder
from src.classification.only_rubric.rubric_loader import RubricV32Loader, ValidatedRubric
from src.classification.only_rubric.rule_validator import RubricRuleValidator
from src.classification.only_rubric.serializer import serialize_only_rubric_result
from src.embedder import BaseEmbedder

QUERY_PROFILE_ALIASES: Dict[str, str] = {
    "Q1_TITLE": "title",
    "Q2_TITLE_DESC": "title_description",
    "Q3_TITLE_DESC_FORMAT": "title_description_format",
    "title": "title",
    "title_description": "title_description",
    "title_description_format": "title_description_format",
}


@dataclass(frozen=True)
class OnlyRubricConfig:
    """Complete, serializable configuration for `OnlyRubricClassifier`."""

    query_profile: str = "Q2_TITLE_DESC"
    prototype_composition: str = "multi_prototype_contrastive"
    aggregation: str = "family_weighted"
    within_family_pooling: str = "top2_mean"
    top_k_families: int = 2
    family_weights: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_FAMILY_WEIGHTS))
    use_contrastive_reranking: bool = True
    contrastive_penalty_weight: float = 0.25
    contrastive_margin_offset: float = 0.02
    include_exclusion_rules_as_contrastive: bool = True
    max_anchors_per_criterion: Optional[int] = 12
    near_dup_jaccard_threshold: float = 0.88
    group_scoring_mode: str = "HYBRID_GROUP"
    hybrid_direct_weight: float = 0.35
    group_child_pooling: str = "max"
    candidate_strategy: str = "SOFT_HIERARCHICAL"
    top_k_groups: int = 2
    group_expand_margin: float = 0.03
    family_support_floor: float = 0.72
    decision_policy: DecisionPolicyConfig = field(default_factory=DecisionPolicyConfig)
    # Rule validator knobs
    boundary_margin_19_35: float = 0.020
    boundary_margin_16_35: float = 0.020
    boundary_margin_31_35: float = 0.025
    boundary_margin_43_45: float = 0.020
    boundary_margin_38_19: float = 0.020
    edge_case_min_margin: float = 0.035
    contrastive_conflict_gap: float = 0.0
    require_3_3_mobilization_cue: bool = True
    min_text_tokens_for_auto_predict: int = 3
    enforce_non_event_guard: bool = True
    # Pairwise boundary reranker (1.9<->3.5, 1.6<->3.5, 3.1<->3.5, 4.3<->4.5)
    enable_boundary_reranker: bool = True
    boundary_activation_gap: float = 0.035
    boundary_max_rerank_shift: float = 0.025
    boundary_cross_group_weight: float = 0.0
    boundary_cue_step: float = 0.008

    def canonical_query_profile(self) -> str:
        if self.query_profile not in QUERY_PROFILE_ALIASES:
            raise ValueError(
                f"Unsupported query_profile {self.query_profile!r}. "
                f"Expected one of {sorted(QUERY_PROFILE_ALIASES.keys())}."
            )
        return QUERY_PROFILE_ALIASES[self.query_profile]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def config_hash(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class OnlyRubricClassifier:
    """Standalone, end-to-end Only-Rubric v3.2 classifier (zero Sample branch dependency)."""

    def __init__(
        self,
        rubric: ValidatedRubric,
        *,
        config: Optional[OnlyRubricConfig] = None,
        embedder: Optional[BaseEmbedder] = None,
        embedding_cache: Optional[RubricEmbeddingCache] = None,
        cache_dir: Optional[Path | str] = None,
        calibrator: Optional[ValidatedCalibrator] = None,
        exclude_family_ids: Optional[Collection[str]] = None,
        exclude_splits: Optional[Collection[str]] = None,
        exclude_normalized_texts: Optional[Collection[str]] = None,
        exclude_anchor_ids: Optional[Collection[str]] = None,
        allowed_verification_statuses: Optional[Collection[str]] = None,
    ) -> None:
        self.rubric = rubric
        self.config = config or OnlyRubricConfig()
        self.config_hash = self.config.config_hash()

        self.cache = (
            embedding_cache
            if embedding_cache is not None
            else RubricEmbeddingCache(embedder=embedder, cache_dir=cache_dir)
        )

        self.prototype_builder = RubricPrototypeBuilder(
            composition=self.config.prototype_composition,
            max_anchors_per_criterion=self.config.max_anchors_per_criterion,
            near_dup_jaccard_threshold=self.config.near_dup_jaccard_threshold,
            include_exclusion_rules_as_contrastive=self.config.include_exclusion_rules_as_contrastive,
        )
        self.prototype_bank = self.prototype_builder.build(
            self.rubric,
            exclude_family_ids=exclude_family_ids,
            exclude_splits=exclude_splits,
            exclude_normalized_texts=exclude_normalized_texts,
            exclude_anchor_ids=exclude_anchor_ids,
            allowed_verification_statuses=allowed_verification_statuses,
        )
        self.prototype_index = self.cache.get_or_build_prototype_index(self.prototype_bank)

        self.group_scorer = GroupScorer(
            mode=self.config.group_scoring_mode,
            hybrid_direct_weight=self.config.hybrid_direct_weight,
            child_pooling=self.config.group_child_pooling,
        )
        self.criterion_retriever = CriterionRetriever(
            aggregation=self.config.aggregation,
            within_family_pooling=self.config.within_family_pooling,
            top_k_families=self.config.top_k_families,
            family_weights=self.config.family_weights,
            use_contrastive_reranking=self.config.use_contrastive_reranking,
            contrastive_penalty_weight=self.config.contrastive_penalty_weight,
            contrastive_margin_offset=self.config.contrastive_margin_offset,
            family_support_floor=self.config.family_support_floor,
        )
        self.rule_validator = RubricRuleValidator(
            boundary_margin_19_35=self.config.boundary_margin_19_35,
            boundary_margin_16_35=self.config.boundary_margin_16_35,
            boundary_margin_31_35=self.config.boundary_margin_31_35,
            boundary_margin_43_45=self.config.boundary_margin_43_45,
            boundary_margin_38_19=self.config.boundary_margin_38_19,
            edge_case_min_margin=self.config.edge_case_min_margin,
            contrastive_conflict_gap=self.config.contrastive_conflict_gap,
            require_3_3_mobilization_cue=self.config.require_3_3_mobilization_cue,
            min_text_tokens_for_auto_predict=self.config.min_text_tokens_for_auto_predict,
            enforce_non_event_guard=self.config.enforce_non_event_guard,
        )
        self.decision_handler = OnlyRubricDecisionHandler(
            config=self.config.decision_policy,
            calibrator=calibrator,
        )
        self.boundary_reranker = (
            BoundaryPairReranker(
                activation_gap=self.config.boundary_activation_gap,
                max_rerank_shift=self.config.boundary_max_rerank_shift,
                cross_group_direct_weight=self.config.boundary_cross_group_weight,
                cue_step=self.config.boundary_cue_step,
            )
            if self.config.enable_boundary_reranker
            else None
        )

    @classmethod
    def from_rubric_path(
        cls,
        rubric_path: Path | str,
        *,
        anchor_bank_path: Optional[Path | str] = None,
        expected_version_substring: Optional[str] = "v3.2",
        **kwargs: Any,
    ) -> "OnlyRubricClassifier":
        """Convenience constructor loading & validating Rubric v3.2 from disk."""
        rubric = RubricV32Loader.load(
            rubric_path,
            anchor_bank_path=anchor_bank_path,
            expected_version_substring=expected_version_substring,
            strict=True,
        )
        return cls(rubric=rubric, **kwargs)

    @staticmethod
    def build_query_body(event: Dict[str, Any], query_profile: str) -> str:
        """Build leakage-free query body using the project's canonical event_text_builder."""
        canonical = QUERY_PROFILE_ALIASES.get(query_profile, query_profile)
        # Pass empty prefix because `E5Embedder.encode_queries` applies `query: ` itself
        return build_classification_profile_text(event, profile=canonical, query_prefix="")

    def classify_with_vector(
        self,
        event: Dict[str, Any],
        query_vector: np.ndarray,
        *,
        query_profile_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Classify a single event given an already L2-normalized query vector."""
        profile_label = query_profile_override or self.config.query_profile
        event_id = event.get("event_id", event.get("record_id", event.get("post_id")))

        # Step 1: Score all eligible criteria globally first (needed for CHILD/HYBRID group scoring & recall audit)
        global_criteria = self.criterion_retriever.score_all_eligible_criteria(
            query_vector=query_vector,
            rubric=self.rubric,
            index=self.prototype_index,
        )
        global_scores_map = {e.criterion_ref: e.final_score for e in global_criteria}

        # Step 2: Score eligible groups (DIRECT_GROUP / CHILD_AGGREGATION / HYBRID_GROUP)
        top_k_g = (
            self.config.top_k_groups
            if self.config.candidate_strategy == "SOFT_HIERARCHICAL"
            else None
        )
        group_result = self.group_scorer.score_groups(
            query_vector=query_vector,
            rubric=self.rubric,
            index=self.prototype_index,
            criterion_scores_by_ref=global_scores_map,
            top_k_groups=top_k_g,
            group_expand_margin=self.config.group_expand_margin,
        )

        # Step 2b (Optional): Explainable pairwise boundary reranking for 1.9<->3.5, 1.6<->3.5, 3.1<->3.5, 4.3<->4.5
        boundary_events = ()
        if self.boundary_reranker is not None:
            direct_group_scores = {
                g.group_ref: float(g.direct_score)
                for g in group_result.ranked_groups
                if g.direct_score is not None
            }
            global_criteria, boundary_events = self.boundary_reranker.rerank(
                event=event,
                global_entries=global_criteria,
                direct_group_scores=direct_group_scores,
            )
            if boundary_events:
                global_scores_map = {e.criterion_ref: e.final_score for e in global_criteria}
                group_result = self.group_scorer.score_groups(
                    query_vector=query_vector,
                    rubric=self.rubric,
                    index=self.prototype_index,
                    criterion_scores_by_ref=global_scores_map,
                    top_k_groups=top_k_g,
                    group_expand_margin=self.config.group_expand_margin,
                )

        # Step 3: Retrieve criteria under GLOBAL_CRITERION or SOFT_HIERARCHICAL
        criterion_result = self.criterion_retriever.retrieve(
            global_entries=global_criteria,
            strategy=self.config.candidate_strategy,
            selected_groups=group_result.selected_groups,
        )

        # Step 4: Rule-based validation
        rule_report = self.rule_validator.validate(
            event=event,
            rubric=self.rubric,
            group_result=group_result,
            criterion_result=criterion_result,
        )

        # Step 5: Standalone native decision policy
        decision = self.decision_handler.decide(
            rubric=self.rubric,
            group_result=group_result,
            criterion_result=criterion_result,
            rule_report=rule_report,
        )

        # Step 6: Standardized output serialization
        return serialize_only_rubric_result(
            decision=decision,
            rubric=self.rubric,
            group_result=group_result,
            criterion_result=criterion_result,
            rule_report=rule_report,
            embedding_model=self.prototype_index.model_name,
            embedding_model_revision=self.prototype_index.model_revision,
            config_hash=self.config_hash,
            query_profile=profile_label,
            event_id=event_id,
            boundary_rerank_events=boundary_events,
        )

    def classify_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Classify a single event end-to-end without touching Sample branch or DB category."""
        # Strip any untrusted category/label field defensively before building query text
        ok, skip_reason = check_event_classifiable(event)
        event_id = event.get("event_id", event.get("record_id", event.get("post_id")))
        if not ok:
            dec = self.decision_handler.build_skipped(skip_reason or "skipped_not_event")
            return serialize_only_rubric_result(
                decision=dec,
                rubric=self.rubric,
                group_result=None,
                criterion_result=None,
                rule_report=None,
                embedding_model=self.prototype_index.model_name,
                embedding_model_revision=self.prototype_index.model_revision,
                config_hash=self.config_hash,
                query_profile=self.config.query_profile,
                event_id=event_id,
            )

        q_body = self.build_query_body(event, self.config.query_profile)
        q_vec = self.cache.encode_queries_cached([q_body])[0]
        return self.classify_with_vector(event, q_vec)

    def classify_batch(
        self,
        events: Sequence[Dict[str, Any]],
        *,
        precomputed_vectors: Optional[np.ndarray] = None,
    ) -> List[Dict[str, Any]]:
        """Classify a batch of events deterministically, preserving original order."""
        results: List[Optional[Dict[str, Any]]] = [None] * len(events)
        valid_indices: List[int] = []
        valid_bodies: List[str] = []

        for idx, ev in enumerate(events):
            ok, skip_reason = check_event_classifiable(ev)
            event_id = ev.get("event_id", ev.get("record_id", ev.get("post_id")))
            if not ok:
                dec = self.decision_handler.build_skipped(skip_reason or "skipped_not_event")
                results[idx] = serialize_only_rubric_result(
                    decision=dec,
                    rubric=self.rubric,
                    group_result=None,
                    criterion_result=None,
                    rule_report=None,
                    embedding_model=self.prototype_index.model_name,
                    embedding_model_revision=self.prototype_index.model_revision,
                    config_hash=self.config_hash,
                    query_profile=self.config.query_profile,
                    event_id=event_id,
                )
            else:
                valid_indices.append(idx)
                if precomputed_vectors is None:
                    valid_bodies.append(self.build_query_body(ev, self.config.query_profile))

        if valid_indices:
            if precomputed_vectors is not None:
                vecs = np.asarray(precomputed_vectors, dtype=np.float32)
                for pos, idx in enumerate(valid_indices):
                    results[idx] = self.classify_with_vector(events[idx], vecs[idx])
            else:
                vecs = self.cache.encode_queries_cached(valid_bodies)
                for pos, idx in enumerate(valid_indices):
                    results[idx] = self.classify_with_vector(events[idx], vecs[pos])

        return [r for r in results if r is not None]

    def get_cache_stats(self) -> Dict[str, Any]:
        return self.cache.stats()


class OnlyRubricAlgorithmAdapter(BaseClassificationAlgorithm):
    """AlgorithmRegistry adapter exposing `OnlyRubricClassifier` as `only_rubric_v3_2`.

    Strictly ignores `sample_retriever` (never invokes any Sample retrieval method).
    """

    name: str = "only_rubric_v3_2"

    def __init__(
        self,
        *,
        sample_retriever: Any = None,
        rubric_retriever: Any = None,
        rubric_data: Dict[str, Any],
        params: Dict[str, Any],
    ) -> None:
        # Deliberately pass None for sample_retriever on base to guarantee zero Sample access
        super().__init__(
            sample_retriever=None,  # type: ignore[arg-type]
            rubric_retriever=rubric_retriever,
            rubric_data=rubric_data,
            params=params,
        )
        rubric_path = params.get("rubric_path")
        anchor_bank_path = params.get("anchor_bank_path")
        embedder = params.get("embedder")
        cache_dir = params.get("cache_dir")
        calibrator = params.get("calibrator")

        if isinstance(params.get("validated_rubric"), ValidatedRubric):
            validated = params["validated_rubric"]
        elif rubric_path:
            validated = RubricV32Loader.load(
                rubric_path,
                anchor_bank_path=anchor_bank_path,
                expected_version_substring=params.get("expected_version_substring"),
                strict=True,
            )
        else:
            validated = RubricV32Loader.load_from_dict(
                rubric_data,
                anchor_bank_path=anchor_bank_path,
                strict=True,
            )

        cfg = params.get("only_rubric_config")
        if not isinstance(cfg, OnlyRubricConfig):
            cfg = OnlyRubricConfig(
                query_profile=str(params.get("query_profile", "Q2_TITLE_DESC")),
                prototype_composition=str(params.get("prototype_composition", "multi_prototype_contrastive")),
                aggregation=str(params.get("aggregation", "family_weighted")),
                group_scoring_mode=str(params.get("group_scoring_mode", "HYBRID_GROUP")),
                candidate_strategy=str(params.get("candidate_strategy", "SOFT_HIERARCHICAL")),
                top_k_groups=int(params.get("top_k_groups", 2)),
            )

        self.classifier = OnlyRubricClassifier(
            rubric=validated,
            config=cfg,
            embedder=embedder,
            cache_dir=cache_dir,
            calibrator=calibrator,
        )

    def classify(
        self,
        query_vector: np.ndarray,
        event_context: Optional[Dict[str, Any]] = None,
        query_vectors_by_profile: Optional[Dict[str, np.ndarray]] = None,
    ) -> AlgorithmPrediction:
        """Run Only-Rubric v3.2 classification and return standardized `AlgorithmPrediction`."""
        event = dict(event_context or {})
        prof = self.classifier.config.canonical_query_profile()
        q_vec = (
            query_vectors_by_profile[prof]
            if query_vectors_by_profile and prof in query_vectors_by_profile
            else query_vector
        )
        res = self.classifier.classify_with_vector(event, q_vec)

        s1_rubric = [
            {
                "group_id": g["group_ref"],
                "fused_score": g["score"],
                "rubric_raw_score": g["score"],
                "rank": g["rank"],
                "selected_for_stage2": g["group_ref"] in res["metadata"]["selected_groups"],
            }
            for g in res["top_k_groups"]
        ]
        s2_rubric = [
            {
                "rank": c["rank"],
                "group_id": c["group_ref"],
                "criterion_ref": c["criterion_ref"],
                "criterion_key": f"{c['group_ref']}.item_{c['criterion_ref'].replace('.', '_')}",
                "criterion_name": c["official_name"],
                "fused_score": c["final_score"],
                "sample_raw_score": None,
                "sample_evidence_status": "not_used_only_rubric",
                "rubric_raw_score": c["final_score"],
                "rubric_evidence_status": "retrieved",
                "evidence_verification_status": "only_rubric_v3_2",
                "criterion_anchors_status": "only_rubric_v3_2",
                "missing_branches": ["sample"],
            }
            for c in res["top_k_criteria"]
        ]
        top_cand = s2_rubric[0] if s2_rubric else None

        return AlgorithmPrediction(
            algorithm_name=self.name,
            selected_groups=list(res["metadata"]["selected_groups"]),
            stage1_sample_scores=[],
            stage1_rubric_scores=s1_rubric,
            stage1_fused_scores=s1_rubric,
            stage2_sample_scores=[],
            stage2_rubric_scores=s2_rubric,
            stage2_fused_scores=s2_rubric,
            sample_neighbors=[],
            rubric_prototypes=list(res["evidence"]["supporting_rubric_prototypes"]),
            group_margin=float(res["scores"]["group_margin"]),
            criterion_margin=float(res["scores"]["criterion_margin"]),
            top_raw_sample_similarity=None,
            top_raw_rubric_similarity=res["scores"]["top1_raw_similarity"],
            branch_top1_sample_criterion=None,
            branch_top1_rubric_criterion=res["top1_candidate_criterion"],
            branch_agreement=None,
            top_candidate=top_cand,
            algorithm_metadata={
                "only_rubric_result": res,
                "sample_branch_used": False,
                "rubric_version": res["metadata"]["rubric_version"],
                "rubric_sha256": res["metadata"]["rubric_sha256"],
            },
        )
