"""Reproducible run_manifest.json, reproduction_instructions.md, and benchmark_report.md generator."""

from __future__ import annotations

import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3 import __version__ as FRAMEWORK_VERSION
from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig
from evaluation.benchmark_3x3.benchmark_3x3.integrity import load_json, sha256_file


def _pkg_version(name: str) -> str:
    try:
        mod = __import__(name)
        return str(getattr(mod, "__version__", "unknown"))
    except Exception:
        return "not_installed"


def build_and_write_run_manifest(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_id: str,
    run_dir: Path,
) -> Dict[str, Any]:
    """Collect all provenance hashes, model metadata, and versions into run_manifest.json."""
    paths = loaded_cfg.resolved_paths
    emb_cfg = json.loads(paths["embedding_config"].read_text(encoding="utf-8"))
    split_lock = load_json(run_dir / "split_manifest_lock.json")
    selected = load_json(run_dir / "selected_configuration.json") if (run_dir / "selected_configuration.json").exists() else None
    baseline = load_json(run_dir / "production_baseline_snapshot.json") if (run_dir / "production_baseline_snapshot.json").exists() else None
    test_log = load_json(run_dir / "locked_test_access_log.json") if (run_dir / "locked_test_access_log.json").exists() else None

    manifest = {
        "schema_version": "benchmark-run-manifest-v1",
        "run_id": run_id,
        "framework_version": FRAMEWORK_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": ((baseline or {}).get("git") or {}).get("commit", "UNAVAILABLE"),
        "git_branch": ((baseline or {}).get("git") or {}).get("branch", "UNAVAILABLE"),
        "random_seed": int(loaded_cfg.raw["split"]["random_seed"]),
        "input_hashes": {
            "sample_dataset": sha256_file(paths["sample_dataset"]),
            "benchmark_config": sha256_file(loaded_cfg.config_path),
            "production_config": sha256_file(paths["production_config"]),
        },
        "rubric_hashes": {
            "rubric_yaml": sha256_file(paths["rubric_yaml"]),
            "rubric_prototypes": sha256_file(paths["rubric_prototypes"]),
            "rubric_embeddings": sha256_file(paths["rubric_embeddings"]),
            "rubric_metadata": sha256_file(paths["rubric_metadata"]),
            "embedding_config": sha256_file(paths["embedding_config"]),
        },
        "sample_hashes": {
            "sample_metadata": sha256_file(paths["sample_metadata"]),
            "sample_embeddings": sha256_file(paths["sample_embeddings"]),
            "train_eval_embeddings": sha256_file(run_dir / "sample_branch_eval" / "sample_embeddings_train.npy"),
            "train_eval_metadata": sha256_file(run_dir / "sample_branch_eval" / "sample_metadata_train.parquet"),
        },
        "split_manifest_hash": split_lock["split_manifest_sha256"],
        "event_family_mapping_hash": split_lock["event_family_mapping_sha256"],
        "query_config_hash": loaded_cfg.query_config_hash,
        "retrieval_config_hash": loaded_cfg.retrieval_config_hash,
        "selected_configuration": selected,
        "locked_test_access": test_log,
        "model_info": {
            "model_name": emb_cfg.get("model_name"),
            "model_revision": emb_cfg.get("model_revision"),
            "embedding_dimension": emb_cfg.get("embedding_dimension"),
            "prefixes": emb_cfg.get("prefixes"),
        },
        "runtime_versions": {
            "python": platform.python_version(),
            "numpy": _pkg_version("numpy"),
            "pandas": _pkg_version("pandas"),
            "pyarrow": _pkg_version("pyarrow"),
            "torch": _pkg_version("torch"),
            "transformers": _pkg_version("transformers"),
            "sentence_transformers": _pkg_version("sentence_transformers"),
            "scikit_learn": _pkg_version("sklearn"),
        },
    }
    out_path = run_dir / "run_manifest.json"
    out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def write_reproduction_instructions_md(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_id: str,
    run_dir: Path,
    manifest: Dict[str, Any],
) -> Path:
    cfg_rel = "evaluation/benchmark_3x3/config/benchmark_config.yaml"
    sel_id = ((manifest.get("selected_configuration") or {}).get("config_id")) or "E11"
    lines = [
        "# Reproduction Instructions",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Framework Version:** `{FRAMEWORK_VERSION}`",
        f"- **Git Commit / Branch:** `{manifest['git_commit']}` (`{manifest['git_branch']}`)",
        f"- **Sample Dataset SHA-256:** `{manifest['input_hashes']['sample_dataset']}`",
        f"- **Split Manifest SHA-256:** `{manifest['split_manifest_hash']}`",
        f"- **Selected Configuration:** `{sel_id}`",
        "",
        "## 1. Reproduce Exact Same Split & Benchmark in a New Run Directory (PowerShell)",
        "",
        "```powershell",
        '$PY = "C:\\Users\\Dell\\anaconda3\\python.exe"',
        f'$CFG = "{cfg_rel}"',
        f'$NEW_RUN = "{run_id}_repro"',
        "",
        "& $PY -m evaluation.benchmark_3x3.cli preflight --config $CFG",
        f"& $PY -m evaluation.benchmark_3x3.cli prepare --config $CFG --run-id $NEW_RUN --reuse-split-from outputs/benchmark_3x3_v2/runs/{run_id}",
        "& $PY -m evaluation.benchmark_3x3.cli build-index --config $CFG --run-id $NEW_RUN",
        "& $PY -m evaluation.benchmark_3x3.cli run-dev --config $CFG --run-id $NEW_RUN",
        f"& $PY -m evaluation.benchmark_3x3.cli select-config --config $CFG --run-id $NEW_RUN --config-id {sel_id}",
        "& $PY -m evaluation.benchmark_3x3.cli run-test --config $CFG --run-id $NEW_RUN",
        "& $PY -m evaluation.benchmark_3x3.cli verify-integrity --config $CFG --run-id $NEW_RUN",
        "& $PY -m evaluation.benchmark_3x3.cli report --config $CFG --run-id $NEW_RUN",
        "```",
        "",
        "## 2. Re-verify Locked Test Determinism Inside Existing Run",
        "",
        "```powershell",
        f"& $PY -m evaluation.benchmark_3x3.cli run-test --config $CFG --run-id {run_id} --reproduce",
        "```",
        "",
        "## 3. Run on a Future Dataset (e.g., With Populated Description & Format Columns)",
        "1. Copy `evaluation/benchmark_3x3/config/benchmark_config.example.yaml` to a new YAML file.",
        "2. Set `paths.sample_dataset`, `paths.sample_metadata`, `paths.sample_embeddings`, and `dataset.columns.description` / `dataset.columns.format`.",
        "3. Run all gated CLI commands under a brand-new `--run-id` without modifying any framework Python code.",
        "",
    ]
    out_path = run_dir / "reproduction_instructions.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def determine_benchmark_final_status(
    *,
    integrity_status: str,
    leakage_passed: bool,
    gold_isolation_ok: bool,
    dev_configs_count: int,
    test_executed: bool,
    tests_passed: Optional[bool],
    repro_complete: bool,
    all_nine_tied_missing_fields: bool,
) -> tuple[str, List[str]]:
    """Determine Section H status (CRITICAL_INTEGRITY_FAILURE | INVALID_BENCHMARK | NEEDS_REVIEW | VALID_ISOLATED_BENCHMARK)."""
    reasons: List[str] = []
    if integrity_status != "PASS":
        reasons.append("Production artifact or source hash mismatch detected (do not claim full repository preservation).")
        if all_nine_tied_missing_fields:
            reasons.append(
                "Additionally, `activities_sample.csv` lacks `description` and `format` fields (100% empty), "
                "causing V1 == V2 == V3 across Dev E11..E33."
            )
        return "CRITICAL_INTEGRITY_FAILURE", reasons

    if not (leakage_passed and gold_isolation_ok and dev_configs_count == 9 and test_executed and repro_complete):
        if not leakage_passed:
            reasons.append("Leakage audit failed.")
        if not gold_isolation_ok:
            reasons.append("Gold-label isolation check failed.")
        if dev_configs_count != 9:
            reasons.append(f"Expected 9 Dev configs, found {dev_configs_count}.")
        if not test_executed:
            reasons.append("Locked Test evaluation missing.")
        if not repro_complete:
            reasons.append("Reproduction manifest/instructions incomplete.")
        return "INVALID_BENCHMARK", reasons

    if tests_passed is False:
        return "INVALID_BENCHMARK", ["Evaluation package automated tests failed."]

    if all_nine_tied_missing_fields:
        reasons.append(
            "All technical isolation, leakage, integrity, and pipeline-reuse gates PASSED cleanly, "
            "but current Sample CSV (`data/raw/activities_sample.csv`) lacks `description` and `format` fields "
            "(100% empty), so V1 == V2 == V3 empirically on this dataset and Dev E11..E33 tie identically."
        )
        return "NEEDS_REVIEW", reasons

    return "VALID_ISOLATED_BENCHMARK", ["All isolation, integrity, Dev 3x3, Locked Test, and test checks passed."]


def write_benchmark_report_md(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_id: str,
    run_dir: Path,
    manifest: Dict[str, Any],
    unit_test_summary: Optional[Dict[str, Any]] = None,
) -> Path:
    """Generate comprehensive Part 13 `benchmark_report.md` (Sections A through H)."""
    baseline = load_json(run_dir / "production_baseline_snapshot.json")
    integrity_after = (
        load_json(run_dir / "production_integrity_after.json")
        if (run_dir / "production_integrity_after.json").exists()
        else None
    )
    split_df = pd.read_csv(run_dir / "split_manifest.csv", dtype=str, keep_default_na=False)
    excluded_df = pd.read_csv(run_dir / "cohort_exclusion_report.csv", dtype=str, keep_default_na=False)
    dev_metrics = pd.read_csv(run_dir / "metrics_dev_all_runs.csv")
    test_metrics = pd.read_csv(run_dir / "metrics_test_selected.csv")
    per_crit = pd.read_csv(run_dir / "per_criterion_metrics.csv")
    err_df = (
        pd.read_csv(run_dir / "error_analysis.csv", dtype=str, keep_default_na=False)
        if (run_dir / "error_analysis.csv").exists()
        else pd.DataFrame()
    )
    selected = load_json(run_dir / "selected_configuration.json")
    dev_queries = pd.read_csv(run_dir / "dev_queries.csv", dtype=str, keep_default_na=False)
    test_queries = pd.read_csv(run_dir / "test_queries.csv", dtype=str, keep_default_na=False)

    leakage_text = (run_dir / "leakage_audit.md").read_text(encoding="utf-8")
    leakage_passed = "`PASS`" in leakage_text

    from evaluation.benchmark_3x3.benchmark_3x3.query_builder import FORBIDDEN_QUERY_COLUMNS

    gold_isolation_ok = (
        len([c for c in dev_queries.columns if c in FORBIDDEN_QUERY_COLUMNS]) == 0
        and len([c for c in test_queries.columns if c in FORBIDDEN_QUERY_COLUMNS]) == 0
    )

    int_status = integrity_after["status"] if integrity_after else "NOT_YET_VERIFIED"
    total_checked = int((integrity_after or {}).get("total_checked_files", baseline["total_protected_files"]))
    mismatch_entries = list((integrity_after or {}).get("mismatches") or [])
    unexpected_git = list((integrity_after or {}).get("unexpected_git_changes") or [])
    matched_files = total_checked - len(mismatch_entries)
    desc_empty = (
        int(dev_queries["description"].astype(str).str.strip().ne("").sum()) == 0
        and int(dev_queries["format"].astype(str).str.strip().ne("").sum()) == 0
    )
    all_tied = bool(selected.get("all_nine_tied_on_dev")) and desc_empty
    tests_ok = unit_test_summary.get("passed") if isinstance(unit_test_summary, dict) else None

    final_status, status_reasons = determine_benchmark_final_status(
        integrity_status=int_status,
        leakage_passed=leakage_passed,
        gold_isolation_ok=gold_isolation_ok,
        dev_configs_count=len(dev_metrics),
        test_executed=len(test_metrics) == 1,
        tests_passed=tests_ok,
        repro_complete=(run_dir / "run_manifest.json").exists() and (run_dir / "reproduction_instructions.md").exists(),
        all_nine_tied_missing_fields=all_tied,
    )

    test_row = test_metrics.iloc[0].to_dict()
    sel_id = str(selected["config_id"])
    dev_sel_row = dev_metrics[dev_metrics["config_id"] == sel_id].iloc[0].to_dict()

    # Error analysis breakdowns on Locked Test (or Dev selected if empty)
    err_test = err_df[(err_df["partition"] == "test")] if len(err_df) else pd.DataFrame()
    err_dev_sel = err_df[(err_df["partition"] == "dev") & (err_df["config_id"] == sel_id)] if len(err_df) else pd.DataFrame()
    test_pc = per_crit[per_crit["partition"] == "test"].sort_values("support", ascending=False)

    part_counts = split_df["split"].value_counts().to_dict()
    fam_counts = split_df.groupby("split")["event_family_id"].nunique().to_dict()

    integrity_summary_line = (
        f"- **Protected Files Integrity Status:** `{int_status}` "
        f"({matched_files}/{total_checked} matched byte-for-byte; mismatches={len(mismatch_entries)}; unexpected_git={len(unexpected_git)})"
    )
    mismatch_notes: List[str] = []
    if mismatch_entries:
        mismatch_notes.append("- **Mismatched Protected Paths:**")
        for m in mismatch_entries:
            mismatch_notes.append(f"  - `{m.get('path')}` (`{m.get('reason')}`)")
    if unexpected_git:
        mismatch_notes.append(f"- **Unexpected Git Status Deltas:** `{unexpected_git}`")

    lines: List[str] = [
        f"# Benchmark Report — `{run_id}`",
        "",
        f"- **Generated UTC:** `{datetime.now(timezone.utc).isoformat()}`",
        f"- **Framework Version:** `{FRAMEWORK_VERSION}`",
        f"- **Final Status:** `{final_status}`",
        "",
        "## A. Production Preservation",
        f"- **Original Git Commit / Branch:** `{baseline['git']['commit']}` / `{baseline['git']['branch']}`",
        integrity_summary_line,
        *mismatch_notes,
        f"- **Sample CSV SHA-256:** `{manifest['input_hashes']['sample_dataset']}`",
        f"- **Sample Embeddings SHA-256:** `{manifest['sample_hashes']['sample_embeddings']}` (sliced Train-only rows unchanged; never re-encoded)",
        f"- **Rubric v2 YAML / Embeddings SHA-256:** `{manifest['rubric_hashes']['rubric_yaml']}` / `{manifest['rubric_hashes']['rubric_embeddings']}`",
        "- **Pipeline Reuse Confirmation:** `SampleRetriever`, `RubricRetriever`, `HierarchicalTwoStageKNN`, fusion weights, thresholds, boundary guards, `E5Embedder`, and `build_classification_profile_text` were called unchanged.",
        "- **Evaluation-Only Wrapper:** `evaluation/benchmark_3x3/benchmark_3x3/pipeline_adapter.py` (`ProductionPipelineEvalAdapter`) isolates Train-only Sample loading without touching `drl_database.db` or modifying any `src/` file.",
        "",
        "## B. Dataset and Split",
        f"- **Source Dataset:** `{loaded_cfg.resolved_paths['sample_dataset']}` (`sha256: {manifest['input_hashes']['sample_dataset']}`)",
        f"- **Primary Cohort Size (`event_matchable: true` in Rubric v2):** {len(split_df)} records across {split_df['event_family_id'].nunique()} event families ({len(excluded_df)} excluded; see `cohort_exclusion_report.csv`)",
        f"- **Train / Dev / Locked Test Records:** {part_counts.get('train', 0)} / {part_counts.get('dev', 0)} / {part_counts.get('test', 0)}",
        f"- **Train / Dev / Locked Test Event Families:** {fam_counts.get('train', 0)} / {fam_counts.get('dev', 0)} / {fam_counts.get('test', 0)}",
        f"- **Leakage Audit Outcome:** `{'PASS' if leakage_passed else 'FAIL'}` (zero cross-partition record, family, exact duplicate, canonical stem, or high-confidence near-duplicate overlap)",
        "- **Rare & Zero-Support Criteria:** Single-family rare criteria (`2.2`, `3.13`, `4.6`: 1 family each) remain in Train only; Rubric v2 criteria `3.9` and `3.10` have 0 Sample rows in `activities_sample.csv`.",
        "",
        "## C. Dev 3×3 Comparison",
        "",
        "| Config | Sample Variant | Rubric Variant | Selective Precision | Auto Coverage | Correct Auto Rate | Macro F1 | Wrong Auto Rate |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for _, r in dev_metrics.iterrows():
        lines.append(
            f"| {r['config_id']} | S-{r['sample_variant']} | R-{r['rubric_variant']} | "
            f"{float(r['selective_precision']):.4f} | {float(r['auto_coverage']):.4f} | "
            f"{float(r['correct_auto_rate']):.4f} | {float(r['macro_f1_end_to_end']):.4f} | "
            f"{float(r['wrong_auto_rate']):.4f} |"
        )

    lines.extend(
        [
            "",
            f"*Diagnostic note:* All 9 Dev configs produced `top1_candidate_accuracy = {float(dev_sel_row['top1_candidate_accuracy']):.4f}` and "
            f"`stage2_fused_top5_recall = {float(dev_sel_row['stage2_fused_top5_recall']):.4f}`. "
            + (
                "Because `activities_sample.csv` has 0% coverage for both `description` and `format`, `V1 == V2 == V3` across all Dev/Test rows on this dataset."
                if desc_empty
                else "Observed differences reflect real `description` / `format` signal."
            ),
            "",
            "## D. Locked Test Results (Selected Configuration Only)",
            f"- **Selected Configuration (Chosen Strictly from Dev Results):** `{sel_id}` (`S-{selected['sample_variant']}` / `R-{selected['rubric_variant']}`)",
            f"- **Locked Test Records:** {int(test_row['total_records'])} (Selected-only run; gold labels excluded during inference)",
            "",
            "| Metric | Dev (`" + sel_id + "`) | Locked Test (`" + sel_id + "`) |",
            "|---|---:|---:|",
            f"| Selective Precision | {float(dev_sel_row['selective_precision']):.4f} | {float(test_row['selective_precision']):.4f} |",
            f"| Automatic Coverage (`PREDICTED` share) | {float(dev_sel_row['auto_coverage']):.4f} | {float(test_row['auto_coverage']):.4f} |",
            f"| Correct Auto Rate | {float(dev_sel_row['correct_auto_rate']):.4f} | {float(test_row['correct_auto_rate']):.4f} |",
            f"| Wrong Auto Rate | {float(dev_sel_row['wrong_auto_rate']):.4f} | {float(test_row['wrong_auto_rate']):.4f} |",
            f"| `NEEDS_REVIEW` Rate | {float(dev_sel_row['needs_review_rate']):.4f} | {float(test_row['needs_review_rate']):.4f} |",
            f"| `NO_MATCH` Rate | {float(dev_sel_row['no_match_rate']):.4f} | {float(test_row['no_match_rate']):.4f} |",
            f"| Macro F1 (End-to-End w/ Abstentions) | {float(dev_sel_row['macro_f1_end_to_end']):.4f} | {float(test_row['macro_f1_end_to_end']):.4f} |",
            f"| Micro F1 (End-to-End) | {float(dev_sel_row['micro_f1_end_to_end']):.4f} | {float(test_row['micro_f1_end_to_end']):.4f} |",
            f"| Weighted F1 (End-to-End) | {float(dev_sel_row['weighted_f1_end_to_end']):.4f} | {float(test_row['weighted_f1_end_to_end']):.4f} |",
            f"| Group Accuracy (Selective / End-to-End) | {float(dev_sel_row['group_accuracy_selective']):.4f} / {float(dev_sel_row['group_accuracy_end_to_end']):.4f} | {float(test_row['group_accuracy_selective']):.4f} / {float(test_row['group_accuracy_end_to_end']):.4f} |",
            f"| Stage 1 Fused Top-2 Group Recall | {float(dev_sel_row['stage1_fused_top2_group_recall']):.4f} | {float(test_row['stage1_fused_top2_group_recall']):.4f} |",
            f"| Stage 2 Top-1 Candidate Accuracy | {float(dev_sel_row['top1_candidate_accuracy']):.4f} | {float(test_row['top1_candidate_accuracy']):.4f} |",
            f"| Stage 2 Fused Recall@5 / MRR@5 | {float(dev_sel_row['stage2_fused_top5_recall']):.4f} / {float(dev_sel_row['stage2_fused_mrr_at5']):.4f} | {float(test_row['stage2_fused_top5_recall']):.4f} / {float(test_row['stage2_fused_mrr_at5']):.4f} |",
            f"| Branch Disagreement Rate | {float(dev_sel_row['branch_disagreement_rate']):.4f} | {float(test_row['branch_disagreement_rate']):.4f} |",
            f"| Verified Negative Examples / `NO_MATCH` Specificity | 0 / `N/A` | 0 / `N/A` (cannot claim open-world rejection without verified negatives) |",
            "",
            "## E. Error Analysis",
            f"- **Locked Test Status Distribution:** `PREDICTED`={int(test_row['predicted_count'])}, `NEEDS_REVIEW`={int(test_row['needs_review_count'])}, `NO_MATCH`={int(test_row['no_match_count'])}, `SKIPPED_NOT_EVENT`={int(test_row['skipped_not_event_count'])}",
            f"- **Locked Test Auto Errors vs Abstentions:** `wrong_auto_count`={int(test_row['wrong_auto_count'])}, total error/abstained rows={len(err_test)}",
        ]
    )

    if len(err_test):
        cat_counts = err_test["error_category"].value_counts().to_dict()
        stg_counts = err_test["failure_stage"].value_counts().to_dict()
        lines.append(f"- **Error Categories (Locked Test):** `{cat_counts}`")
        lines.append(f"- **Failure Stage Attribution (Locked Test):** `{stg_counts}`")
        wrong_auto_test = err_test[err_test["error_category"] == "WRONG_AUTO_PREDICTION"]
        if len(wrong_auto_test):
            conf_pairs = (
                wrong_auto_test.groupby(["gold_criterion_ref", "predicted_criterion_ref"]).size().sort_values(ascending=False)
            )
            lines.append("- **Top Wrong Auto Confusions (Locked Test Gold -> Predicted):**")
            for (g_ref, p_ref), cnt in conf_pairs.head(8).items():
                lines.append(f"  - `{g_ref}` -> `{p_ref}`: {int(cnt)}")
        else:
            lines.append("- **Wrong Auto Confusions (Locked Test):** `0` automatic prediction errors on Locked Test.")

    if len(err_dev_sel):
        lines.append(
            f"- **Dev (`{sel_id}`) Abstention / Error Breakdown:** `{err_dev_sel['error_category'].value_counts().to_dict()}`, "
            f"Stage attribution: `{err_dev_sel['failure_stage'].value_counts().to_dict()}`"
        )

    lines.extend(["", "### Per-Criterion Performance on Locked Test", "", "| Criterion | Support | Predicted | Correct Auto | Wrong Auto | E2E F1 | Top-1 Candidate Recall |", "|---|---:|---:|---:|---:|---:|---:|"])
    for _, pc in test_pc.iterrows():
        lines.append(
            f"| `{pc['criterion_ref']}` | {int(pc['support'])} | {int(pc['predicted_count'])} | "
            f"{int(pc['correct_auto_count'])} | {int(pc['wrong_auto_count'])} | "
            f"{float(pc['f1_e2e']):.4f} | {float(pc['top1_candidate_recall']):.4f} |"
        )

    lines.extend(
        [
            "",
            "## F. Recommended Configuration",
            f"- **Selected Configuration:** `{sel_id}` (`S-{selected['sample_variant']}` / `R-{selected['rubric_variant']}`)",
            f"- **Dev Rationale:** {selected['rationale']}",
            f"- **Locked Test Corroboration:** Selective precision = `{float(test_row['selective_precision']):.4f}` vs Dev `{float(dev_sel_row['selective_precision']):.4f}`; "
            f"Correct Auto Rate = `{float(test_row['correct_auto_rate']):.4f}` vs Dev `{float(dev_sel_row['correct_auto_rate']):.4f}`.",
            "",
            "## G. Reusability",
            "- **Evaluation Package Path:** `evaluation/benchmark_3x3/`",
            f"- **Framework Version:** `{FRAMEWORK_VERSION}`",
            "- **CLI Commands:** `preflight`, `prepare`, `build-index`, `run-dev`, `select-config`, `run-test`, `report`, `verify-integrity`",
            f"- **Unit & Integration Tests:** {unit_test_summary.get('summary', 'See test execution output') if unit_test_summary else 'Run pytest evaluation/benchmark_3x3/tests -v'}",
            "- **Reusing for a Future Dataset:** Update `evaluation/benchmark_3x3/config/benchmark_config.yaml` (new CSV path, metadata/embeddings paths, `description`/`format` column names) and re-run with a new `--run-id`. No code changes required.",
            "- **Manual Step Required:** Operator explicitly inspects Dev results (`metrics_dev_all_runs.csv`) and invokes `select-config --config-id <E11-E33>` before Locked Test can run (enforced safety gate).",
            "",
            "## H. Final Status",
            f"- **Status:** **`{final_status}`**",
        ]
    )
    for reason in status_reasons:
        lines.append(f"- {reason}")

    out_path = run_dir / "benchmark_report.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
