"""Tests 3, 4, 5: Train-only Sample index exclusion and bit-for-bit vector slicing."""

from __future__ import annotations

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.cohort import build_primary_cohort
from evaluation.benchmark_3x3.benchmark_3x3.config import load_benchmark_config
from evaluation.benchmark_3x3.benchmark_3x3.data_loader import load_sample_dataset
from evaluation.benchmark_3x3.benchmark_3x3.event_family import build_event_families
from evaluation.benchmark_3x3.benchmark_3x3.sample_index import (
    assert_train_eval_disjointness,
    build_train_only_sample_index,
)
from evaluation.benchmark_3x3.benchmark_3x3.splitting import create_grouped_stratified_split


def test_train_only_sample_index_excludes_dev_test_and_preserves_vectors(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg = load_benchmark_config(synthetic_workspace["bench_cfg_path"], project_root=root)
    df = load_sample_dataset(cfg)
    cohort = build_primary_cohort(df, synthetic_workspace["rubric_yaml_path"])
    fam_df = build_event_families(cohort.primary_df)
    split_df = create_grouped_stratified_split(fam_df, random_seed=42)

    run_dir = root / "outputs/bench_runs/idx_test"
    manifest = build_train_only_sample_index(
        split_df=split_df,
        prod_sample_embeddings_path=cfg.resolved_paths["sample_embeddings"],
        prod_sample_metadata_path=cfg.resolved_paths["sample_metadata"],
        run_dir=run_dir,
    )
    assert manifest["sliced_bit_exact"] is True
    assert manifest["reencoded"] is False

    train_meta = pd.read_parquet(run_dir / "sample_branch_eval/sample_metadata_train.parquet")
    train_emb = np.load(run_dir / "sample_branch_eval/sample_embeddings_train.npy")
    prod_emb = np.load(cfg.resolved_paths["sample_embeddings"])

    assert_train_eval_disjointness(split_df=split_df, indexed_meta_df=train_meta)

    dev_ids = set(split_df[split_df["split"] == "dev"]["record_id"])
    test_ids = set(split_df[split_df["split"] == "test"]["record_id"])
    dev_fams = set(split_df[split_df["split"] == "dev"]["event_family_id"])
    test_fams = set(split_df[split_df["split"] == "test"]["event_family_id"])

    assert set(train_meta["record_id"]).isdisjoint(dev_ids)
    assert set(train_meta["record_id"]).isdisjoint(test_ids)
    assert set(train_meta["event_family_id"]).isdisjoint(dev_fams)
    assert set(train_meta["event_family_id"]).isdisjoint(test_fams)

    # Bit-for-bit equality check against production matrix rows
    for new_i, orig_i in enumerate(train_meta["original_embedding_row"].tolist()):
        assert np.array_equal(train_emb[new_i], prod_emb[int(orig_i)])
