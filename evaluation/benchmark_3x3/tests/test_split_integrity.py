"""Tests 1, 2, 12, 13: event-family disjointness, duplicate isolation, no overwrite, frozen-split hash lock."""

from __future__ import annotations

import pandas as pd
import pytest

from evaluation.benchmark_3x3.benchmark_3x3.cli import main as cli_main
from evaluation.benchmark_3x3.benchmark_3x3.cohort import build_primary_cohort
from evaluation.benchmark_3x3.benchmark_3x3.config import load_benchmark_config
from evaluation.benchmark_3x3.benchmark_3x3.data_loader import load_sample_dataset
from evaluation.benchmark_3x3.benchmark_3x3.event_family import build_event_families
from evaluation.benchmark_3x3.benchmark_3x3.leakage_audit import run_leakage_audit
from evaluation.benchmark_3x3.benchmark_3x3.splitting import (
    create_grouped_stratified_split,
    load_and_verify_frozen_split,
)


def test_event_family_and_exact_duplicates_never_cross_partitions(synthetic_workspace) -> None:
    cfg = load_benchmark_config(synthetic_workspace["bench_cfg_path"], project_root=synthetic_workspace["root"])
    df = load_sample_dataset(cfg)
    cohort = build_primary_cohort(df, synthetic_workspace["rubric_yaml_path"])
    assert "3.10" in set(cohort.primary_df["Ma_Muc"]), "String criterion '3.10' must be preserved"
    assert "1.1" not in set(cohort.primary_df["Ma_Muc"]), "event_matchable=false must be excluded"

    fam_df = build_event_families(cohort.primary_df)
    split_df = create_grouped_stratified_split(fam_df, random_seed=42)

    audit = run_leakage_audit(split_df)
    assert audit.passed

    train_fams = set(split_df[split_df["split"] == "train"]["event_family_id"])
    dev_fams = set(split_df[split_df["split"] == "dev"]["event_family_id"])
    test_fams = set(split_df[split_df["split"] == "test"]["event_family_id"])
    assert train_fams.isdisjoint(dev_fams)
    assert train_fams.isdisjoint(test_fams)
    assert dev_fams.isdisjoint(test_fams)

    # Exact duplicate rows 7 & 8 must share partition
    part_7 = split_df[split_df["source_stt"] == "7"]["split"].iloc[0]
    part_8 = split_df[split_df["source_stt"] == "8"]["split"].iloc[0]
    assert part_7 == part_8


def test_existing_output_directory_not_silently_overwritten(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg_path = synthetic_workspace["bench_cfg_path"]
    rc1 = cli_main(["prepare", "--config", str(cfg_path), "--run-id", "syn_run_1", "--project-root", str(root)])
    assert rc1 == 0
    # Second run with same run-id MUST fail cleanly without overwriting
    rc2 = cli_main(["prepare", "--config", str(cfg_path), "--run-id", "syn_run_1", "--project-root", str(root)])
    assert rc2 != 0


def test_frozen_split_reuse_succeeds_then_fails_when_input_changes(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg_path = synthetic_workspace["bench_cfg_path"]
    rc1 = cli_main(["prepare", "--config", str(cfg_path), "--run-id", "frozen_src", "--project-root", str(root)])
    assert rc1 == 0

    frozen_dir = root / "outputs/bench_runs/frozen_src"
    reused_df, lock = load_and_verify_frozen_split(
        frozen_run_dir=frozen_dir,
        sample_dataset_path=synthetic_workspace["csv_path"],
    )
    assert len(reused_df) == 22
    assert lock["random_seed"] == 42

    # Mutate dataset CSV -> frozen reuse MUST fail
    csv_text = synthetic_workspace["csv_path"].read_text(encoding="utf-8-sig")
    synthetic_workspace["csv_path"].write_text(csv_text + "\n", encoding="utf-8-sig")
    with pytest.raises(ValueError, match="SHA-256 changed"):
        load_and_verify_frozen_split(
            frozen_run_dir=frozen_dir,
            sample_dataset_path=synthetic_workspace["csv_path"],
        )
