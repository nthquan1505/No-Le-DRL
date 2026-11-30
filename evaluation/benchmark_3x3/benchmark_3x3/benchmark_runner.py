"""Dev (9-config) and Locked Test (selected-only) execution runners."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig, VARIANT_TO_PROFILE, canonical_json_sha256
from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import BENCHMARK_GRID, GRID_BY_ID
from evaluation.benchmark_3x3.benchmark_3x3.error_analysis import build_error_analysis_rows
from evaluation.benchmark_3x3.benchmark_3x3.integrity import sha256_file
from evaluation.benchmark_3x3.benchmark_3x3.metrics import compute_run_metrics
from evaluation.benchmark_3x3.benchmark_3x3.pipeline_adapter import ProductionPipelineEvalAdapter
from evaluation.benchmark_3x3.benchmark_3x3.query_builder import assert_queries_contain_no_labels
from evaluation.benchmark_3x3.benchmark_3x3.query_embeddings import (
    generate_or_load_partition_query_vectors,
    prepare_all_variant_vectors,
)
from evaluation.benchmark_3x3.benchmark_3x3.sample_index import assert_train_eval_disjointness


def write_benchmark_configurations_json(run_dir: Path, loaded_cfg: LoadedBenchmarkConfig) -> Path:
    """Persist the fixed 3x3 experimental grid and immutable production retrieval parameters."""
    alg_cfg = loaded_cfg.production_config.get("algorithm") or {}
    dec_cfg = loaded_cfg.production_config.get("decision") or {}
    payload = {
        "schema_version": "benchmark-configurations-v1",
        "fixed_algorithm": alg_cfg.get("name"),
        "fixed_algorithm_params": alg_cfg.get("params"),
        "fixed_decision_config": dec_cfg,
        "configurations": [
            {
                "config_id": cid,
                "sample_variant": sv,
                "rubric_variant": rv,
                "sample_profile": VARIANT_TO_PROFILE[sv],
                "rubric_profile": VARIANT_TO_PROFILE[rv],
            }
            for cid, sv, rv in BENCHMARK_GRID
        ],
    }
    out_path = run_dir / "benchmark_configurations.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def _verify_run_disjointness(run_dir: Path) -> None:
    split_df = pd.read_csv(run_dir / "split_manifest.csv", dtype=str, keep_default_na=False)
    train_meta_df = pd.read_parquet(run_dir / "sample_branch_eval" / "sample_metadata_train.parquet")
    assert_train_eval_disjointness(split_df=split_df, indexed_meta_df=train_meta_df)


def _create_adapter(loaded_cfg: LoadedBenchmarkConfig, run_dir: Path) -> ProductionPipelineEvalAdapter:
    return ProductionPipelineEvalAdapter(
        loaded_cfg,
        train_sample_embeddings_path=run_dir / "sample_branch_eval" / "sample_embeddings_train.npy",
        train_sample_metadata_path=run_dir / "sample_branch_eval" / "sample_metadata_train.parquet",
    )


def run_dev_matrix(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_dir: Path,
    embedder: Any = None,
) -> Dict[str, Any]:
    """Execute all 9 configurations on Dev queries ONLY; join dev_gold_labels strictly post-inference."""
    _verify_run_disjointness(run_dir)
    dev_queries_path = run_dir / "dev_queries.csv"
    dev_gold_path = run_dir / "dev_gold_labels.csv"
    dev_queries_df = pd.read_csv(dev_queries_path, dtype=str, keep_default_na=False)
    assert_queries_contain_no_labels(dev_queries_df)

    write_benchmark_configurations_json(run_dir, loaded_cfg)
    adapter = _create_adapter(loaded_cfg, run_dir)

    variants = list(loaded_cfg.raw["query_variants"])
    bm_cfg = loaded_cfg.raw["benchmark"]
    vectors_by_branch = prepare_all_variant_vectors(
        queries_df=dev_queries_df,
        partition="dev",
        variants=variants,
        run_dir=run_dir,
        embedding_config=adapter.embedding_config,
        query_config_hash=loaded_cfg.query_config_hash,
        batch_size=int(bm_cfg.get("embedding_batch_size", 32)),
        device=str(bm_cfg.get("embedding_device", "cpu")),
        l2_tolerance=float(bm_cfg.get("l2_tolerance", 1e-4)),
        embedder=embedder,
    )

    # Pure inference loop over all 9 configs (NO gold labels touched or loaded yet)
    all_pred_frames: List[pd.DataFrame] = []
    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        pred_df = adapter.run_queries(
            config_id=cfg_id,
            sample_variant=s_var,
            rubric_variant=r_var,
            queries_df=dev_queries_df,
            sample_vectors=vectors_by_branch["sample"][s_var],
            rubric_vectors=vectors_by_branch["rubric"][r_var],
        )
        all_pred_frames.append(pred_df)

    combined_preds = pd.concat(all_pred_frames, ignore_index=True)
    preds_out_path = run_dir / "predictions_dev_all_runs.parquet"
    combined_preds.to_parquet(preds_out_path, index=False)

    # Post-inference evaluation against isolated dev_gold_labels.csv
    dev_gold_df = pd.read_csv(dev_gold_path, dtype=str, keep_default_na=False)
    dev_metrics_rows: List[Dict[str, Any]] = []
    per_crit_frames: List[pd.DataFrame] = []
    error_frames: List[pd.DataFrame] = []
    cm_dir = run_dir / "confusion_matrices"
    cm_dir.mkdir(parents=True, exist_ok=True)

    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        sub_preds = combined_preds[combined_preds["config_id"] == cfg_id].reset_index(drop=True)
        summary, per_crit_df, crit_cm, grp_cm, joined = compute_run_metrics(
            predictions_df=sub_preds,
            gold_df=dev_gold_df,
            partition="dev",
        )
        dev_metrics_rows.append(summary)
        per_crit_frames.append(per_crit_df)
        crit_cm.to_csv(cm_dir / f"dev_{cfg_id}_criterion.csv", encoding="utf-8-sig")
        grp_cm.to_csv(cm_dir / f"dev_{cfg_id}_group.csv", encoding="utf-8-sig")
        err_df = build_error_analysis_rows(joined, dev_queries_df, partition="dev")
        if len(err_df):
            error_frames.append(err_df)

    metrics_dev_df = pd.DataFrame(dev_metrics_rows)
    metrics_dev_df.to_csv(run_dir / "metrics_dev_all_runs.csv", index=False, encoding="utf-8-sig")

    per_crit_all = pd.concat(per_crit_frames, ignore_index=True) if per_crit_frames else pd.DataFrame()
    per_crit_all.to_csv(run_dir / "per_criterion_metrics.csv", index=False, encoding="utf-8-sig")

    err_all = pd.concat(error_frames, ignore_index=True) if error_frames else pd.DataFrame()
    err_all.to_csv(run_dir / "error_analysis.csv", index=False, encoding="utf-8-sig")

    return {
        "partition": "dev",
        "configurations_run": len(BENCHMARK_GRID),
        "dev_queries_count": int(len(dev_queries_df)),
        "predictions_path": str(preds_out_path),
        "metrics_path": str(run_dir / "metrics_dev_all_runs.csv"),
    }


def run_locked_test(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_dir: Path,
    reproduce: bool = False,
    embedder: Any = None,
) -> Dict[str, Any]:
    """Run ONLY the Dev-selected configuration on Locked Test with strict access tracking."""
    sel_path = run_dir / "selected_configuration.json"
    if not sel_path.exists():
        raise FileNotFoundError(
            f"Missing {sel_path}. You MUST select a configuration using Dev results (`select-config`) before running Locked Test."
        )
    selected = json.loads(sel_path.read_text(encoding="utf-8"))
    cfg_id = str(selected["config_id"]).strip().upper()
    if cfg_id not in GRID_BY_ID:
        raise ValueError(f"Invalid selected configuration {cfg_id!r} in {sel_path}")
    s_var, r_var = GRID_BY_ID[cfg_id]

    test_log_path = run_dir / "locked_test_access_log.json"
    is_reproduction = False
    if test_log_path.exists():
        prev_log = json.loads(test_log_path.read_text(encoding="utf-8"))
        prev_cfg = str(prev_log.get("selected_configuration_id") or "")
        if prev_cfg != cfg_id:
            raise RuntimeError(
                f"LOCKED TEST CONTAMINATION BLOCKED: Locked Test was already consumed with config "
                f"{prev_cfg!r}, refusing to evaluate different config {cfg_id!r}. A new independent Test dataset is required."
            )
        if not reproduce:
            raise FileExistsError(
                f"Locked Test was already executed for selected config {cfg_id!r}. "
                "Refusing to overwrite silently. Pass `--reproduce` to verify exact reproduction of the same Test run."
            )
        is_reproduction = True

    _verify_run_disjointness(run_dir)
    test_queries_path = run_dir / "test_queries.csv"
    test_gold_path = run_dir / "test_gold_labels.csv"
    test_queries_df = pd.read_csv(test_queries_path, dtype=str, keep_default_na=False)
    assert_queries_contain_no_labels(test_queries_df)

    adapter = _create_adapter(loaded_cfg, run_dir)
    bm_cfg = loaded_cfg.raw["benchmark"]

    s_vecs = generate_or_load_partition_query_vectors(
        queries_df=test_queries_df,
        partition="test",
        branch="sample",
        variant=s_var,
        run_dir=run_dir,
        embedding_config=adapter.embedding_config,
        query_config_hash=loaded_cfg.query_config_hash,
        batch_size=int(bm_cfg.get("embedding_batch_size", 32)),
        device=str(bm_cfg.get("embedding_device", "cpu")),
        l2_tolerance=float(bm_cfg.get("l2_tolerance", 1e-4)),
        embedder=embedder,
    )
    r_vecs = generate_or_load_partition_query_vectors(
        queries_df=test_queries_df,
        partition="test",
        branch="rubric",
        variant=r_var,
        run_dir=run_dir,
        embedding_config=adapter.embedding_config,
        query_config_hash=loaded_cfg.query_config_hash,
        batch_size=int(bm_cfg.get("embedding_batch_size", 32)),
        device=str(bm_cfg.get("embedding_device", "cpu")),
        l2_tolerance=float(bm_cfg.get("l2_tolerance", 1e-4)),
        embedder=embedder,
    )

    # Pure Locked Test inference (test_gold_labels.csv is NOT read during inference)
    test_preds = adapter.run_queries(
        config_id=cfg_id,
        sample_variant=s_var,
        rubric_variant=r_var,
        queries_df=test_queries_df,
        sample_vectors=s_vecs,
        rubric_vectors=r_vecs,
    )
    preds_out_path = run_dir / "predictions_test_selected.parquet"
    test_preds.to_parquet(preds_out_path, index=False)

    # Post-inference evaluation
    test_gold_df = pd.read_csv(test_gold_path, dtype=str, keep_default_na=False)
    summary, per_crit_test, crit_cm, grp_cm, joined = compute_run_metrics(
        predictions_df=test_preds,
        gold_df=test_gold_df,
        partition="test",
    )
    metrics_test_path = run_dir / "metrics_test_selected.csv"
    pd.DataFrame([summary]).to_csv(metrics_test_path, index=False, encoding="utf-8-sig")

    cm_dir = run_dir / "confusion_matrices"
    cm_dir.mkdir(parents=True, exist_ok=True)
    crit_cm.to_csv(cm_dir / f"test_{cfg_id}_criterion.csv", encoding="utf-8-sig")
    grp_cm.to_csv(cm_dir / f"test_{cfg_id}_group.csv", encoding="utf-8-sig")

    # Merge Test rows idempotently into per_criterion_metrics.csv and error_analysis.csv
    per_crit_path = run_dir / "per_criterion_metrics.csv"
    if per_crit_path.exists():
        existing_pc = pd.read_csv(per_crit_path, dtype={"partition": str, "config_id": str, "criterion_ref": str})
        existing_pc = existing_pc[existing_pc["partition"] != "test"]
        pd.concat([existing_pc, per_crit_test], ignore_index=True).to_csv(
            per_crit_path, index=False, encoding="utf-8-sig"
        )
    else:
        per_crit_test.to_csv(per_crit_path, index=False, encoding="utf-8-sig")

    err_test = build_error_analysis_rows(joined, test_queries_df, partition="test")
    err_path = run_dir / "error_analysis.csv"
    if err_path.exists():
        existing_err = pd.read_csv(err_path, dtype=str, keep_default_na=False)
        existing_err = existing_err[existing_err["partition"] != "test"]
        pd.concat([existing_err, err_test], ignore_index=True).to_csv(err_path, index=False, encoding="utf-8-sig")
    else:
        err_test.to_csv(err_path, index=False, encoding="utf-8-sig")

    lock_info = json.loads((run_dir / "split_manifest_lock.json").read_text(encoding="utf-8"))
    access_record = {
        "schema_version": "locked-test-access-log-v1",
        "status": "CONSUMED",
        "is_reproduction_run": is_reproduction,
        "selected_configuration_id": cfg_id,
        "selected_configuration_sha256": selected.get("selection_sha256"),
        "sample_variant": s_var,
        "rubric_variant": r_var,
        "test_queries_sha256": sha256_file(test_queries_path),
        "test_gold_labels_sha256": sha256_file(test_gold_path),
        "split_manifest_sha256": lock_info.get("split_manifest_sha256"),
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "result_artifact_hashes": {
            "predictions_test_selected.parquet": sha256_file(preds_out_path),
            "metrics_test_selected.csv": sha256_file(metrics_test_path),
        },
        "reproducible_signature": canonical_json_sha256(summary),
    }
    test_log_path.write_text(json.dumps(access_record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"summary": summary, "access_record": access_record}
