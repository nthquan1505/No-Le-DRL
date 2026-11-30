"""Train-only Sample Branch evaluation index builder slicing production embeddings unchanged."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.integrity import sha256_file


def assert_train_eval_disjointness(
    *,
    split_df: pd.DataFrame,
    indexed_meta_df: pd.DataFrame,
) -> None:
    """Enforce the five mandatory Part 6 partition and index isolation assertions."""
    train_df = split_df[split_df["split"] == "train"]
    dev_df = split_df[split_df["split"] == "dev"]
    test_df = split_df[split_df["split"] == "test"]

    train_record_ids = set(train_df["record_id"].astype(str))
    dev_record_ids = set(dev_df["record_id"].astype(str))
    test_record_ids = set(test_df["record_id"].astype(str))

    train_event_family_ids = set(train_df["event_family_id"].astype(str))
    dev_event_family_ids = set(dev_df["event_family_id"].astype(str))
    test_event_family_ids = set(test_df["event_family_id"].astype(str))

    indexed_record_ids = set(indexed_meta_df["record_id"].astype(str))
    indexed_family_ids = set(indexed_meta_df["event_family_id"].astype(str))

    assert train_record_ids.isdisjoint(dev_record_ids), "Train & Dev record_ids overlap!"
    assert train_record_ids.isdisjoint(test_record_ids), "Train & Test record_ids overlap!"
    assert train_event_family_ids.isdisjoint(dev_event_family_ids), "Train & Dev event families overlap!"
    assert train_event_family_ids.isdisjoint(test_event_family_ids), "Train & Test event families overlap!"
    assert indexed_record_ids == train_record_ids, "Indexed records do not match Train records 1:1!"
    assert indexed_family_ids.isdisjoint(dev_event_family_ids), "Indexed families leak into Dev!"
    assert indexed_family_ids.isdisjoint(test_event_family_ids), "Indexed families leak into Test!"


def build_train_only_sample_index(
    *,
    split_df: pd.DataFrame,
    prod_sample_embeddings_path: Path,
    prod_sample_metadata_path: Path,
    run_dir: Path,
    l2_tolerance: float = 1e-4,
) -> Dict[str, Any]:
    """Slice exact Train-only rows from production Sample embeddings without re-encoding."""
    prod_meta = pd.read_parquet(prod_sample_metadata_path)
    prod_emb = np.load(prod_sample_embeddings_path, mmap_mode="r")

    if len(prod_meta) != prod_emb.shape[0]:
        raise ValueError(
            f"Production Sample metadata rows ({len(prod_meta)}) != embeddings rows ({prod_emb.shape[0]})."
        )

    # Map production Sample rows cleanly via source_stt (or fallback record_id)
    key_col = "source_stt" if "source_stt" in prod_meta.columns else "record_id"
    prod_lookup: Dict[str, Dict[str, Any]] = {}
    for _, prow in prod_meta.iterrows():
        k = str(prow[key_col]).strip()
        if k in prod_lookup:
            raise ValueError(f"Duplicate {key_col}={k!r} in production sample_metadata.parquet")
        prod_lookup[k] = prow.to_dict()

    train_split = split_df[split_df["split"] == "train"].copy().reset_index(drop=True)
    selected_prod_rows: List[int] = []
    meta_records: List[Dict[str, Any]] = []

    for new_emb_row, srow in train_split.iterrows():
        lookup_key = str(srow["source_stt"]).strip() if key_col == "source_stt" else str(srow["record_id"]).strip()
        if lookup_key not in prod_lookup:
            raise KeyError(
                f"Train record {srow['record_id']!r} ({key_col}={lookup_key!r}) not found in "
                f"{prod_sample_metadata_path}. Refusing to guess or re-encode."
            )
        prow = prod_lookup[lookup_key]

        # Strict 1:1 title and Ma_Muc verification before slicing
        if str(srow["title"]).strip() != str(prow["event_title"]).strip():
            raise ValueError(
                f"Title mismatch at {key_col}={lookup_key!r}: "
                f"CSV={srow['title']!r} vs meta={prow['event_title']!r}"
            )
        if str(srow["Ma_Muc"]).strip() != str(prow["criterion_ref"]).strip():
            raise ValueError(
                f"Label mismatch at {key_col}={lookup_key!r}: "
                f"CSV={srow['Ma_Muc']!r} vs meta={prow['criterion_ref']!r}"
            )

        orig_row = int(prow["embedding_row"])
        selected_prod_rows.append(orig_row)

        rec = dict(prow)
        rec["embedding_row"] = int(new_emb_row)
        rec["original_embedding_row"] = orig_row
        rec["record_id"] = str(srow["record_id"])
        rec["event_family_id"] = str(srow["event_family_id"])
        rec["Ma_Muc"] = str(srow["Ma_Muc"])
        rec["group_ref"] = str(srow["group_ref"])
        rec["source_provenance"] = (
            f"sliced_row={orig_row};source_stt={srow['source_stt']};source_row_index={srow['source_row_index']}"
        )
        meta_records.append(rec)

    train_embeddings = np.array(prod_emb[selected_prod_rows], dtype=np.float32, copy=True)
    # Bit-for-bit preservation check
    for idx, orig_row in enumerate(selected_prod_rows):
        if not np.array_equal(train_embeddings[idx], prod_emb[orig_row]):
            raise AssertionError(f"Sliced embedding mismatch at train_row={idx}, orig_row={orig_row}")

    norms = np.linalg.norm(train_embeddings, axis=1)
    max_norm_err = float(np.max(np.abs(norms - 1.0))) if len(norms) else 0.0
    if max_norm_err > l2_tolerance:
        raise ValueError(f"Sliced Train embeddings exceed L2 tolerance: max_err={max_norm_err:.3e}")

    train_meta_df = pd.DataFrame(meta_records)
    assert_train_eval_disjointness(split_df=split_df, indexed_meta_df=train_meta_df)

    index_dir = run_dir / "sample_branch_eval"
    index_dir.mkdir(parents=True, exist_ok=True)
    emb_out_path = index_dir / "sample_embeddings_train.npy"
    meta_out_path = index_dir / "sample_metadata_train.parquet"
    manifest_out_path = index_dir / "sample_index_manifest.json"

    np.save(emb_out_path, train_embeddings)
    train_meta_df.to_parquet(meta_out_path, index=False)

    manifest = {
        "schema_version": "sample-branch-eval-index-v1",
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_sample_embeddings": str(prod_sample_embeddings_path),
        "source_sample_embeddings_sha256": sha256_file(prod_sample_embeddings_path),
        "train_embeddings_path": str(emb_out_path),
        "train_embeddings_sha256": sha256_file(emb_out_path),
        "train_metadata_path": str(meta_out_path),
        "train_metadata_sha256": sha256_file(meta_out_path),
        "shape": list(train_embeddings.shape),
        "dtype": str(train_embeddings.dtype),
        "l2_max_abs_error": max_norm_err,
        "reencoded": False,
        "sliced_bit_exact": True,
        "disjointness_assertions_passed": True,
        "train_record_count": int(len(train_meta_df)),
        "train_event_family_count": int(train_meta_df["event_family_id"].nunique()),
    }
    manifest_out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest
