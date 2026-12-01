"""Tests 8, 9, 10: Gold-label isolation during inference, 3x3 grid generation, Locked Test guard."""

from __future__ import annotations

import pandas as pd
import pytest

from evaluation.benchmark_3x3.benchmark_3x3.benchmark_runner import run_dev_matrix, run_locked_test
from evaluation.benchmark_3x3.benchmark_3x3.cli import main as cli_main
from evaluation.benchmark_3x3.benchmark_3x3.config import load_benchmark_config
from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import (
    BENCHMARK_GRID,
    select_configuration_from_dev,
)
from evaluation.benchmark_3x3.benchmark_3x3.query_builder import FORBIDDEN_QUERY_COLUMNS


def test_gold_label_isolation_and_locked_test_protection(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg_path = synthetic_workspace["bench_cfg_path"]
    run_id = "iso_run"
    assert cli_main(["prepare", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]) == 0
    assert cli_main(["build-index", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]) == 0

    run_dir = root / "outputs/bench_runs" / run_id
    dev_q = pd.read_csv(run_dir / "dev_queries.csv", dtype=str, keep_default_na=False)
    test_q = pd.read_csv(run_dir / "test_queries.csv", dtype=str, keep_default_na=False)
    assert not any(c in FORBIDDEN_QUERY_COLUMNS for c in dev_q.columns)
    assert not any(c in FORBIDDEN_QUERY_COLUMNS for c in test_q.columns)

    cfg = load_benchmark_config(cfg_path, project_root=root)
    emb = synthetic_workspace["embedder"]
    dev_summary = run_dev_matrix(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)
    assert dev_summary["configurations_run"] == 9
    dev_metrics = pd.read_csv(run_dir / "metrics_dev_all_runs.csv")
    assert len(dev_metrics) == 9
    assert set(dev_metrics["config_id"]) == {c for c, _, _ in BENCHMARK_GRID}

    # Test cannot run before selection
    with pytest.raises(FileNotFoundError):
        run_locked_test(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)

    # Select ONLY from Dev metrics (even if test_gold_labels.csv is temporarily removed!)
    test_gold_path = run_dir / "test_gold_labels.csv"
    test_gold_backup = test_gold_path.read_text(encoding="utf-8-sig")
    test_gold_path.unlink()
    sel = select_configuration_from_dev(run_dir=run_dir, run_id=run_id, requested_config_id="E22")
    assert sel["config_id"] == "E22"
    test_gold_path.write_text(test_gold_backup, encoding="utf-8-sig")

    # Run Locked Test on E22
    test_res = run_locked_test(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)
    assert test_res["access_record"]["selected_configuration_id"] == "E22"
    assert test_res["access_record"]["status"] == "CONSUMED"

    # Re-selecting after Test is consumed MUST fail
    with pytest.raises(RuntimeError, match="CONSUMED|consumed"):
        select_configuration_from_dev(run_dir=run_dir, run_id=run_id, requested_config_id="E11")

    # Changing selected_configuration.json manually to E33 & running Test MUST fail
    sel_file = run_dir / "selected_configuration.json"
    sel_file.write_text(sel_file.read_text(encoding="utf-8").replace('"E22"', '"E33"'), encoding="utf-8")
    with pytest.raises(RuntimeError, match="LOCKED TEST CONTAMINATION BLOCKED"):
        run_locked_test(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)

    # Restoring E22 and passing --reproduce is allowed cleanly
    sel_file.write_text(sel_file.read_text(encoding="utf-8").replace('"E33"', '"E22"'), encoding="utf-8")
    repro = run_locked_test(loaded_cfg=cfg, run_dir=run_dir, reproduce=True, embedder=emb)
    assert repro["access_record"]["is_reproduction_run"] is True
