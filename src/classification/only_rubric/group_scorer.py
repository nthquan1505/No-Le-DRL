"""Group-level scoring for Only-Rubric v3.2.

Supports three benchmarkable group-scoring methods:
  1. `DIRECT_GROUP`      : cosine similarity against Rubric group semantic summaries.
  2. `CHILD_AGGREGATION` : aggregates eligible child criterion scores within each group.
  3. `HYBRID_GROUP`      : weighted combination of direct group score and child aggregation
                           (`w_direct * direct + (1 - w_direct) * child`), with weight
                           selected on validation (never arbitrary hard-coded intuition).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from src.classification.only_rubric.embedding_cache import EmbeddedPrototypeIndex
from src.classification.only_rubric.rubric_loader import ValidatedRubric

GROUP_SCORING_MODES: Tuple[str, ...] = (
    "DIRECT_GROUP",
    "CHILD_AGGREGATION",
    "HYBRID_GROUP",
)

CHILD_POOLING_MODES: Tuple[str, ...] = (
    "max",
    "top2_mean",
    "mean",
)


@dataclass(frozen=True)
class GroupScoreEntry:
    """Scored group candidate with full breakdown."""

    rank: int
    group_ref: str
    group_name: str
    score: float
    direct_score: Optional[float]
    child_agg_score: Optional[float]
    best_child_criterion: Optional[str]
    eligible_criteria_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rank": self.rank,
            "group_ref": self.group_ref,
            "group_name": self.group_name,
            "score": round(float(self.score), 6),
            "direct_score": round(float(self.direct_score), 6) if self.direct_score is not None else None,
            "child_agg_score": round(float(self.child_agg_score), 6) if self.child_agg_score is not None else None,
            "best_child_criterion": self.best_child_criterion,
            "eligible_criteria_count": self.eligible_criteria_count,
        }


@dataclass(frozen=True)
class GroupScoringResult:
    """Complete Stage-1 group ranking output."""

    mode: str
    ranked_groups: Tuple[GroupScoreEntry, ...]
    top_group: Optional[str]
    group_margin: float
    selected_groups: Tuple[str, ...]
    expanded_for_narrow_margin: bool


class GroupScorer:
    """Computes Rubric group scores strictly over dynamically eligible groups."""

    def __init__(
        self,
        *,
        mode: str = "HYBRID_GROUP",
        hybrid_direct_weight: float = 0.35,
        child_pooling: str = "max",
    ) -> None:
        if mode not in GROUP_SCORING_MODES:
            raise ValueError(f"Unsupported group scoring mode {mode!r}. Expected one of {GROUP_SCORING_MODES}.")
        if child_pooling not in CHILD_POOLING_MODES:
            raise ValueError(f"Unsupported child pooling {child_pooling!r}. Expected one of {CHILD_POOLING_MODES}.")
        if not (0.0 <= float(hybrid_direct_weight) <= 1.0):
            raise ValueError(f"hybrid_direct_weight must be in [0, 1], got {hybrid_direct_weight}")
        self.mode = mode
        self.hybrid_direct_weight = float(hybrid_direct_weight)
        self.child_pooling = child_pooling

    def score_groups(
        self,
        *,
        query_vector: np.ndarray,
        rubric: ValidatedRubric,
        index: EmbeddedPrototypeIndex,
        criterion_scores_by_ref: Dict[str, float],
        top_k_groups: Optional[int] = None,
        group_expand_margin: float = 0.03,
    ) -> GroupScoringResult:
        """Rank all dynamically eligible groups and optionally pick Top-K with narrow-margin expansion."""
        q = np.asarray(query_vector, dtype=np.float32).reshape(-1)

        # 1. Direct group similarity from `stage="group"` prototypes
        direct_scores: Dict[str, float] = {}
        group_proto_positions = [
            i for i, p in enumerate(index.bank.prototypes) if p.stage == "group" and p.polarity == "positive"
        ]
        if group_proto_positions and index.embeddings.shape[0] > 0:
            mat = index.embeddings[group_proto_positions]
            sims = (mat @ q).tolist()
            for pos, sim in zip(group_proto_positions, sims):
                gref = index.bank.prototypes[pos].group_ref
                if gref in rubric.eligible_groups:
                    prev = direct_scores.get(gref)
                    if prev is None or float(sim) > prev:
                        direct_scores[gref] = float(sim)

        # 2. Child aggregation over eligible criteria inside each eligible group
        child_agg_scores: Dict[str, float] = {}
        best_child_by_group: Dict[str, Optional[str]] = {}
        for gref in rubric.eligible_groups:
            child_refs = rubric.group_to_eligible_criteria.get(gref, ())
            scored_children = [
                (ref, float(criterion_scores_by_ref[ref]))
                for ref in child_refs
                if ref in criterion_scores_by_ref
            ]
            scored_children.sort(key=lambda pair: (-pair[1], pair[0]))
            if not scored_children:
                best_child_by_group[gref] = None
                continue
            best_child_by_group[gref] = scored_children[0][0]
            vals = [v for _, v in scored_children]
            if self.child_pooling == "max":
                child_agg_scores[gref] = vals[0]
            elif self.child_pooling == "top2_mean":
                k_eff = min(2, len(vals))
                child_agg_scores[gref] = float(sum(vals[:k_eff]) / k_eff)
            else:
                child_agg_scores[gref] = float(sum(vals) / len(vals))

        # 3. Combine according to mode
        entries_raw: List[Tuple[str, float, Optional[float], Optional[float], Optional[str], int]] = []
        for gref in rubric.eligible_groups:
            d_val = direct_scores.get(gref)
            c_val = child_agg_scores.get(gref)
            if self.mode == "DIRECT_GROUP":
                final = d_val if d_val is not None else (c_val if c_val is not None else -1.0)
            elif self.mode == "CHILD_AGGREGATION":
                final = c_val if c_val is not None else (d_val if d_val is not None else -1.0)
            else:  # HYBRID_GROUP
                if d_val is not None and c_val is not None:
                    final = self.hybrid_direct_weight * d_val + (1.0 - self.hybrid_direct_weight) * c_val
                elif c_val is not None:
                    final = c_val
                elif d_val is not None:
                    final = d_val
                else:
                    final = -1.0
            entries_raw.append(
                (
                    gref,
                    float(final),
                    d_val,
                    c_val,
                    best_child_by_group.get(gref),
                    len(rubric.group_to_eligible_criteria.get(gref, ())),
                )
            )

        # Deterministic tie-breaking: highest score, then group_ref ascending
        entries_raw.sort(key=lambda x: (-x[1], x[0]))
        ranked: List[GroupScoreEntry] = []
        for rank_idx, (gref, score, d_val, c_val, best_child, n_elig) in enumerate(entries_raw, start=1):
            g_spec = rubric.groups.get(gref)
            ranked.append(
                GroupScoreEntry(
                    rank=rank_idx,
                    group_ref=gref,
                    group_name=g_spec.official_name if g_spec else gref,
                    score=score,
                    direct_score=d_val,
                    child_agg_score=c_val,
                    best_child_criterion=best_child,
                    eligible_criteria_count=n_elig,
                )
            )

        if not ranked:
            return GroupScoringResult(
                mode=self.mode,
                ranked_groups=(),
                top_group=None,
                group_margin=0.0,
                selected_groups=(),
                expanded_for_narrow_margin=False,
            )

        top_group = ranked[0].group_ref
        group_margin = float(ranked[0].score - ranked[1].score) if len(ranked) >= 2 else float(ranked[0].score)

        # Soft hierarchical group selection: never hard-prune competing groups within `group_expand_margin`
        if top_k_groups is None or top_k_groups >= len(ranked):
            selected = [e.group_ref for e in ranked]
            expanded = False
        else:
            k_base = max(1, int(top_k_groups))
            selected = [e.group_ref for e in ranked[:k_base]]
            expanded = False
            top1_score = ranked[0].score
            for e in ranked[k_base:]:
                if (top1_score - e.score) <= float(group_expand_margin):
                    selected.append(e.group_ref)
                    expanded = True

        return GroupScoringResult(
            mode=self.mode,
            ranked_groups=tuple(ranked),
            top_group=top_group,
            group_margin=group_margin,
            selected_groups=tuple(selected),
            expanded_for_narrow_margin=expanded,
        )
