"""Controlled evaluation engine preserving flat-kNN and 2-branch-kNN (hierarchical & flat late fusion).

Reuses production components from `src/classification/` strictly without modification:
  - SampleRetriever, RubricRetriever
  - HierarchicalTwoStageKNN (E0)
  - score_fusion helpers (positive_clip, aggregate_sample_stage1/2, aggregate_rubric_stage2, fuse_stage1_scores)
  - ConfidenceAndDecisionHandler
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, f1_score, log_loss, precision_recall_fscore_support

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.classification.algorithms.hierarchical_two_stage_knn import HierarchicalTwoStageKNN
from src.classification.data.loaders import ReferenceBranchDataset
from src.classification.decision.confidence_handler import ConfidenceAndDecisionHandler
from src.classification.fusion.score_fusion import (
    fuse_stage1_groups,
    normalize_score_map,
    similarity_to_weight,
)
from src.classification.retrieval.rubric_retriever import RubricRetriever
from src.classification.retrieval.sample_retriever import SampleNeighbor, SampleRetriever


class FastSampleRetriever(SampleRetriever):
    """Exact bit-for-bit equivalent of SampleRetriever without per-query pandas .iloc overhead."""

    def __init__(self, dataset: ReferenceBranchDataset) -> None:
        super().__init__(dataset)
        # Pre-cache immutable row tuples for O(1) neighbor construction
        self._row_tuples = [
            (
                int(row["embedding_row"]),
                str(row["sample_id"]),
                str(row["event_title"]),
                str(row["criterion_ref"]),
                str(row["criterion_key"]),
                str(row["group_id"]),
                str(row["label_status"]),
            )
            for _, row in self._eligible_df.iterrows()
        ]
        # Note: retrieve_stage2 uses self._embeddings[emb_rows]; pre-cache _eligible_rows!
        self._elig_emb_rows = self._eligible_df["embedding_row"].to_numpy(dtype=np.int64)

    def _build_neighbors(
        self,
        positions: np.ndarray,
        sims: np.ndarray,
        top_k: int,
    ) -> List[SampleNeighbor]:
        n = len(positions)
        if n == 0 or top_k <= 0:
            return []
        k = min(top_k, n)
        if n > k * 4:
            top_local = np.argpartition(-sims, k * 2)[: k * 2]
        else:
            top_local = np.arange(n, dtype=np.int64)
        tuples = self._row_tuples
        cand = []
        for lidx in top_local.tolist():
            pos = int(positions[lidx])
            t = tuples[pos]
            cand.append((float(sims[lidx]), t))
        cand.sort(key=lambda item: (-item[0], item[1][1]))
        return [
            SampleNeighbor(
                embedding_row=t[0],
                sample_id=t[1],
                event_title=t[2],
                criterion_ref=t[3],
                criterion_key=t[4],
                group_id=t[5],
                label_status=t[6],
                similarity=sim,
            )
            for sim, t in cand[:k]
        ]

    def retrieve_stage2(
        self,
        query_vector: np.ndarray,
        candidate_groups: Sequence[str],
        top_k: int,
    ) -> List[SampleNeighbor]:
        self.stage2_query_calls += 1
        unique_groups = list(dict.fromkeys(str(g) for g in candidate_groups))
        pos_chunks = [
            self._group_to_positions[g]
            for g in unique_groups
            if g in self._group_to_positions and len(self._group_to_positions[g]) > 0
        ]
        if not pos_chunks:
            return []
        subset_positions = np.concatenate(pos_chunks)
        emb_rows = self._elig_emb_rows[subset_positions]
        q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        sims = self._embeddings[emb_rows] @ q
        return self._build_neighbors(subset_positions, sims, top_k=top_k)

DEFAULT_PROTOTYPE_WEIGHTS: Dict[str, float] = {
    "official_definition": 1.00,
    "criterion_definition": 1.00,
    "verified_anchor": 1.00,
    "partial_anchor": 0.85,
    "keyword_context": 0.75,
    "draft_anchor": 0.70,
}

ALL_18_EVENT_REFS: Tuple[str, ...] = (
    "1.5", "1.6", "1.9",
    "2.2", "2.3",
    "3.1", "3.2", "3.3", "3.5", "3.8", "3.9", "3.10", "3.12", "3.13",
    "4.2", "4.3", "4.5", "4.6",
)
CRIT_TO_GROUP = {r: f"C{r.split('.')[0]}" for r in ALL_18_EVENT_REFS}


def slice_official_sample_index(
    *,
    prod_sample_embeddings: np.ndarray,
    prod_sample_meta: pd.DataFrame,
    stt_to_ufam: Dict[str, str],
    stt_to_norm: Dict[str, str],
    stt_to_stem: Dict[str, str],
    forbidden_families: Set[str],
    forbidden_stts: Set[str],
    forbidden_norms: Set[str],
    forbidden_stems: Set[str],
) -> ReferenceBranchDataset:
    """Slice production 908-row Sample embeddings excluding 3.6 and all forbidden families/titles."""
    kept_rows: List[int] = []
    meta_records: List[Dict[str, Any]] = []

    for _, prow in prod_sample_meta.iterrows():
        cref = str(prow["criterion_ref"]).strip()
        if cref not in CRIT_TO_GROUP:
            continue
        if str(prow["label_status"]).strip() != "valid_event_matchable":
            continue
        stt = str(prow["source_stt"]).strip()
        ufam = stt_to_ufam.get(stt, "")
        nt = stt_to_norm.get(stt, "")
        cs = stt_to_stem.get(stt, "")
        if (
            (stt in forbidden_stts)
            or (ufam and ufam in forbidden_families)
            or (nt and nt in forbidden_norms)
            or (cs and cs in forbidden_stems)
        ):
            continue
        orig_row = int(prow["embedding_row"])
        kept_rows.append(orig_row)
        rec = prow.to_dict()
        rec["embedding_row"] = len(meta_records)
        rec["original_embedding_row"] = orig_row
        rec["unified_event_family_id"] = ufam
        meta_records.append(rec)

    emb = np.array(prod_sample_embeddings[kept_rows], dtype=np.float32, copy=True) if kept_rows else np.zeros((0, 384), dtype=np.float32)
    meta_df = pd.DataFrame(meta_records)
    # Assert zero leakage
    if len(meta_df) > 0:
        idx_stts = set(meta_df["source_stt"].astype(str))
        idx_fams = set(meta_df["unified_event_family_id"].astype(str)) - {""}
        assert idx_stts.isdisjoint(forbidden_stts), "LEAKAGE in sliced Sample STTs!"
        assert idx_fams.isdisjoint(forbidden_families), "LEAKAGE in sliced Sample families!"

    return ReferenceBranchDataset(
        branch_name="sample_fold_safe",
        embeddings=emb,
        metadata=meta_df,
        embeddings_path=Path("in_memory_sample_fold.npy"),
        metadata_path=Path("in_memory_sample_fold.parquet"),
    )


def build_augmented_sample_index(
    base_sample: ReferenceBranchDataset,
    extra_embeddings: np.ndarray,
    extra_meta_df: pd.DataFrame,
    forbidden_families: Set[str],
) -> ReferenceBranchDataset:
    """Append fold-training crawled passage vectors strictly disjoint from forbidden_families."""
    if len(extra_meta_df) == 0:
        return base_sample
    assert set(extra_meta_df["event_family_id"].astype(str)).isdisjoint(forbidden_families), (
        "LEAKAGE in extra crawled Sample vectors!"
    )
    base_len = len(base_sample.metadata)
    extra_recs: List[Dict[str, Any]] = []
    for i, (_, r) in enumerate(extra_meta_df.iterrows()):
        cref = str(r["Ma_Muc"]).strip()
        extra_recs.append(
            {
                "embedding_row": base_len + i,
                "sample_id": str(r["record_id"]),
                "source_stt": str(r.get("matched_sample_stts") or ""),
                "event_title": str(r["title"]),
                "criterion_ref": cref,
                "criterion_key": f"C{cref.split('.')[0]}.item_{cref.replace('.', '_')}",
                "group_id": f"C{cref.split('.')[0]}",
                "label_status": "valid_event_matchable",
                "unified_event_family_id": str(r["event_family_id"]),
            }
        )
    comb_emb = np.vstack([np.asarray(base_sample.embeddings, dtype=np.float32), np.asarray(extra_embeddings, dtype=np.float32)])
    comb_meta = pd.concat([base_sample.metadata, pd.DataFrame(extra_recs)], ignore_index=True)
    return ReferenceBranchDataset(
        branch_name="sample_fold_augmented",
        embeddings=comb_emb,
        metadata=comb_meta,
        embeddings_path=Path("in_memory_sample_aug.npy"),
        metadata_path=Path("in_memory_sample_aug.parquet"),
    )


def _precompute_flat_sample_index(sample_dataset: ReferenceBranchDataset) -> Dict[str, Any]:
    """Extract eligible sample matrix and numpy arrays once per batch call for 1000x faster exact kNN."""
    meta = sample_dataset.metadata.reset_index(drop=True)
    emb = np.asarray(sample_dataset.embeddings, dtype=np.float32)
    mask = meta["label_status"].astype(str) == "valid_event_matchable"
    elig = meta.loc[mask].reset_index(drop=True)
    rows = elig["embedding_row"].to_numpy(dtype=np.int64)
    return {
        "matrix": emb[rows] if len(rows) else np.zeros((0, 384), dtype=np.float32),
        "criterion_ref": elig["criterion_ref"].astype(str).tolist(),
        "group_id": elig["group_id"].astype(str).tolist(),
        "sample_id": elig["sample_id"].astype(str).tolist(),
        "covered_refs": set(elig["criterion_ref"].astype(str).unique()),
    }


def _compute_flat_sample_scores_from_sims(
    idx_cache: Dict[str, Any],
    sims: np.ndarray,
    *,
    k: int = 10,
    weighting: str = "positive_clip",
) -> Tuple[Dict[str, float], Dict[str, float], float, Dict[str, float]]:
    """Exact bit-for-bit equivalent of SampleRetriever.retrieve_stage1(top_k=k) + voting, vectorized."""
    n_elig = len(sims)
    if n_elig == 0 or k <= 0:
        return {}, {}, 0.0, {}

    sids = idx_cache["sample_id"]
    crefs = idx_cache["criterion_ref"]
    gids = idx_cache["group_id"]

    # Exact deterministic tie-break: (-sim, sample_id)
    top_k = min(k, n_elig)
    if n_elig > top_k * 4:
        cand_pos = np.argpartition(-sims, top_k * 2)[: top_k * 2]
        cand_pos = sorted(cand_pos.tolist(), key=lambda i: (-float(sims[i]), sids[i]))[:top_k]
    else:
        cand_pos = sorted(range(n_elig), key=lambda i: (-float(sims[i]), sids[i]))[:top_k]

    max_raw = float(sims[cand_pos[0]]) if cand_pos else 0.0
    raw_sums: Dict[str, float] = defaultdict(float)
    grp_sums: Dict[str, float] = defaultdict(float)
    total_w = 0.0

    if weighting == "softmax":
        s_arr = np.array([max(float(sims[i]), 0.0) for i in cand_pos], dtype=np.float64)
        weights = np.exp((s_arr - (s_arr.max() if len(s_arr) else 0.0)) * 12.0).tolist()
    else:
        weights = []
        for i in cand_pos:
            s = max(float(sims[i]), 0.0)
            weights.append((s * s) if weighting == "power2" else s)

    for pos, w in zip(cand_pos, weights):
        if w > 0:
            raw_sums[crefs[pos]] += float(w)
            grp_sums[gids[pos]] += float(w)
            total_w += float(w)

    norm_scores = {c: v / total_w for c, v in raw_sums.items()} if total_w > 0 else {}
    grp_norm = {g: v / total_w for g, v in grp_sums.items()} if total_w > 0 else {}
    return dict(raw_sums), norm_scores, max_raw, grp_norm


def _precompute_flat_rubric_index(rubric_dataset: ReferenceBranchDataset) -> Dict[str, Any]:
    df = rubric_dataset.metadata.reset_index(drop=True)
    emb = np.asarray(rubric_dataset.embeddings, dtype=np.float32)

    s1_mask = (df["stage"].astype(str) == "group") & (df["event_matchable"].astype(bool)) & (df["group_id"].astype(str).isin({"C1", "C2", "C3", "C4"}))
    s1_df = df.loc[s1_mask].reset_index(drop=True)
    s1_rows = s1_df["embedding_row"].to_numpy(dtype=np.int64)

    s2_mask = (df["stage"].astype(str) == "criterion") & (df["event_matchable"].astype(bool)) & (df["group_id"].astype(str).isin({"C1", "C2", "C3", "C4"}))
    if "eligibility_class" in df.columns:
        s2_mask = s2_mask & df["eligibility_class"].astype(str).isin({"positive_candidate", "conditional_candidate", "negative_contrastive"})
    s2_df = df.loc[s2_mask].reset_index(drop=True)
    s2_rows = s2_df["embedding_row"].to_numpy(dtype=np.int64)

    is_pos_list = (
        s2_df["is_positive_target"].astype(bool).tolist()
        if "is_positive_target" in s2_df.columns
        else [True] * len(s2_df)
    )
    ptype_weights = [float(DEFAULT_PROTOTYPE_WEIGHTS.get(str(pt), 1.0)) for pt in s2_df["prototype_type"]]
    covered_pos = {str(r).strip() for r, ip in zip(s2_df["criterion_ref"], is_pos_list) if ip and pd.notna(r)}

    return {
        "s1_matrix": emb[s1_rows] if len(s1_rows) else np.zeros((0, 384), dtype=np.float32),
        "s1_group_id": s1_df["group_id"].astype(str).tolist(),
        "s2_matrix": emb[s2_rows] if len(s2_rows) else np.zeros((0, 384), dtype=np.float32),
        "s2_criterion_ref": [str(r).strip() for r in s2_df["criterion_ref"]],
        "s2_is_pos": is_pos_list,
        "s2_weight": ptype_weights,
        "covered_refs": covered_pos,
    }


def _compute_flat_rubric_scores_from_sims(
    r_cache: Dict[str, Any],
    sims: np.ndarray,
    *,
    pool_mode: str = "max",
    exclusion_penalty_gamma: float = 0.0,
) -> Tuple[Dict[str, float], Dict[str, float], float, Dict[str, float]]:
    if len(sims) == 0:
        return {}, {}, 0.0, {}

    pos_by_crit: Dict[str, List[float]] = defaultdict(list)
    neg_by_crit: Dict[str, List[float]] = defaultdict(list)
    crefs = r_cache["s2_criterion_ref"]
    is_pos = r_cache["s2_is_pos"]
    weights = r_cache["s2_weight"]

    for idx in range(len(sims)):
        cref = crefs[idx]
        sim = float(sims[idx])
        if is_pos[idx]:
            pos_by_crit[cref].append(weights[idx] * sim)
        else:
            neg_by_crit[cref].append(sim)

    raw_scores: Dict[str, float] = {}
    neg_scores: Dict[str, float] = {}
    for cref, vals in pos_by_crit.items():
        vals_sorted = sorted(vals, reverse=True)
        base = 0.5 * (vals_sorted[0] + vals_sorted[1]) if (pool_mode == "top2_mean" and len(vals_sorted) >= 2) else vals_sorted[0]
        neg_max = max(neg_by_crit.get(cref, [0.0]))
        neg_scores[cref] = neg_max
        raw_scores[cref] = base - exclusion_penalty_gamma * max(0.0, neg_max)

    max_raw = max(raw_scores.values(), default=0.0)
    norm_scores = normalize_score_map(raw_scores, method="min_max")
    return raw_scores, norm_scores, float(max_raw), neg_scores


def run_single_model_on_queries(
    *,
    model_id: str,
    queries_df: pd.DataFrame,
    sample_vectors: np.ndarray,
    rubric_vectors: np.ndarray,
    sample_dataset: ReferenceBranchDataset,
    rubric_dataset: ReferenceBranchDataset,
    rubric_data: Dict[str, Any],
    prod_config: Dict[str, Any],
    mode: str,
    params: Optional[Dict[str, Any]] = None,
    calibrator: Optional[LogisticRegression] = None,
    abstain_threshold_prob: Optional[float] = None,
) -> pd.DataFrame:
    """Evaluate one deterministic retrieval/fusion/decision model configuration on queries_df.

    Supported modes:
      - `flat_knn`: Pure global Sample kNN (A0 / A1 / B2-flat)
      - `flat_rubric`: Pure global Rubric retrieval (B3-V2 / B3-V3)
      - `hier_2branch`: Unchanged production HierarchicalTwoStageKNN (B0-Hier / B1-Hier)
      - `flat_late_fusion`: Global independent Sample + Rubric late fusion (B0-Flat / B1-Flat / B4)
        supports fusion_method in {'weighted', 'rrf'} and missing_policy in
        {'zero_fill', 'reweight_available_branch', 'explicit_abstention_on_missing_sample'}
    """
    p = dict(params or {})
    sample_ret = SampleRetriever(sample_dataset)
    rubric_ret = RubricRetriever(rubric_dataset, rubric_data)
    decision_cfg = dict(prod_config.get("decision") or {})
    alg_cfg = dict((prod_config.get("algorithm") or {}).get("params") or {})

    rows: List[Dict[str, Any]] = []
    n_q = len(queries_df)

    if mode == "hier_2branch":
        sample_ret = FastSampleRetriever(sample_dataset)
        rubric_ret = RubricRetriever(rubric_dataset, rubric_data)
        run_params = dict(alg_cfg)
        run_params.update(p)
        run_params["sample_branch_vector"] = "sample_vec"
        run_params["rubric_branch_vector"] = "rubric_vec"
        algo = HierarchicalTwoStageKNN(
            sample_retriever=sample_ret,
            rubric_retriever=rubric_ret,
            rubric_data=rubric_data,
            params=run_params,
        )
        handler = ConfidenceAndDecisionHandler(
            rubric_retriever=rubric_ret,
            decision_config=decision_cfg,
            max_suggested_candidates=5,
        )
    else:
        s_cache = _precompute_flat_sample_index(sample_dataset)
        r_cache = _precompute_flat_rubric_index(rubric_dataset)
        s_vecs = np.asarray(sample_vectors, dtype=np.float32)
        r_vecs = np.asarray(rubric_vectors, dtype=np.float32)
        all_s_sims = (s_vecs @ s_cache["matrix"].T) if len(s_cache["matrix"]) else np.zeros((n_q, 0), dtype=np.float32)
        all_r_s2_sims = (r_vecs @ r_cache["s2_matrix"].T) if len(r_cache["s2_matrix"]) else np.zeros((n_q, 0), dtype=np.float32)
        all_r_s1_sims = (r_vecs @ r_cache["s1_matrix"].T) if len(r_cache["s1_matrix"]) else np.zeros((n_q, 0), dtype=np.float32)

    for idx in range(n_q):
        qrow = queries_df.iloc[idx]
        rec_id = str(qrow["record_id"])
        fam_id = str(qrow.get("event_family_id") or qrow.get("unified_event_family_id") or "")
        sv = np.asarray(sample_vectors[idx], dtype=np.float32)
        rv = np.asarray(rubric_vectors[idx], dtype=np.float32)

        if mode == "hier_2branch":
            ev_ctx = {
                "event_id": rec_id,
                "title": str(qrow.get("title_sanitized") or qrow.get("title") or ""),
                "description": str(qrow.get("description_sanitized") or qrow.get("description") or ""),
                "format": str(qrow.get("format_semantic_tokens") or qrow.get("format") or ""),
            }
            pred = algo.classify(
                sv,
                event_context=ev_ctx,
                query_vectors_by_profile={"sample_vec": sv, "rubric_vec": rv},
            )
            payload = handler.decide(prediction=pred, event=ev_ctx)
            scores = payload.get("scores") or {}
            s1 = scores.get("stage1") or {}
            s2 = scores.get("stage2") or {}
            conf = payload.get("confidence") or {}
            s2_fused = [(it["criterion_ref"], float(it["fused_score"])) for it in (s2.get("fused") or [])]
            s2_s = [(it["criterion_ref"], float(it.get("score", it.get("norm_score", it.get("raw_score", 0.0))))) for it in (s2.get("sample") or [])]
            s2_r = [(it["criterion_ref"], float(it.get("score", it.get("norm_score", it.get("raw_score", 0.0))))) for it in (s2.get("rubric") or [])]
            rows.append(
                _make_row_from_dicts(
                    model_id=model_id,
                    record_id=rec_id,
                    family_id=fam_id,
                    fused_ranked=s2_fused,
                    sample_ranked=s2_s,
                    rubric_ranked=s2_r,
                    top_raw_sample=float(conf.get("top_raw_sample_similarity") or 0.0),
                    top_raw_rubric=float(conf.get("top_raw_rubric_similarity") or 0.0),
                    stage1_top2=[it["group_id"] for it in (s1.get("fused") or [])[:2]],
                    force_status=str(payload.get("status") or "NEEDS_REVIEW"),
                    sample_covered={x for x, _ in s2_s},
                    rubric_covered={x for x, _ in s2_r},
                    review_reasons=payload.get("review_reasons") or [],
                )
            )
            continue

        # Flat modes (flat_knn, flat_rubric, flat_late_fusion) — batch-vectorized
        if mode == "flat_knn":
            k = int(p.get("k", 10))
            w_mode = str(p.get("weighting", "positive_clip"))
            s_raw, s_norm, s_max_raw, _ = _compute_flat_sample_scores_from_sims(
                s_cache, all_s_sims[idx], k=k, weighting=w_mode
            )
            ranked_s = sorted(s_norm.items(), key=lambda kv: (-kv[1], -s_raw.get(kv[0], 0.0), kv[0]))
            fused_ranked = list(ranked_s)
            ranked_r: List[Tuple[str, float]] = []
            r_max_raw = 0.0
            s_cov = set(s_norm.keys())
            r_cov: Set[str] = set()
        elif mode == "flat_rubric":
            pool_mode = str(p.get("pool_mode", "max"))
            gamma = float(p.get("exclusion_penalty_gamma", 0.0))
            r_raw, r_norm, r_max_raw, _ = _compute_flat_rubric_scores_from_sims(
                r_cache, all_r_s2_sims[idx], pool_mode=pool_mode, exclusion_penalty_gamma=gamma
            )
            ranked_r = sorted(r_norm.items(), key=lambda kv: (-kv[1], -r_raw.get(kv[0], 0.0), kv[0]))
            fused_ranked = list(ranked_r)
            ranked_s = []
            s_max_raw = 0.0
            s_cov = set()
            r_cov = set(r_norm.keys())
        elif mode == "flat_late_fusion":
            k = int(p.get("k", 10))
            w_mode = str(p.get("weighting", "positive_clip"))
            pool_mode = str(p.get("pool_mode", "max"))
            gamma = float(p.get("exclusion_penalty_gamma", 0.0))
            alpha = float(p.get("alpha", 0.50))
            fusion_method = str(p.get("fusion_method", "weighted"))
            missing_policy = str(p.get("missing_policy", "zero_fill"))
            k_rrf = int(p.get("k_rrf", 10))
            soft_prior_lambda = float(p.get("soft_group_lambda", 0.0))

            s_raw, s_norm, s_max_raw, s1_s_raw = _compute_flat_sample_scores_from_sims(
                s_cache, all_s_sims[idx], k=k, weighting=w_mode
            )
            r_raw, r_norm, r_max_raw, _ = _compute_flat_rubric_scores_from_sims(
                r_cache, all_r_s2_sims[idx], pool_mode=pool_mode, exclusion_penalty_gamma=gamma
            )
            ranked_s = sorted(s_norm.items(), key=lambda kv: (-kv[1], kv[0]))
            ranked_r = sorted(r_norm.items(), key=lambda kv: (-kv[1], kv[0]))
            s_cov = s_cache["covered_refs"]
            r_cov = r_cache["covered_refs"]

            # Optional Stage-1 soft group prior (E4)
            grp_prior: Dict[str, float] = {}
            if soft_prior_lambda > 0:
                s1_r_raw: Dict[str, float] = {}
                for g_pos, g_id in enumerate(r_cache["s1_group_id"]):
                    gsim = float(all_r_s1_sims[idx, g_pos])
                    if g_id not in s1_r_raw or gsim > s1_r_raw[g_id]:
                        s1_r_raw[g_id] = gsim
                s1_f, _, _ = fuse_stage1_groups(
                    eligible_groups=("C1", "C2", "C3", "C4"),
                    sample_raw_scores=s1_s_raw,
                    rubric_raw_scores=s1_r_raw,
                    beta=0.50,
                    normalization_method="min_max",
                    top_k_groups=2,
                )
                grp_prior = {it["group_id"]: float(it["fused_score"]) for it in s1_f}

            all_cands = sorted(set(s_norm.keys()) | set(r_norm.keys()))
            fused_dict: Dict[str, float] = {}
            if fusion_method == "rrf":
                s_rank = {c: i + 1 for i, (c, _) in enumerate(ranked_s)}
                r_rank = {c: i + 1 for i, (c, _) in enumerate(ranked_r)}
                for c in all_cands:
                    sc = (1.0 / (k_rrf + s_rank[c]) if c in s_rank else 0.0) + (1.0 / (k_rrf + r_rank[c]) if c in r_rank else 0.0)
                    if soft_prior_lambda > 0:
                        sc += soft_prior_lambda * (1.0 / (k_rrf + 1)) * grp_prior.get(CRIT_TO_GROUP.get(c, ""), 0.0)
                    fused_dict[c] = sc
            else:
                for c in all_cands:
                    in_s = c in s_cov
                    in_r = c in r_cov
                    vs = s_norm.get(c, 0.0)
                    vr = r_norm.get(c, 0.0)
                    if missing_policy == "reweight_available_branch":
                        if in_s and in_r:
                            sc = alpha * vs + (1.0 - alpha) * vr
                        elif in_s:
                            sc = vs
                        elif in_r:
                            sc = vr
                        else:
                            sc = 0.0
                    elif missing_policy == "explicit_abstention_on_missing_sample":
                        # Zero-fill missing sample score AND abstain below if top candidate lacks sample
                        sc = alpha * vs + (1.0 - alpha) * vr
                    else:
                        # zero_fill (default clean missing-branch policy)
                        sc = alpha * vs + (1.0 - alpha) * vr
                    if soft_prior_lambda > 0:
                        sc += soft_prior_lambda * grp_prior.get(CRIT_TO_GROUP.get(c, ""), 0.0)
                    fused_dict[c] = sc

            fused_ranked = sorted(
                fused_dict.items(),
                key=lambda kv: (-kv[1], -r_raw.get(kv[0], 0.0), -s_raw.get(kv[0], 0.0), kv[0]),
            )
        else:
            raise ValueError(f"Unsupported mode: {mode}")

        # Decision & Optional Calibration
        top1_ref = fused_ranked[0][0] if fused_ranked else None
        top1_score = fused_ranked[0][1] if fused_ranked else 0.0
        top2_score = fused_ranked[1][1] if len(fused_ranked) > 1 else 0.0
        margin = top1_score - top2_score
        s_top1 = ranked_s[0][0] if ranked_s else None
        r_top1 = ranked_r[0][0] if ranked_r else None
        agree = (s_top1 == r_top1) if (s_top1 is not None and r_top1 is not None) else None
        sample_has_top1 = (top1_ref in s_cov) if top1_ref else False
        max_raw_any = max(s_max_raw, r_max_raw)

        review_reasons: List[str] = []
        if top1_ref is None or max_raw_any < 0.70:
            status = "NO_MATCH"
        elif mode == "flat_late_fusion" and p.get("missing_policy") == "explicit_abstention_on_missing_sample" and not sample_has_top1:
            status = "NEEDS_REVIEW"
            review_reasons.append("missing_sample_branch_support")
        elif calibrator is not None and abstain_threshold_prob is not None:
            feat = np.array([[top1_score, margin, 1.0 if agree else 0.0, 1.0 if sample_has_top1 else 0.0]], dtype=np.float64)
            prob = float(calibrator.predict_proba(feat)[0, 1])
            status = "PREDICTED" if prob >= abstain_threshold_prob else "NEEDS_REVIEW"
        else:
            min_raw = float(p.get("min_raw_for_predict", 0.78))
            min_margin = float(p.get("min_margin_for_predict", 0.08))
            req_agree = bool(p.get("require_branch_agreement", False))
            if max_raw_any < min_raw:
                status = "NEEDS_REVIEW"
                review_reasons.append("low_raw_similarity")
            elif margin < min_margin:
                status = "NEEDS_REVIEW"
                review_reasons.append("low_margin")
            elif req_agree and agree is False:
                status = "NEEDS_REVIEW"
                review_reasons.append("branch_disagreement")
            else:
                status = "PREDICTED"

        cal_prob = None
        if calibrator is not None:
            feat = np.array([[top1_score, margin, 1.0 if agree else 0.0, 1.0 if sample_has_top1 else 0.0]], dtype=np.float64)
            cal_prob = float(calibrator.predict_proba(feat)[0, 1])

        rows.append(
            _make_row_from_dicts(
                model_id=model_id,
                record_id=rec_id,
                family_id=fam_id,
                fused_ranked=fused_ranked,
                sample_ranked=ranked_s,
                rubric_ranked=ranked_r,
                top_raw_sample=s_max_raw,
                top_raw_rubric=r_max_raw,
                stage1_top2=[],
                force_status=status,
                sample_covered=s_cov,
                rubric_covered=r_cov,
                calibrated_prob=cal_prob,
                review_reasons=review_reasons,
            )
        )

    return pd.DataFrame(rows)


def _make_row_from_dicts(
    *,
    model_id: str,
    record_id: str,
    family_id: str,
    fused_ranked: List[Tuple[str, float]],
    sample_ranked: List[Tuple[str, float]],
    rubric_ranked: List[Tuple[str, float]],
    top_raw_sample: float,
    top_raw_rubric: float,
    stage1_top2: List[str],
    force_status: str,
    sample_covered: Set[str],
    rubric_covered: Set[str],
    calibrated_prob: Optional[float] = None,
    review_reasons: Optional[List[str]] = None,
) -> Dict[str, Any]:
    top1 = fused_ranked[0][0] if fused_ranked else None
    top1_sc = fused_ranked[0][1] if fused_ranked else 0.0
    top2_sc = fused_ranked[1][1] if len(fused_ranked) > 1 else 0.0
    s_top1 = sample_ranked[0][0] if sample_ranked else None
    r_top1 = rubric_ranked[0][0] if rubric_ranked else None
    agree = (s_top1 == r_top1) if (s_top1 is not None and r_top1 is not None) else None
    pred_crit = top1 if force_status == "PREDICTED" else None
    pred_grp = CRIT_TO_GROUP.get(pred_crit) if pred_crit else None
    top_cand_grp = CRIT_TO_GROUP.get(top1) if top1 else None

    return {
        "model_id": model_id,
        "record_id": record_id,
        "event_family_id": family_id,
        "status": force_status,
        "predicted_criterion_ref": pred_crit,
        "predicted_group_id": pred_grp,
        "top_candidate_criterion_ref": top1,
        "top_candidate_group_id": top_cand_grp,
        "top_score": round(float(top1_sc), 6),
        "criterion_margin": round(float(top1_sc - top2_sc), 6),
        "top_raw_sample_similarity": round(float(top_raw_sample), 6),
        "top_raw_rubric_similarity": round(float(top_raw_rubric), 6),
        "stage1_top2_groups": json.dumps(stage1_top2, ensure_ascii=False),
        "top10_fused_criteria": json.dumps([c for c, _ in fused_ranked[:10]], ensure_ascii=False),
        "top5_sample_criteria": json.dumps([c for c, _ in sample_ranked[:5]], ensure_ascii=False),
        "top5_rubric_criteria": json.dumps([c for c, _ in rubric_ranked[:5]], ensure_ascii=False),
        "sample_top1": s_top1,
        "rubric_top1": r_top1,
        "branch_agreement": agree,
        "top1_has_sample_support": (top1 in sample_covered) if top1 else False,
        "top1_has_rubric_support": (top1 in rubric_covered) if top1 else False,
        "calibrated_prob": round(float(calibrated_prob), 6) if calibrated_prob is not None else None,
        "review_reasons_json": json.dumps(review_reasons or [], ensure_ascii=False),
    }


def evaluate_predictions(
    preds_df: pd.DataFrame,
    gold_df: pd.DataFrame,
    *,
    dataset_label: str,
    abstain_token: str = "__ABSTAIN__",
) -> Tuple[Dict[str, Any], pd.DataFrame, pd.DataFrame]:
    """Compute complete Section 9 ranking, classification, selective, and calibration metrics."""
    fam_col = "event_family_id" if "event_family_id" in gold_df.columns else "unified_event_family_id"
    joined = preds_df.merge(
        gold_df[["record_id", "Ma_Muc", fam_col]].rename(columns={"Ma_Muc": "gold_criterion_ref", fam_col: "gold_family_id"}),
        on="record_id",
        how="inner",
        validate="one_to_one",
    )
    assert len(joined) == len(gold_df), f"Row mismatch: preds={len(joined)} vs gold={len(gold_df)}"

    n = len(joined)
    y_true = joined["gold_criterion_ref"].astype(str).tolist()
    observed_labels = sorted(set(y_true))
    all_18 = list(ALL_18_EVENT_REFS)

    y_top1 = [str(r["top_candidate_criterion_ref"] or "__NONE__") for _, r in joined.iterrows()]
    top1_acc = sum(1 for a, b in zip(y_true, y_top1) if a == b) / float(n)
    macro_f1_top1_obs = float(f1_score(y_true, y_top1, labels=observed_labels, average="macro", zero_division=0))
    macro_f1_top1_18 = float(f1_score(y_true, y_top1, labels=all_18, average="macro", zero_division=0))
    weighted_f1_top1 = float(f1_score(y_true, y_top1, labels=observed_labels, average="weighted", zero_division=0))

    # End-to-end with abstentions
    y_e2e = [
        str(r["predicted_criterion_ref"]) if r["status"] == "PREDICTED" and r["predicted_criterion_ref"] else abstain_token
        for _, r in joined.iterrows()
    ]
    macro_f1_e2e_obs = float(f1_score(y_true, y_e2e, labels=observed_labels, average="macro", zero_division=0))
    weighted_f1_e2e = float(f1_score(y_true, y_e2e, labels=observed_labels, average="weighted", zero_division=0))

    # Top-k / Recall@k / MRR
    top3_hits = 0
    top5_hits = 0
    top10_hits = 0
    mrr_sum = 0.0
    sample_top1_hits = 0
    rubric_top1_hits = 0
    for _, row in joined.iterrows():
        gt = str(row["gold_criterion_ref"])
        cands = json.loads(str(row["top10_fused_criteria"]))
        if gt in cands[:3]:
            top3_hits += 1
        if gt in cands[:5]:
            top5_hits += 1
        if gt in cands[:10]:
            top10_hits += 1
            mrr_sum += 1.0 / (cands[:10].index(gt) + 1)
        if str(row.get("sample_top1") or "") == gt:
            sample_top1_hits += 1
        if str(row.get("rubric_top1") or "") == gt:
            rubric_top1_hits += 1

    # Practical / Selective stats
    pred_mask = joined["status"] == "PREDICTED"
    n_pred = int(pred_mask.sum())
    n_corr_auto = int((pred_mask & (joined["predicted_criterion_ref"].astype(str) == joined["gold_criterion_ref"].astype(str))).sum())
    n_wrong_auto = n_pred - n_corr_auto
    n_review = int((joined["status"] == "NEEDS_REVIEW").sum())
    n_nomatch = int((joined["status"] == "NO_MATCH").sum())
    sel_prec = n_corr_auto / float(n_pred) if n_pred else 0.0
    coverage = n_pred / float(n)
    auto_recall = n_corr_auto / float(n)

    # Zero-support 3.9/3.10 false positives
    fp_39 = int((joined["top_candidate_criterion_ref"].astype(str) == "3.9").sum())
    fp_310 = int((joined["top_candidate_criterion_ref"].astype(str) == "3.10").sum())

    # Per-criterion breakdown (based on unabstained top1 candidate ranking AND selective e2e)
    p_t1, r_t1, f1_t1, sup_t1 = precision_recall_fscore_support(y_true, y_top1, labels=observed_labels, zero_division=0)
    per_crit_rows = []
    for i, lbl in enumerate(observed_labels):
        sub = joined[joined["gold_criterion_ref"].astype(str) == lbl]
        c_sup = len(sub)
        c_t1 = int((sub["top_candidate_criterion_ref"].astype(str) == lbl).sum())
        c_pred = int((sub["status"] == "PREDICTED").sum())
        c_corr_a = int(((sub["status"] == "PREDICTED") & (sub["predicted_criterion_ref"].astype(str) == lbl)).sum())
        per_crit_rows.append(
            {
                "dataset": dataset_label,
                "model_id": str(joined["model_id"].iloc[0]),
                "criterion_ref": lbl,
                "support": c_sup,
                "top1_hits": c_t1,
                "top1_precision": round(float(p_t1[i]), 6),
                "top1_recall": round(float(r_t1[i]), 6),
                "top1_f1": round(float(f1_t1[i]), 6),
                "auto_predicted_count": c_pred,
                "auto_correct_count": c_corr_a,
                "auto_coverage": round(c_pred / float(c_sup), 6) if c_sup else 0.0,
            }
        )
    per_crit_df = pd.DataFrame(per_crit_rows)

    pred_cols = sorted(set(observed_labels) | set(y_top1))
    cm_df = pd.crosstab(
        pd.Series(y_true, name="gold_criterion_ref"),
        pd.Series(y_top1, name="top1_predicted"),
        dropna=False,
    ).reindex(index=observed_labels, columns=pred_cols, fill_value=0)

    summary = {
        "dataset": dataset_label,
        "model_id": str(joined["model_id"].iloc[0]),
        "n_records": n,
        "n_families": int(joined["gold_family_id"].nunique()),
        "observed_criteria_count": len(observed_labels),
        "top1_accuracy": round(top1_acc, 6),
        "top3_accuracy": round(top3_hits / float(n), 6),
        "top5_accuracy": round(top5_hits / float(n), 6),
        "recall_at_10": round(top10_hits / float(n), 6),
        "mrr": round(mrr_sum / float(n), 6),
        "macro_f1_top1_observed": round(macro_f1_top1_obs, 6),
        "macro_f1_top1_18class": round(macro_f1_top1_18, 6),
        "weighted_f1_top1": round(weighted_f1_top1, 6),
        "macro_f1_e2e_observed": round(macro_f1_e2e_obs, 6),
        "weighted_f1_e2e": round(weighted_f1_e2e, 6),
        "auto_predicted_count": n_pred,
        "correct_auto_count": n_corr_auto,
        "wrong_auto_count": n_wrong_auto,
        "selective_precision": round(sel_prec, 6),
        "auto_coverage": round(coverage, 6),
        "auto_recall": round(auto_recall, 6),
        "abstention_review_rate": round((n_review + n_nomatch) / float(n), 6),
        "sample_branch_top1": round(sample_top1_hits / float(n), 6),
        "rubric_branch_top1": round(rubric_top1_hits / float(n), 6),
        "false_positives_3_9_and_3_10": fp_39 + fp_310,
    }
    return summary, per_crit_df, cm_df


def paired_family_comparison(
    preds_a: pd.DataFrame,
    preds_b: pd.DataFrame,
    gold_df: pd.DataFrame,
    *,
    name_a: str,
    name_b: str,
    n_boot: int = 2000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Paired family-clustered bootstrap & exact McNemar/permutation test between Model A (new) and B (baseline)."""
    fam_col = "event_family_id" if "event_family_id" in gold_df.columns else "unified_event_family_id"
    m = gold_df[["record_id", "Ma_Muc", fam_col]].merge(
        preds_a[["record_id", "top_candidate_criterion_ref"]].rename(columns={"top_candidate_criterion_ref": "pred_a"}),
        on="record_id",
    ).merge(
        preds_b[["record_id", "top_candidate_criterion_ref"]].rename(columns={"top_candidate_criterion_ref": "pred_b"}),
        on="record_id",
    )
    hit_a = (m["pred_a"].astype(str) == m["Ma_Muc"].astype(str)).astype(int).to_numpy()
    hit_b = (m["pred_b"].astype(str) == m["Ma_Muc"].astype(str)).astype(int).to_numpy()
    diff_vec = hit_a - hit_b
    delta_top1 = float(diff_vec.mean())

    # Disagreement counts for McNemar
    n10 = int(((hit_a == 1) & (hit_b == 0)).sum())  # A right, B wrong
    n01 = int(((hit_a == 0) & (hit_b == 1)).sum())  # A wrong, B right
    # Exact two-sided binomial McNemar p-value
    k_disc = n10 + n01
    if k_disc == 0:
        mcnemar_p = 1.0
    else:
        lo = min(n10, n01)
        mcnemar_p = min(1.0, 2.0 * sum(math.comb(k_disc, i) * (0.5 ** k_disc) for i in range(lo + 1)))

    # Family-clustered bootstrap (resampling event families with replacement)
    fams = m[fam_col].astype(str).to_numpy()
    uniq_fams = np.array(sorted(set(fams)))
    fam_indices = [np.where(fams == uf)[0] for uf in uniq_fams]
    rng = np.random.default_rng(seed)

    boot_deltas = np.empty(n_boot, dtype=np.float64)
    n_fam = len(uniq_fams)
    for b_idx in range(n_boot):
        sampled = rng.integers(0, n_fam, size=n_fam)
        sel_idx = np.concatenate([fam_indices[j] for j in sampled])
        boot_deltas[b_idx] = float(diff_vec[sel_idx].mean())

    ci_low, ci_high = np.percentile(boot_deltas, [2.5, 97.5]).tolist()

    # Family-level sign-flip permutation p-value (handles multi-post correlation within families cleanly)
    fam_diffs = np.array([float(diff_vec[idxs].sum()) for idxs in fam_indices], dtype=np.float64)
    obs_sum = float(fam_diffs.sum())
    n_tot = float(len(diff_vec))
    ge_cnt = 0
    for _ in range(n_boot):
        signs = rng.choice([-1.0, 1.0], size=n_fam)
        if abs(float((fam_diffs * signs).sum())) >= abs(obs_sum) - 1e-12:
            ge_cnt += 1
    perm_p = (ge_cnt + 1.0) / (n_boot + 1.0)

    return {
        "comparison": f"{name_a} vs {name_b}",
        "n_records": int(len(m)),
        "n_families": int(n_fam),
        "top1_a": round(float(hit_a.mean()), 6),
        "top1_b": round(float(hit_b.mean()), 6),
        "delta_top1_pp": round(delta_top1 * 100.0, 3),
        "boot_ci95_low_pp": round(float(ci_low) * 100.0, 3),
        "boot_ci95_high_pp": round(float(ci_high) * 100.0, 3),
        "a_rescued_vs_b": n10,
        "a_broken_vs_b": n01,
        "net_wins": n10 - n01,
        "mcnemar_exact_p": round(float(mcnemar_p), 6),
        "family_perm_p": round(float(perm_p), 6),
    }


def compute_branch_contribution(
    preds_2branch: pd.DataFrame,
    gold_df: pd.DataFrame,
    *,
    model_id: str,
    dataset_label: str,
) -> Dict[str, Any]:
    """Exact Section 12 6-way branch contribution decomposition for 2-branch-kNN."""
    m = preds_2branch.merge(gold_df[["record_id", "Ma_Muc"]], on="record_id", how="inner")
    n = len(m)
    both_correct = 0
    sample_only_correct = 0
    rubric_only_correct = 0
    both_wrong = 0
    one_branch_unavail = 0
    both_unavail = 0

    rescued_by_rubric = 0   # Fused correct while Sample top1 wrong
    broken_by_rubric = 0    # Fused wrong while Sample top1 correct
    rescued_by_sample = 0   # Fused correct while Rubric top1 wrong
    broken_by_sample = 0    # Fused wrong while Rubric top1 correct

    for _, r in m.iterrows():
        gt = str(r["Ma_Muc"])
        s_top = r.get("sample_top1")
        r_top = r.get("rubric_top1")
        f_top = r.get("top_candidate_criterion_ref")

        s_ok = (str(s_top) == gt) if s_top else False
        r_ok = (str(r_top) == gt) if r_top else False
        f_ok = (str(f_top) == gt) if f_top else False

        if not s_top and not r_top:
            both_unavail += 1
        elif (not s_top) or (not r_top):
            one_branch_unavail += 1
        elif s_ok and r_ok:
            both_correct += 1
        elif s_ok and not r_ok:
            sample_only_correct += 1
        elif (not s_ok) and r_ok:
            rubric_only_correct += 1
        else:
            both_wrong += 1

        if f_ok and not s_ok:
            rescued_by_rubric += 1
        if (not f_ok) and s_ok:
            broken_by_rubric += 1
        if f_ok and not r_ok:
            rescued_by_sample += 1
        if (not f_ok) and r_ok:
            broken_by_sample += 1

    return {
        "dataset": dataset_label,
        "model_id": model_id,
        "n_records": n,
        "both_correct": both_correct,
        "sample_correct_rubric_wrong": sample_only_correct,
        "rubric_correct_sample_wrong": rubric_only_correct,
        "both_wrong": both_wrong,
        "one_branch_unavailable": one_branch_unavail,
        "both_insufficient": both_unavail,
        "rescued_by_rubric": rescued_by_rubric,
        "broken_by_rubric": broken_by_rubric,
        "net_rubric_contribution": rescued_by_rubric - broken_by_rubric,
        "rescued_by_sample": rescued_by_sample,
        "broken_by_sample": broken_by_sample,
        "net_sample_contribution": rescued_by_sample - broken_by_sample,
    }


def compute_calibration_metrics(
    probs: np.ndarray,
    correct: np.ndarray,
    *,
    n_bins: int = 10,
) -> Dict[str, Any]:
    """Compute Brier score, LogLoss, and uniform-bin ECE cleanly."""
    if len(probs) == 0:
        return {"brier": None, "logloss": None, "ece_10bin": None, "n": 0}
    p_clip = np.clip(probs, 1e-6, 1.0 - 1e-6)
    brier = float(brier_score_loss(correct, p_clip))
    try:
        ll = float(log_loss(correct, p_clip, labels=[0, 1]))
    except Exception:
        ll = None
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (p_clip >= lo) & (p_clip <= hi if i == n_bins - 1 else p_clip < hi)
        if mask.sum() > 0:
            ece += (mask.sum() / float(len(p_clip))) * abs(float(correct[mask].mean()) - float(p_clip[mask].mean()))
    return {
        "brier": round(brier, 6),
        "logloss": round(ll, 6) if ll is not None else None,
        "ece_10bin": round(float(ece), 6),
        "n": int(len(probs)),
    }
