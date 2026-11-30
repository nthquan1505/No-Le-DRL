"""End-to-end integration smoke test invoking real production pipeline components."""

from __future__ import annotations

import pandas as pd
import pytest

from evaluation.benchmark_3x3.benchmark_3x3.benchmark_runner import run_dev_matrix, run_locked_test
from evaluation.benchmark_3x3.benchmark_3x3.cli import main as cli_main
from evaluation.benchmark_3x3.benchmark_3x3.config import load_benchmark_config
from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import select_configuration_from_dev
from evaluation.benchmark_3x3.benchmark_3x3.integrity import (
    collect_production_baseline_snapshot,
    verify_production_integrity,
    write_json,
)
from evaluation.benchmark_3x3.benchmark_3x3.pipeline_adapter import ProductionPipelineEvalAdapter
from evaluation.benchmark_3x3.benchmark_3x3.report import (
    build_and_write_run_manifest,
    write_benchmark_report_md,
    write_reproduction_instructions_md,
)


def test_full_end_to_end_smoke_with_distinct_query_variants_and_integrity(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg_path = synthetic_workspace["bench_cfg_path"]
    cfg = load_benchmark_config(cfg_path, project_root=root)

    # Capture synthetic baseline snapshot before running
    snap = collect_production_baseline_snapshot(root, config=cfg.raw)
    write_json(root / "outputs/production_baseline_snapshot.json", snap)

    run_id = "smoke_run_001"
    assert cli_main(["prepare", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]) == 0
    assert cli_main(["build-index", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]) == 0

    run_dir = root / "outputs/bench_runs" / run_id
    dev_q = pd.read_csv(run_dir / "dev_queries.csv", dtype=str, keep_default_na=False)
    # Confirm multi-field fixture produces distinct V1, V2, V3 strings
    assert (dev_q["query_text_V1"] != dev_q["query_text_V2"]).all()
    assert (dev_q["query_text_V2"] != dev_q["query_text_V3"]).all()

    emb = synthetic_workspace["embedder"]
    run_dev_matrix(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)
    select_configuration_from_dev(run_dir=run_dir, run_id=run_id, requested_config_id="E23")
    run_locked_test(loaded_cfg=cfg, run_dir=run_dir, embedder=emb)

    # Verify adapter raises ValueError if someone passes a dataframe containing gold labels
    adapter = ProductionPipelineEvalAdapter(
        cfg,
        train_sample_embeddings_path=run_dir / "sample_branch_eval/sample_embeddings_train.npy",
        train_sample_metadata_path=run_dir / "sample_branch_eval/sample_metadata_train.parquet",
    )
    poisoned_q = dev_q.copy()
    poisoned_q["Ma_Muc"] = "1.6"
    with pytest.raises(ValueError, match="Gold-label isolation violation"):
        adapter.run_queries(
            config_id="E11",
            sample_variant="V1",
            rubric_variant="V1",
            queries_df=poisoned_q,
            sample_vectors=[],  # fails before vector check
            rubric_vectors=[],
        )

    assert cli_main(["verify-integrity", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]) == 0
    manifest = build_and_write_run_manifest(loaded_cfg=cfg, run_id=run_id, run_dir=run_dir)
    write_reproduction_instructions_md(loaded_cfg=cfg, run_id=run_id, run_dir=run_dir, manifest=manifest)
    report_path = write_benchmark_report_md(
        loaded_cfg=cfg,
        run_id=run_id,
        run_dir=run_dir,
        manifest=manifest,
        unit_test_summary={"passed": True, "summary": "smoke test passed"},
    )
    report_text = report_path.read_text(encoding="utf-8")
    assert "## H. Final Status" in report_text
    assert "`VALID_ISOLATED_BENCHMARK`" in report_text

    # Re-verify integrity directly
    after = verify_production_integrity(snap, root, check_git_status=False)
    assert after["status"] == "PASS"
