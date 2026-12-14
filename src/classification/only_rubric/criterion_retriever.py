"""Criterion-level retrieval, bias-controlled family aggregation, and contrastive reranking.

Prevents prototype-count bias by aggregating similarities WITHIN each prototype family first
(`official_definition`, `semantic_profile`, `archetype`, `verified_anchor`, `partial_anchor`,
`draft_anchor`), then combining across families with one of:
  - `max`             : maximum family score.
  - `top_k_mean`      : mean of top-k family scores per criterion.
  - `family_weighted` : weighted average over available families (quality-tier weighted so
                        partial/draft anchors never equal verified anchors, and criteria
                        without anchors/archetypes are not artificially zero-penalized).

Supports both candidate strategies:
  - `GLOBAL_CRITERION`  : rank all eligible (`event_matchable: true`) criteria across the Rubric.
  - `SOFT_HIERARCHICAL` : restrict ranking to criteria in soft-selected Top-K groups (which
                          never hard-prune close competing groups).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from src.classification.only_rubric.embedding_cache import EmbeddedPrototypeIndex
from src.classification.only_rubric.prototype_builder import RubricPrototype
from src.classification.only_rubric.rubric_loader import ValidatedRubric

AGGREGATION_MODES: Tuple[str, ...] = (
    "max",
    "top_k_mean",
    "family_weighted",
)

CANDIDATE_STRATEGIES: Tuple[str, ...] = (
    "GLOBAL_CRITERION",
    "SOFT_HIERARCHICAL",
)

DEFAULT_FAMILY_WEIGHTS: Dict[str, float] = {
    "official_definition": 1.00,
    "semantic_profile": 0.95,
    "archetype": 0.90,
    "verified_anchor": 1.00,
    "partial_anchor": 0.80,
    "draft_anchor": 0.65,
}


@dataclass(frozen=True)
class PrototypeHit:
    """One matched Rubric prototype with similarity and provenance."""

    prototype_id: str
    criterion_ref: str
    group_ref: str
    polarity: str
    family: str
    similarity: float
    text: str
    provenance_source: str
    verification_status: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "prototype_id": self.prototype_id,
            "criterion_ref": self.criterion_ref,
            "group_ref": self.group_ref,
            "polarity": self.polarity,
            "family": self.family,
            "similarity": round(float(self.similarity), 6),
            "text": self.text,
            "provenance_source": self.provenance_source,
            "verification_status": self.verification_status,
        }


@dataclass(frozen=True)
class CriterionScoreEntry:
    """Scored eligible criterion candidate with full family & contrastive transparency."""

    rank: int
    criterion_ref: str
    group_ref: str
    official_name: str
    final_score: float
    positive_score: float
    max_raw_positive_similarity: float
    max_negative_similarity: Optional[float]
    contrastive_penalty: float
    family_scores: Dict[str, float]
    family_contributions: Dict[str, float]
    supporting_families_count: int
    positive_prototype_count: int
    top_positive_hits: Tuple[PrototypeHit, ...]
    top_negative_hits: Tuple[PrototypeHit, ...]
    is_edge_case: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rank": self.rank,
            "criterion_ref": self.criterion_ref,
            "group_ref": self.group_ref,
            "official_name": self.official_name,
            "final_score": round(float(self.final_score), 6),
            "positive_score": round(float(self.positive_score), 6),
            "max_raw_positive_similarity": round(float(self.max_raw_positive_similarity), 6),
            "max_negative_similarity": (
                round(float(self.max_negative_similarity), 6)
                if self.max_negative_similarity is not None
                else None
            ),
            "contrastive_penalty": round(float(self.contrastive_penalty), 6),
            "family_scores": {k: round(float(v), 6) for k, v in sorted(self.family_scores.items())},
            "family_contributions": {k: round(float(v), 6) for k, v in sorted(self.family_contributions.items())},
            "supporting_families_count": self.supporting_families_count,
            "positive_prototype_count": self.positive_prototype_count,
            "is_edge_case": self.is_edge_case,
        }


@dataclass(frozen=True)
class CriterionRetrievalResult:
    """Complete Stage-2 criterion retrieval output (both candidate-scoped and full global scores)."""

    strategy: str
    aggregation: str
    ranked_criteria: Tuple[CriterionScoreEntry, ...]
    global_ranked_criteria: Tuple[CriterionScoreEntry, ...]
    criterion_scores_by_ref: Dict[str, float]
    top_criterion: Optional[CriterionScoreEntry]
    second_criterion: Optional[CriterionScoreEntry]
    criterion_margin: float
    pruned_global_top1: bool


class CriterionRetriever:
    """Retrieves and aggregates eligible Rubric v3.2 criterion prototypes without count bias."""

    def __init__(
        self,
        *,
        aggregation: str = "family_weighted",
        within_family_pooling: str = "top2_mean",
        top_k_families: int = 2,
        family_weights: Optional[Dict[str, float]] = None,
        use_contrastive_reranking: bool = True,
        contrastive_penalty_weight: float = 0.25,
        contrastive_margin_offset: float = 0.02,
        family_support_floor: float = 0.72,
        top_hits_per_criterion: int = 3,
    ) -> None:
        if aggregation not in AGGREGATION_MODES:
            raise ValueError(f"Unsupported aggregation {aggregation!r}. Expected one of {AGGREGATION_MODES}.")
        if within_family_pooling not in ("max", "top2_mean", "mean"):
            raise ValueError(f"Unsupported within_family_pooling {within_family_pooling!r}.")
        self.aggregation = aggregation
        self.within_family_pooling = within_family_pooling
        self.top_k_families = max(1, int(top_k_families))
        self.family_weights = dict(DEFAULT_FAMILY_WEIGHTS)
        if family_weights:
            self.family_weights.update({str(k): float(v) for k, v in family_weights.items()})
        self.use_contrastive_reranking = bool(use_contrastive_reranking)
        self.contrastive_penalty_weight = float(contrastive_penalty_weight)
        self.contrastive_margin_offset = float(contrastive_margin_offset)
        self.family_support_floor = float(family_support_floor)
        self.top_hits_per_criterion = max(1, int(top_hits_per_criterion))

    def _pool_within_family(self, sims: Sequence[float]) -> float:
        if not sims:
            return 0.0
        ordered = sorted(sims, reverse=True)
        if self.within_family_pooling == "max":
            return float(ordered[0])
        if self.within_family_pooling == "top2_mean":
            k = min(2, len(ordered))
            return float(sum(ordered[:k]) / k)
        return float(sum(ordered) / len(ordered))

    def _aggregate_families(
        self,
        family_scores: Dict[str, float],
    ) -> Tuple[float, Dict[str, float]]:
        if not family_scores:
            return 0.0, {}

        if self.aggregation == "max":
            best_fam, best_val = max(family_scores.items(), key=lambda kv: (kv[1], kv[0]))
            return float(best_val), {best_fam: float(best_val)}

        if self.aggregation == "top_k_mean":
            # Weight partial/draft gently before selecting top-k so weak anchors don't dominate
            weighted_items = sorted(
                (
                    (fam, val, self.family_weights.get(fam, 0.80))
                    for fam, val in family_scores.items()
                ),
                key=lambda x: (-x[1], x[0]),
            )
            chosen = weighted_items[: min(self.top_k_families, len(weighted_items))]
            denom = sum(w for _, _, w in chosen) or 1.0
            score = sum(v * w for _, v, w in chosen) / denom
            contribs = {fam: (v * w) / denom for fam, v, w in chosen}
            return float(score), contribs

        # family_weighted: normalized weighted average across active families present for this criterion
        w_sum = 0.0
        weighted_sum = 0.0
        raw_terms: Dict[str, float] = {}
        for fam, val in family_scores.items():
            w = float(self.family_weights.get(fam, 0.80))
            if w <= 0.0:
                continue
            w_sum += w
            term = val * w
            weighted_sum += term
            raw_terms[fam] = term
        if w_sum <= 0.0:
            return 0.0, {}
        score = weighted_sum / w_sum
        contribs = {fam: term / w_sum for fam, term in raw_terms.items()}
        return float(score), contribs

    def score_all_eligible_criteria(
        self,
        *,
        query_vector: np.ndarray,
        rubric: ValidatedRubric,
        index: EmbeddedPrototypeIndex,
    ) -> List[CriterionScoreEntry]:
        """Compute bias-controlled scores for all `event_matchable=true` criteria."""
        q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        all_protos = index.bank.prototypes
        if len(all_protos) == 0 or index.embeddings.shape[0] == 0:
            return []

        sims = (index.embeddings @ q).tolist()

        pos_hits_by_crit: Dict[str, List[PrototypeHit]] = {ref: [] for ref in rubric.eligible_criteria}
        neg_hits_by_crit: Dict[str, List[PrototypeHit]] = {ref: [] for ref in rubric.eligible_criteria}

        for proto, sim in zip(all_protos, sims):
            if proto.stage != "criterion" or proto.criterion_ref is None:
                continue
            ref = str(proto.criterion_ref)
            # Hard safety: NEVER score non-matchable or null criteria
            if ref not in rubric.eligible_criteria:
                continue
            hit = PrototypeHit(
                prototype_id=proto.prototype_id,
                criterion_ref=ref,
                group_ref=proto.group_ref,
                polarity=proto.polarity,
                family=proto.family,
                similarity=float(sim),
                text=proto.text,
                provenance_source=proto.provenance_source,
                verification_status=proto.verification_status,
            )
            if proto.polarity == "positive":
                pos_hits_by_crit[ref].append(hit)
            elif proto.polarity == "negative":
                neg_hits_by_crit[ref].append(hit)

        entries: List[CriterionScoreEntry] = []
        for ref in sorted(rubric.eligible_criteria.keys()):
            spec = rubric.eligible_criteria[ref]
            p_hits = sorted(pos_hits_by_crit.get(ref, []), key=lambda h: (-h.similarity, h.prototype_id))
            n_hits = sorted(neg_hits_by_crit.get(ref, []), key=lambda h: (-h.similarity, h.prototype_id))
            if not p_hits:
                continue

            # Group similarities by prototype family BEFORE criterion aggregation
            by_fam: Dict[str, List[float]] = {}
            for h in p_hits:
                by_fam.setdefault(h.family, []).append(h.similarity)

            family_scores = {fam: self._pool_within_family(vals) for fam, vals in by_fam.items()}
            pos_score, family_contribs = self._aggregate_families(family_scores)
            max_pos_sim = float(p_hits[0].similarity)
            supporting_fams = sum(1 for v in family_scores.values() if v >= self.family_support_floor)

            max_neg_sim = float(n_hits[0].similarity) if n_hits else None
            contrastive_penalty = 0.0
            if self.use_contrastive_reranking and max_neg_sim is not None:
                # Apply bounded, explainable penalty only when negative/exclusion similarity rivals positive score
                excess = max(0.0, (max_neg_sim - pos_score) + self.contrastive_margin_offset)
                contrastive_penalty = float(min(0.25, self.contrastive_penalty_weight * excess))

            final_score = float(pos_score - contrastive_penalty)
            entries.append(
                CriterionScoreEntry(
                    rank=0,
                    criterion_ref=ref,
                    group_ref=spec.group_ref,
                    official_name=spec.official_name,
                    final_score=final_score,
                    positive_score=float(pos_score),
                    max_raw_positive_similarity=max_pos_sim,
                    max_negative_similarity=max_neg_sim,
                    contrastive_penalty=contrastive_penalty,
                    family_scores=family_scores,
                    family_contributions=family_contribs,
                    supporting_families_count=supporting_fams,
                    positive_prototype_count=len(p_hits),
                    top_positive_hits=tuple(p_hits[: self.top_hits_per_criterion]),
                    top_negative_hits=tuple(n_hits[: self.top_hits_per_criterion]),
                    is_edge_case=spec.edge_case,
                )
            )

        # Deterministic ranking
        entries.sort(key=lambda e: (-e.final_score, -e.max_raw_positive_similarity, e.criterion_ref))
        ranked = [
            CriterionScoreEntry(
                rank=idx,
                criterion_ref=e.criterion_ref,
                group_ref=e.group_ref,
                official_name=e.official_name,
                final_score=e.final_score,
                positive_score=e.positive_score,
                max_raw_positive_similarity=e.max_raw_positive_similarity,
                max_negative_similarity=e.max_negative_similarity,
                contrastive_penalty=e.contrastive_penalty,
                family_scores=e.family_scores,
                family_contributions=e.family_contributions,
                supporting_families_count=e.supporting_families_count,
                positive_prototype_count=e.positive_prototype_count,
                top_positive_hits=e.top_positive_hits,
                top_negative_hits=e.top_negative_hits,
                is_edge_case=e.is_edge_case,
            )
            for idx, e in enumerate(entries, start=1)
        ]
        return ranked

    def retrieve(
        self,
        *,
        global_entries: Sequence[CriterionScoreEntry],
        strategy: str = "GLOBAL_CRITERION",
        selected_groups: Optional[Sequence[str]] = None,
    ) -> CriterionRetrievalResult:
        """Apply either GLOBAL_CRITERION or SOFT_HIERARCHICAL candidate scoping."""
        if strategy not in CANDIDATE_STRATEGIES:
            raise ValueError(f"Unsupported candidate strategy {strategy!r}. Expected one of {CANDIDATE_STRATEGIES}.")

        global_list = list(global_entries)
        scores_map = {e.criterion_ref: e.final_score for e in global_list}

        if strategy == "GLOBAL_CRITERION" or not selected_groups:
            scoped = global_list
        else:
            allowed_groups: Set[str] = {str(g) for g in selected_groups}
            filtered = [e for e in global_list if e.group_ref in allowed_groups]
            # Re-rank deterministically within allowed groups
            scoped = [
                CriterionScoreEntry(
                    rank=idx,
                    criterion_ref=e.criterion_ref,
                    group_ref=e.group_ref,
                    official_name=e.official_name,
                    final_score=e.final_score,
                    positive_score=e.positive_score,
                    max_raw_positive_similarity=e.max_raw_positive_similarity,
                    max_negative_similarity=e.max_negative_similarity,
                    contrastive_penalty=e.contrastive_penalty,
                    family_scores=e.family_scores,
                    family_contributions=e.family_contributions,
                    supporting_families_count=e.supporting_families_count,
                    positive_prototype_count=e.positive_prototype_count,
                    top_positive_hits=e.top_positive_hits,
                    top_negative_hits=e.top_negative_hits,
                    is_edge_case=e.is_edge_case,
                )
                for idx, e in enumerate(filtered, start=1)
            ]

        top1 = scoped[0] if scoped else None
        top2 = scoped[1] if len(scoped) >= 2 else None
        margin = float(top1.final_score - top2.final_score) if (top1 and top2) else (float(top1.final_score) if top1 else 0.0)
        global_top1_ref = global_list[0].criterion_ref if global_list else None
        pruned_top1 = bool(global_top1_ref is not None and (top1 is None or top1.criterion_ref != global_top1_ref))

        return CriterionRetrievalResult(
            strategy=strategy,
            aggregation=self.aggregation,
            ranked_criteria=tuple(scoped),
            global_ranked_criteria=tuple(global_list),
            criterion_scores_by_ref=scores_map,
            top_criterion=top1,
            second_criterion=top2,
            criterion_margin=margin,
            pruned_global_top1=pruned_top1,
        )
