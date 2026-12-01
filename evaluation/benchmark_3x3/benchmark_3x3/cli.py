"""Command-line interface enforcing gated execution stages for the 3x3 benchmark."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.artifact_inventory import (
    write_artifact_inventory_md,
    write_pipeline_reuse_inventory,
)
from evaluation.benchmark_3x3.benchmark_3x3.benchmark_runner import run_dev_matrix, run_locked_test
from evaluation.benchmark_3x3.benchmark_3x3.cohort import (
    build_primary_cohort,
    load_rubric_v2_criteria_map,
    write_cohort_exclusion_report,
)
from evaluation.benchmark_3x3.benchmark_3x3.config import (
    LoadedBenchmarkConfig,
    get_run_dir,
    get_shadow_run_dir,
    load_benchmark_config,
    resolve_shadow_database_path,
)
from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import select_configuration_from_dev
from evaluation.benchmark_3x3.benchmark_3x3.data_loader import load_sample_dataset
from evaluation.benchmark_3x3.benchmark_3x3.event_family import (
    build_event_families,
    write_event_family_mapping,
)
from evaluation.benchmark_3x3.benchmark_3x3.integrity import (
    collect_production_baseline_snapshot,
    load_json,
    sha256_file,
    verify_production_integrity,
    write_json,
)
from evaluation.benchmark_3x3.benchmark_3x3.leakage_audit import run_leakage_audit, write_leakage_audit_md
from evaluation.benchmark_3x3.benchmark_3x3.preflight import run_preflight
from evaluation.benchmark_3x3.benchmark_3x3.query_builder import (
    write_partition_query_and_gold_files,
    write_query_representation_audit_md,
)
from evaluation.benchmark_3x3.benchmark_3x3.report import (
    build_and_write_run_manifest,
    write_benchmark_report_md,
    write_reproduction_instructions_md,
)
from evaluation.benchmark_3x3.benchmark_3x3.sample_index import build_train_only_sample_index
from evaluation.benchmark_3x3.benchmark_3x3.splitting import (
    create_grouped_stratified_split,
    freeze_split_manifest,
    load_and_verify_frozen_split,
    write_split_manifest,
    write_split_summary_md,
)
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_analysis import run_shadow_analyses
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_report import (
    build_and_write_shadow_run_manifest,
    write_shadow_evaluation_report,
    write_shadow_reproduction_instructions,
)
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_runner import (
    audit_production_config_against_part7,
    build_shadow_queries_and_completeness,
    run_shadow_3x3_matrix,
    write_sample_and_rubric_inventories,
)
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_snapshot import (
    audit_database_schema,
    create_frozen_sqlite_snapshot,
    extract_database_query_cohort,
)


def _default_config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "benchmark_config.yaml"


def _ensure_baseline_and_inventory(loaded_cfg: LoadedBenchmarkConfig, run_dir: Optional[Path] = None) -> Dict[str, Any]:
    paths = loaded_cfg.resolved_paths
    snap_path = paths.get("baseline_snapshot_path") or (paths["output_root"].parent / "production_baseline_snapshot.json")
    inv_path = paths.get("pipeline_inventory_path") or (paths["output_root"].parent / "pipeline_reuse_inventory.md")

    if not snap_path.exists():
        snapshot = collect_production_baseline_snapshot(loaded_cfg.project_root, config=loaded_cfg.raw)
        write_json(snap_path, snapshot)
    else:
        snapshot = load_json(snap_path)

    if not inv_path.exists():
        write_pipeline_reuse_inventory(inv_path)

    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snap_path, run_dir / "production_baseline_snapshot.json")
        shutil.copy2(inv_path, run_dir / "pipeline_reuse_inventory.md")

    return snapshot


def cmd_preflight(loaded_cfg: LoadedBenchmarkConfig) -> int:
    res = run_preflight(loaded_cfg, verify_snapshot=bool(loaded_cfg.raw["integrity"].get("verify_production_hashes", True)))
    print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    return 0 if res.passed else 2


def cmd_prepare(
    loaded_cfg: LoadedBenchmarkConfig,
    *,
    run_id: str,
    reuse_split_from: Optional[str] = None,
) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    if run_dir.exists() and any(run_dir.iterdir()):
        print(
            f"ERROR: Run directory already exists and is non-empty: {run_dir}. "
            "Refusing to silently overwrite or regenerate an existing run.",
            file=sys.stderr,
        )
        return 3

    pref = run_preflight(loaded_cfg, verify_snapshot=bool(loaded_cfg.raw["integrity"].get("verify_production_hashes", True)))
    if not pref.passed:
        print(json.dumps(pref.to_dict(), indent=2, ensure_ascii=False), file=sys.stderr)
        return 2

    run_dir.mkdir(parents=True, exist_ok=True)
    _ensure_baseline_and_inventory(loaded_cfg, run_dir=run_dir)

    paths = loaded_cfg.resolved_paths
    cols_cfg = loaded_cfg.raw["dataset"]["columns"]

    # Load dataset with dtype=str and build primary Rubric v2 cohort
    sample_df = load_sample_dataset(loaded_cfg)
    cohort_res = build_primary_cohort(sample_df, paths["rubric_yaml"])
    write_cohort_exclusion_report(cohort_res.excluded_df, run_dir / "cohort_exclusion_report.csv")

    # Artifact inventory for this run
    sample_emb = np.load(paths["sample_embeddings"], mmap_mode="r")
    sample_meta = pd.read_parquet(paths["sample_metadata"])
    rubric_emb = np.load(paths["rubric_embeddings"], mmap_mode="r")
    emb_cfg = json.loads(paths["embedding_config"].read_text(encoding="utf-8"))
    proto_count = sum(
        1 for line in paths["rubric_prototypes"].read_text(encoding="utf-8").splitlines() if line.strip()
    )
    criteria_map = load_rubric_v2_criteria_map(paths["rubric_yaml"])
    matched_chk = next(c for c in pref.checks if c["name"] == "sample_csv_to_embedding_alignment")

    n_all = max(1, len(sample_df))
    write_artifact_inventory_md(
        run_dir / "artifact_inventory.md",
        dataset_stats={
            "path": str(paths["sample_dataset"]),
            "sha256": sha256_file(paths["sample_dataset"]),
            "row_count": len(sample_df),
            "columns": list(pd.read_csv(paths["sample_dataset"], nrows=0, dtype=str).columns),
            "col_record_id": cols_cfg["record_id"],
            "col_title": cols_cfg["title"],
            "col_description": cols_cfg.get("description"),
            "col_format": cols_cfg.get("format"),
            "col_label": cols_cfg["label"],
            "title_fill_rate": float(sample_df["title"].str.strip().ne("").sum()) / n_all,
            "description_fill_rate": float(sample_df["description"].str.strip().ne("").sum()) / n_all,
            "format_fill_rate": float(sample_df["format"].str.strip().ne("").sum()) / n_all,
            "unique_labels_count": int(sample_df["Ma_Muc"].nunique()),
        },
        sample_stats={
            "embeddings_path": str(paths["sample_embeddings"]),
            "embeddings_sha256": sha256_file(paths["sample_embeddings"]),
            "metadata_path": str(paths["sample_metadata"]),
            "metadata_sha256": sha256_file(paths["sample_metadata"]),
            "shape": list(sample_emb.shape),
            "row_count": len(sample_meta),
            "dtype": str(sample_emb.dtype),
            "dimension": int(sample_emb.shape[1]),
            "l2_max_abs_error": float(np.max(np.abs(np.linalg.norm(sample_emb, axis=1) - 1.0))),
            "model_name": emb_cfg.get("model_name"),
            "model_revision": emb_cfg.get("model_revision"),
            "query_prefix": (emb_cfg.get("prefixes") or {}).get("query", "query: "),
            "corpus_prefix": (emb_cfg.get("prefixes") or {}).get("passage", "passage: "),
        },
        rubric_stats={
            "yaml_path": str(paths["rubric_yaml"]),
            "yaml_sha256": sha256_file(paths["rubric_yaml"]),
            "prototypes_path": str(paths["rubric_prototypes"]),
            "prototypes_sha256": sha256_file(paths["rubric_prototypes"]),
            "prototype_count": proto_count,
            "embeddings_path": str(paths["rubric_embeddings"]),
            "embeddings_sha256": sha256_file(paths["rubric_embeddings"]),
            "shape": list(rubric_emb.shape),
            "dtype": str(rubric_emb.dtype),
            "metadata_path": str(paths["rubric_metadata"]),
            "metadata_sha256": sha256_file(paths["rubric_metadata"]),
            "l2_max_abs_error": float(np.max(np.abs(np.linalg.norm(rubric_emb, axis=1) - 1.0))),
            "total_criteria": len(criteria_map),
            "event_matchable_true": len(cohort_res.event_matchable_refs),
            "event_matchable_false": sum(1 for v in criteria_map.values() if v.get("event_matchable") is False),
            "event_matchable_null": sum(1 for v in criteria_map.values() if v.get("event_matchable") is None),
            "null_refs": sorted(k for k, v in criteria_map.items() if v.get("event_matchable") is None),
        },
        alignment_stats={
            "matched_count": len(sample_meta) if matched_chk["passed"] else 0,
            "title_mismatches": 0 if matched_chk["passed"] else -1,
            "label_mismatches": 0 if matched_chk["passed"] else -1,
        },
    )

    # Event-family grouping
    ef_cfg = loaded_cfg.raw.get("event_family") or {}
    family_df = build_event_families(
        cohort_res.primary_df,
        fuzzy_high_threshold=float(ef_cfg.get("fuzzy_high_threshold", 0.88)),
        fuzzy_jaccard_threshold=float(ef_cfg.get("fuzzy_jaccard_threshold", 0.75)),
        fuzzy_review_threshold=float(ef_cfg.get("fuzzy_review_threshold", 0.82)),
        min_stem_chars=int(ef_cfg.get("min_stem_chars", 6)),
        min_stem_tokens=int(ef_cfg.get("min_stem_tokens", 2)),
    )
    fam_path = write_event_family_mapping(family_df, run_dir / "event_family_mapping.csv")

    split_cfg = loaded_cfg.raw["split"]
    frozen_src = reuse_split_from or split_cfg.get("reuse_frozen_split_from")
    if frozen_src:
        frozen_dir = Path(frozen_src)
        if not frozen_dir.is_absolute():
            frozen_dir = (loaded_cfg.project_root / frozen_dir).resolve()
        split_df, _ = load_and_verify_frozen_split(
            frozen_run_dir=frozen_dir,
            sample_dataset_path=paths["sample_dataset"],
            current_family_mapping_path=fam_path,
        )
    else:
        split_df = create_grouped_stratified_split(
            family_df,
            train_ratio=float(split_cfg["train_ratio"]),
            dev_ratio=float(split_cfg["dev_ratio"]),
            test_ratio=float(split_cfg["test_ratio"]),
            random_seed=int(split_cfg["random_seed"]),
            group_column=str(split_cfg.get("group_column", "event_family_id")),
            stratify_column=str(split_cfg.get("stratify_column", "Ma_Muc")),
        )

    split_manifest_path = write_split_manifest(split_df, run_dir / "split_manifest.csv")
    write_split_summary_md(
        run_dir / "split_summary.md",
        split_df=split_df,
        excluded_df=cohort_res.excluded_df,
        event_matchable_refs=cohort_res.event_matchable_refs,
        zero_support_refs=cohort_res.zero_support_matchable_refs,
        random_seed=int(split_cfg["random_seed"]),
    )

    leakage = run_leakage_audit(
        split_df,
        sample_embeddings=sample_emb,
        sample_metadata=sample_meta,
    )
    write_leakage_audit_md(leakage, run_dir / "leakage_audit.md")
    if not leakage.passed:
        print("ERROR: Leakage audit FAILED. Split was NOT frozen.", file=sys.stderr)
        return 4

    freeze_split_manifest(
        run_dir=run_dir,
        sample_dataset_path=paths["sample_dataset"],
        event_family_mapping_path=fam_path,
        split_manifest_path=split_manifest_path,
        split_df=split_df,
        random_seed=int(split_cfg["random_seed"]),
    )

    # Build strictly gold-label-free query CSVs + isolated gold CSVs for Dev & Test
    q_audit = write_partition_query_and_gold_files(split_df=split_df, run_dir=run_dir)
    dev_q_df = pd.read_csv(run_dir / "dev_queries.csv", dtype=str, keep_default_na=False)
    write_query_representation_audit_md(
        run_dir / "query_representation_audit.md",
        audit_stats=q_audit,
        dev_queries_df=dev_q_df,
    )

    print(
        json.dumps(
            {
                "stage": "prepare",
                "run_id": run_id,
                "run_dir": str(run_dir),
                "primary_cohort_records": len(split_df),
                "excluded_records": len(cohort_res.excluded_df),
                "distinct_event_families": int(split_df["event_family_id"].nunique()),
                "split_counts": split_df["split"].value_counts().to_dict(),
                "leakage_audit_passed": leakage.passed,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_build_index(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    split_path = run_dir / "split_manifest.csv"
    lock_path = run_dir / "split_manifest_lock.json"
    if not split_path.exists() or not lock_path.exists():
        print("ERROR: Run `prepare` before `build-index`.", file=sys.stderr)
        return 2

    split_df = pd.read_csv(split_path, dtype=str, keep_default_na=False)
    manifest = build_train_only_sample_index(
        split_df=split_df,
        prod_sample_embeddings_path=loaded_cfg.resolved_paths["sample_embeddings"],
        prod_sample_metadata_path=loaded_cfg.resolved_paths["sample_metadata"],
        run_dir=run_dir,
        l2_tolerance=float(loaded_cfg.raw["benchmark"].get("l2_tolerance", 1e-4)),
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


def cmd_run_dev(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    summary = run_dev_matrix(loaded_cfg=loaded_cfg, run_dir=run_dir)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def cmd_select_config(
    loaded_cfg: LoadedBenchmarkConfig,
    *,
    run_id: str,
    config_id: Optional[str],
    rationale: Optional[str],
) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    payload = select_configuration_from_dev(
        run_dir=run_dir,
        run_id=run_id,
        requested_config_id=config_id,
        rationale=rationale,
    )
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_run_test(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str, reproduce: bool) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    result = run_locked_test(loaded_cfg=loaded_cfg, run_dir=run_dir, reproduce=reproduce)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_verify_integrity(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    snap_path = run_dir / "production_baseline_snapshot.json"
    if not snap_path.exists():
        snap_path = loaded_cfg.resolved_paths.get("baseline_snapshot_path") or (
            loaded_cfg.resolved_paths["output_root"].parent / "production_baseline_snapshot.json"
        )
    baseline = load_json(snap_path)
    result = verify_production_integrity(baseline, loaded_cfg.project_root)
    write_json(run_dir / "production_integrity_after.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "verified_files"}, indent=2, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 5


def cmd_report(
    loaded_cfg: LoadedBenchmarkConfig,
    *,
    run_id: str,
    unit_tests_passed: Optional[bool] = None,
    unit_test_summary_text: Optional[str] = None,
) -> int:
    run_dir = get_run_dir(loaded_cfg, run_id)
    if not (run_dir / "production_integrity_after.json").exists():
        cmd_verify_integrity(loaded_cfg, run_id=run_id)
    manifest = build_and_write_run_manifest(loaded_cfg=loaded_cfg, run_id=run_id, run_dir=run_dir)
    write_reproduction_instructions_md(loaded_cfg=loaded_cfg, run_id=run_id, run_dir=run_dir, manifest=manifest)
    unit_summary = None
    if unit_tests_passed is not None or unit_test_summary_text:
        unit_summary = {"passed": unit_tests_passed, "summary": unit_test_summary_text or ""}
    report_path = write_benchmark_report_md(
        loaded_cfg=loaded_cfg,
        run_id=run_id,
        run_dir=run_dir,
        manifest=manifest,
        unit_test_summary=unit_summary,
    )
    print(json.dumps({"run_manifest": str(run_dir / "run_manifest.json"), "benchmark_report": str(report_path)}, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Shadow-DB Mode (Unlabeled 3x3 Evaluation on Frozen Scraped Database Snapshot)
# ---------------------------------------------------------------------------
def cmd_shadow_preflight(loaded_cfg: LoadedBenchmarkConfig) -> int:
    res = run_preflight(loaded_cfg, verify_snapshot=False)
    db_path = resolve_shadow_database_path(loaded_cfg)
    wal_exists = Path(str(db_path) + "-wal").is_file()
    res.add(
        "shadow_source_database_exists",
        db_path.is_file(),
        f"path={db_path}, wal_present={wal_exists}",
    )
    part7 = audit_production_config_against_part7(loaded_cfg.production_config)
    res.add(
        "production_config_verified_for_shadow",
        True,
        f"matches_part7_expected={part7['all_expected_settings_match']}, discrepancies={part7['discrepancies']}",
    )
    print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    return 0 if res.passed else 2


def cmd_shadow_snapshot(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_shadow_run_dir(loaded_cfg, run_id)
    if run_dir.exists() and any(run_dir.iterdir()):
        print(
            f"ERROR: Shadow run directory already exists and is non-empty: {run_dir}. "
            "Refusing to overwrite an existing shadow evaluation run.",
            file=sys.stderr,
        )
        return 3

    pref = run_preflight(loaded_cfg, verify_snapshot=False)
    db_path = resolve_shadow_database_path(loaded_cfg)
    if not pref.passed or not db_path.is_file():
        print("ERROR: Shadow preflight failed before snapshot.", file=sys.stderr)
        return 2

    run_dir.mkdir(parents=True, exist_ok=True)
    # Record production baseline snapshot BEFORE copying or reading any evaluation data
    baseline = collect_production_baseline_snapshot(loaded_cfg.project_root, config=loaded_cfg.raw)
    write_json(run_dir / "production_baseline_snapshot.json", baseline)

    snap_manifest = create_frozen_sqlite_snapshot(source_db_path=db_path, run_dir=run_dir)
    print(
        json.dumps(
            {
                "stage": "shadow-db snapshot",
                "run_id": run_id,
                "run_dir": str(run_dir),
                "protected_files_recorded": baseline["total_protected_files"],
                "frozen_snapshot_sha256": snap_manifest["frozen_snapshot_sha256"],
                "table_row_counts": snap_manifest["table_row_counts"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_shadow_prepare(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_shadow_run_dir(loaded_cfg, run_id)
    snap_manifest_path = run_dir / "database_snapshot_manifest.json"
    if not snap_manifest_path.exists():
        print("ERROR: Run `shadow-db snapshot` before `shadow-db prepare`.", file=sys.stderr)
        return 2

    snap_manifest = load_json(snap_manifest_path)
    frozen_db = Path(snap_manifest["frozen_snapshot_path"])
    if not frozen_db.is_file():
        print(f"ERROR: Frozen DB snapshot missing: {frozen_db}", file=sys.stderr)
        return 2

    schema_summary = audit_database_schema(
        frozen_db_path=frozen_db,
        run_dir=run_dir,
        snapshot_manifest=snap_manifest,
    )
    sh_cfg = loaded_cfg.raw.get("shadow_db") or {}
    all_df, eligible_df = extract_database_query_cohort(
        frozen_db_path=frozen_db,
        run_dir=run_dir,
        exclude_cancelled=bool(sh_cfg.get("exclude_cancelled", True)),
    )
    inv_info = write_sample_and_rubric_inventories(loaded_cfg=loaded_cfg, run_dir=run_dir)
    _, completeness = build_shadow_queries_and_completeness(
        eligible_cohort_df=eligible_df,
        run_dir=run_dir,
    )
    print(
        json.dumps(
            {
                "stage": "shadow-db prepare",
                "run_id": run_id,
                "total_events_inspected": len(all_df),
                "eligible_queries": len(eligible_df),
                "completeness": completeness,
                "sample_shape": inv_info["sample"]["shape"],
                "rubric_shape": inv_info["rubric"]["shape"],
                "schema_summary": schema_summary,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_shadow_run_all(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str, embedder: Any = None) -> int:
    run_dir = get_shadow_run_dir(loaded_cfg, run_id)
    if not (run_dir / "query_representation_manifest.csv").exists():
        print("ERROR: Run `shadow-db prepare` before `shadow-db run-all`.", file=sys.stderr)
        return 2

    run_summary = run_shadow_3x3_matrix(loaded_cfg=loaded_cfg, run_dir=run_dir, embedder=embedder)
    analysis_summary = run_shadow_analyses(
        run_dir=run_dir,
        sample_metadata_path=loaded_cfg.resolved_paths["sample_metadata"],
    )
    print(
        json.dumps(
            {
                "stage": "shadow-db run-all",
                "run_id": run_id,
                "run_summary": run_summary,
                "analysis_summary": {
                    "shadow_metrics_rows": analysis_summary["shadow_metrics_rows"],
                    "human_review_candidates_count": analysis_summary["human_review_candidates_count"],
                },
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_shadow_verify_integrity(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_shadow_run_dir(loaded_cfg, run_id)
    snap_path = run_dir / "production_baseline_snapshot.json"
    if not snap_path.exists():
        print(f"ERROR: Missing {snap_path}. Run `shadow-db snapshot` first.", file=sys.stderr)
        return 2
    baseline = load_json(snap_path)
    result = verify_production_integrity(baseline, loaded_cfg.project_root)
    write_json(run_dir / "production_integrity_after.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "verified_files"}, indent=2, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 5


def cmd_shadow_report(loaded_cfg: LoadedBenchmarkConfig, *, run_id: str) -> int:
    run_dir = get_shadow_run_dir(loaded_cfg, run_id)
    if not (run_dir / "production_integrity_after.json").exists():
        cmd_shadow_verify_integrity(loaded_cfg, run_id=run_id)
    manifest = build_and_write_shadow_run_manifest(loaded_cfg=loaded_cfg, run_id=run_id, run_dir=run_dir)
    write_shadow_reproduction_instructions(run_id=run_id, run_dir=run_dir, manifest=manifest)
    report_path = write_shadow_evaluation_report(
        loaded_cfg=loaded_cfg,
        run_id=run_id,
        run_dir=run_dir,
        manifest=manifest,
    )
    print(
        json.dumps(
            {"run_manifest": str(run_dir / "run_manifest.json"), "shadow_evaluation_report": str(report_path)},
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Isolated 3x3 Benchmark CLI for HCMUS DRL Classification")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight", help="Stage A: Validate inputs, schemas, and production baseline")
    p_pre.add_argument("--config", type=Path, default=_default_config_path())
    p_pre.add_argument("--project-root", type=Path, default=None)

    p_prep = sub.add_parser("prepare", help="Stage B: Cohort, event families, grouped split, leakage audit, queries")
    p_prep.add_argument("--config", type=Path, default=_default_config_path())
    p_prep.add_argument("--run-id", required=True)
    p_prep.add_argument("--reuse-split-from", default=None)
    p_prep.add_argument("--project-root", type=Path, default=None)

    p_idx = sub.add_parser("build-index", help="Stage C: Build isolated Train-only Sample index")
    p_idx.add_argument("--config", type=Path, default=_default_config_path())
    p_idx.add_argument("--run-id", required=True)
    p_idx.add_argument("--project-root", type=Path, default=None)

    p_dev = sub.add_parser("run-dev", help="Stage D: Evaluate all 9 (S-Vi, R-Vj) configs on Dev")
    p_dev.add_argument("--config", type=Path, default=_default_config_path())
    p_dev.add_argument("--run-id", required=True)
    p_dev.add_argument("--project-root", type=Path, default=None)

    p_sel = sub.add_parser("select-config", help="Stage E: Select ONE config using Dev metrics only")
    p_sel.add_argument("--config", type=Path, default=_default_config_path())
    p_sel.add_argument("--run-id", required=True)
    p_sel.add_argument("--config-id", required=True, help="E11..E33")
    p_sel.add_argument("--rationale", default=None)
    p_sel.add_argument("--project-root", type=Path, default=None)

    p_test = sub.add_parser("run-test", help="Stage F: Evaluate ONLY selected config on Locked Test")
    p_test.add_argument("--config", type=Path, default=_default_config_path())
    p_test.add_argument("--run-id", required=True)
    p_test.add_argument("--reproduce", action="store_true")
    p_test.add_argument("--project-root", type=Path, default=None)

    p_rep = sub.add_parser("report", help="Stage G1: Write run_manifest.json, reproduction guide, and benchmark_report.md")
    p_rep.add_argument("--config", type=Path, default=_default_config_path())
    p_rep.add_argument("--run-id", required=True)
    p_rep.add_argument("--unit-tests-passed", action="store_true", default=None)
    p_rep.add_argument("--unit-test-summary", default=None)
    p_rep.add_argument("--project-root", type=Path, default=None)

    p_int = sub.add_parser("verify-integrity", help="Stage G2: Re-verify all production file hashes")
    p_int.add_argument("--config", type=Path, default=_default_config_path())
    p_int.add_argument("--run-id", required=True)
    p_int.add_argument("--project-root", type=Path, default=None)

    # Shadow-DB subcommand group
    p_sdb = sub.add_parser("shadow-db", help="Unlabeled 3x3 Database Shadow Evaluation mode (full Sample corpus preserved)")
    sdb_sub = p_sdb.add_subparsers(dest="shadow_command", required=True)

    for s_name, s_help, needs_run_id in (
        ("preflight", "Validate DB, full Sample corpus, Rubric v2, and production imports", False),
        ("snapshot", "Record production baseline snapshot and freeze read-only DB snapshot", True),
        ("prepare", "Audit DB schema, extract query cohort, write Sample/Rubric inventories and V1/V2/V3 manifest", True),
        ("run-all", "Cache S/R V1..V3 query embeddings, audit Sample overlap, run E11..E33, and compute shadow metrics", True),
        ("verify-integrity", "Re-verify all production, DB, Sample, and Rubric v2 hashes byte-for-byte", True),
        ("report", "Write run_manifest.json, reproduction_instructions.md, and shadow_evaluation_report.md", True),
    ):
        sp = sdb_sub.add_parser(s_name, help=s_help)
        sp.add_argument("--config", type=Path, default=_default_config_path())
        if needs_run_id:
            sp.add_argument("--run-id", required=True)
        sp.add_argument("--project-root", type=Path, default=None)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    loaded_cfg = load_benchmark_config(args.config, project_root=args.project_root)

    try:
        if args.command == "preflight":
            return cmd_preflight(loaded_cfg)
        if args.command == "prepare":
            return cmd_prepare(loaded_cfg, run_id=args.run_id, reuse_split_from=args.reuse_split_from)
        if args.command == "build-index":
            return cmd_build_index(loaded_cfg, run_id=args.run_id)
        if args.command == "run-dev":
            return cmd_run_dev(loaded_cfg, run_id=args.run_id)
        if args.command == "select-config":
            return cmd_select_config(loaded_cfg, run_id=args.run_id, config_id=args.config_id, rationale=args.rationale)
        if args.command == "run-test":
            return cmd_run_test(loaded_cfg, run_id=args.run_id, reproduce=bool(args.reproduce))
        if args.command == "verify-integrity":
            return cmd_verify_integrity(loaded_cfg, run_id=args.run_id)
        if args.command == "report":
            return cmd_report(
                loaded_cfg,
                run_id=args.run_id,
                unit_tests_passed=args.unit_tests_passed,
                unit_test_summary_text=args.unit_test_summary,
            )
        if args.command == "shadow-db":
            if args.shadow_command == "preflight":
                return cmd_shadow_preflight(loaded_cfg)
            if args.shadow_command == "snapshot":
                return cmd_shadow_snapshot(loaded_cfg, run_id=args.run_id)
            if args.shadow_command == "prepare":
                return cmd_shadow_prepare(loaded_cfg, run_id=args.run_id)
            if args.shadow_command == "run-all":
                return cmd_shadow_run_all(loaded_cfg, run_id=args.run_id)
            if args.shadow_command == "verify-integrity":
                return cmd_shadow_verify_integrity(loaded_cfg, run_id=args.run_id)
            if args.shadow_command == "report":
                return cmd_shadow_report(loaded_cfg, run_id=args.run_id)
    except Exception as exc:
        print(f"ERROR [{args.command}]: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
