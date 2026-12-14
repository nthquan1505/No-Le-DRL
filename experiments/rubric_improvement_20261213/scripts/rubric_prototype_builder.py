"""Fold-safe, provenance-verified Rubric prototype builder for E5-small retrieval.

Builds a `ReferenceBranchDataset` dynamically for any allowed set of training
`event_family_id`s by combining policy-grounded (`POLICY_PDF`) prototypes with
ONLY those empirical anchors in `anchor_bank_train_only.csv` whose
`source_event_family_id` belongs strictly to `allowed_train_families`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.classification.data.loaders import ReferenceBranchDataset, load_json_file, load_yaml_file
from src.classification.embeddings.event_embedder import _load_matching_e5_model
from src.classification.embeddings.event_text_builder import normalize_event_text

# Map Rubric v3 anchor_types to Sample/Rubric fusion `prototype_type` weights
# (used by `src/classification/fusion/score_fusion.py::aggregate_rubric_stage2`)
ANCHOR_TYPE_TO_PROTO_TYPE = {
    "core_semantic": "official_definition",        # weight 1.00
    "typical_example": "verified_anchor",          # weight 1.00
    "boundary_example": "partial_anchor",          # weight 0.85
    "exclusion_example": "exclusion_contrastive",  # non-positive contrastive target
    "contrastive_example": "exclusion_contrastive",# non-positive contrastive target
}


class CachedPassageEncoder:
    """Lazy-loaded local E5-small encoder with in-memory text cache for fast deterministic fold builds."""

    def __init__(self, embedding_config: Dict[str, Any], device: str = "cpu") -> None:
        self.embedding_config = embedding_config
        self.device = device
        self._model = None
        self._cache: Dict[str, np.ndarray] = {}

    def _ensure_model(self):
        if self._model is None:
            self._model = _load_matching_e5_model(self.embedding_config, device=self.device)
        return self._model

    def encode_passages(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            dim = int(self.embedding_config.get("embedding_dimension", 384))
            return np.zeros((0, dim), dtype=np.float32)

        missing = [t for t in dict.fromkeys(texts) if t not in self._cache]
        if missing:
            model = self._ensure_model()
            vecs = model.encode(
                missing,
                batch_size=32,
                show_progress_bar=False,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
            arr = np.asarray(vecs, dtype=np.float32)
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            arr = (arr / np.maximum(norms, 1e-12)).astype(np.float32)
            for t, v in zip(missing, arr):
                self._cache[t] = v

        mat = np.vstack([self._cache[t] for t in texts]).astype(np.float32)
        return mat


def build_fold_rubric_dataset(
    *,
    rubric_improved_normalized: Dict[str, Any],
    anchor_bank_df: pd.DataFrame,
    allowed_train_families: Set[str],
    forbidden_eval_families: Set[str],
    encoder: CachedPassageEncoder,
    include_negative_anchors: bool = True,
) -> ReferenceBranchDataset:
    """Construct a zero-leakage Rubric `ReferenceBranchDataset` for one fold or frozen split."""
    assert allowed_train_families.isdisjoint(forbidden_eval_families), (
        "LEAKAGE DETECTED: allowed_train_families overlaps forbidden_eval_families!"
    )

    records: List[Dict[str, Any]] = []
    texts: List[str] = []

    # 1. Stage 1 group prototypes (C1-C4) from clean policy group summaries
    for g_id in ("C1", "C2", "C3", "C4"):
        grp = (rubric_improved_normalized.get("groups") or {}).get(g_id) or {}
        g_name = normalize_event_text(grp.get("name", g_id))
        g_desc = normalize_event_text(grp.get("group_semantic_summary") or g_name)
        emb_text = f"passage: {g_desc}"
        records.append(
            {
                "embedding_row": len(records),
                "prototype_id": f"v3_group_{g_id}_main",
                "prototype_type": "official_definition",
                "stage": "group",
                "group_id": g_id,
                "criterion_ref": None,
                "criterion_key": None,
                "anchor_status": "official_definition",
                "criterion_anchor_status": "official_definition",
                "criterion_anchors_status": "official_definition",
                "eligibility_class": "positive_candidate",
                "event_matchable": True,
                "is_positive_target": True,
                "has_uncertain": False,
                "source_event_family_id": "POLICY_PDF",
                "anchor_type": "group_definition",
                "embedding_text": emb_text,
            }
        )
        texts.append(emb_text)

    # 2. Stage 2 criterion anchors strictly filtered by fold training families
    items_by_ref = {
        str(v["ref"]).strip(): (k, v)
        for k, v in (rubric_improved_normalized.get("items") or {}).items()
        if isinstance(v, dict) and "ref" in v
    }

    for _, arow in anchor_bank_df.iterrows():
        cref = str(arow["criterion_code"]).strip()
        if cref not in items_by_ref:
            continue
        ckey, citem = items_by_ref[cref]
        if citem.get("event_matchable") is not True:
            continue

        src_fam = str(arow["source_event_family_id"]).strip()
        id_stat = str(arow["identity_verification_status"]).strip()

        # Hard provenance & leakage filter
        if src_fam in forbidden_eval_families:
            continue
        if src_fam != "POLICY_PDF":
            if src_fam not in allowed_train_families:
                continue
            if id_stat not in {"STRONG_IDENTITY", "POTENTIALLY_STRONG_REVIEWED", "OFFICIAL_SAMPLE_VERIFIED"}:
                continue

        atype = str(arow["anchor_type"]).strip()
        is_pos = atype in {"core_semantic", "typical_example", "boundary_example"}
        if not include_negative_anchors and not is_pos:
            continue

        proto_type = ANCHOR_TYPE_TO_PROTO_TYPE.get(atype, "verified_anchor")
        clean_anchor = normalize_event_text(arow["anchor_text"])
        if not clean_anchor:
            continue
        emb_text = f"passage: {clean_anchor}"

        has_unc = bool(citem.get("uncertain")) or (citem.get("uncertainty_status") not in (None, "resolved"))
        records.append(
            {
                "embedding_row": len(records),
                "prototype_id": str(arow["anchor_id"]),
                "prototype_type": proto_type,
                "stage": "criterion",
                "group_id": str(citem.get("group", "")),
                "criterion_ref": cref,
                "criterion_key": ckey,
                "anchor_status": "official_definition" if src_fam == "POLICY_PDF" else "verified",
                "criterion_anchor_status": "verified",
                "criterion_anchors_status": "verified",
                "eligibility_class": "positive_candidate" if is_pos else "negative_contrastive",
                "event_matchable": True,
                "is_positive_target": is_pos,
                "has_uncertain": has_unc,
                "source_event_family_id": src_fam,
                "anchor_type": atype,
                "embedding_text": emb_text,
            }
        )
        texts.append(emb_text)

    # Assert zero leakage on final built records
    built_fams = {r["source_event_family_id"] for r in records if r["source_event_family_id"] != "POLICY_PDF"}
    assert built_fams.isdisjoint(forbidden_eval_families), (
        f"LEAKAGE DETECTED in built rubric records: {built_fams & forbidden_eval_families}"
    )

    emb_matrix = encoder.encode_passages(texts)
    meta_df = pd.DataFrame(records)
    return ReferenceBranchDataset(
        branch_name="rubric_v3_fold",
        embeddings=emb_matrix,
        metadata=meta_df,
        embeddings_path=Path("in_memory_fold_rubric.npy"),
        metadata_path=Path("in_memory_fold_rubric.parquet"),
    )
