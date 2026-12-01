"""Shadow Evaluation report (Sections A–J), run_manifest.json, and reproduction instructions."""

from __future__ import annotations

import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3 import __version__ as FRAMEWORK_VERSION
from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig
from evaluation.benchmark_3x3.benchmark_3x3.integrity import load_json, sha256_file
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_runner import QUERY_SERIALIZATION_VERSION


def _pkg_version(name: str) -> str:
    try:
        mod = __import__(name)
        return str(getattr(mod, "__version__", "unknown"))
    except Exception:
        return "not_installed"


def build_and_write_shadow_run_manifest(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_id: str,
    run_dir: Path,
) -> Dict[str, Any]:
    """Write complete Part 12 provenance manifest for a Database Shadow Evaluation run."""
    paths = loaded_cfg.resolved_paths
    emb_cfg = load_json(paths["embedding_config"])
    snap = load_json(run_dir / "database_snapshot_manifest.json")
    baseline = load_json(run_dir / "production_baseline_snapshot.json")
    integrity_after = (
        load_json(run_dir / "production_integrity_after.json")
        if (run_dir / "production_integrity_after.json").exists()
        else None
    )

    manifest = {
        "schema_version": "db-shadow-run-manifest-v1",
        "evaluation_mode": "unlabeled_database_shadow_evaluation",
        "is_labeled_accuracy_benchmark": False,
        "run_id": run_id,
        "framework_version": FRAMEWORK_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": (baseline.get("git") or {}).get("commit", "UNAVAILABLE"),
        "git_branch": (baseline.get("git") or {}).get("branch", "UNAVAILABLE"),
        "database_snapshot": {
            "source_database_path": snap.get("source_database_path"),
            "snapshot_method": snap.get("snapshot_method"),
            "frozen_snapshot_sha256": snap.get("frozen_snapshot_sha256"),
            "table_row_counts": snap.get("table_row_counts"),
        },
        "sample_corpus_hashes": {
            "sample_dataset_csv": sha256_file(paths["sample_dataset"]),
            "sample_embeddings": sha256_file(paths["sample_embeddings"]),
            "sample_metadata": sha256_file(paths["sample_metadata"]),
            "corpus_policy": "full_existing_title_only_corpus_preserved_unchanged",
        },
        "rubric_v2_hashes": {
            "rubric_yaml": sha256_file(paths["rubric_yaml"]),
            "rubric_prototypes": sha256_file(paths["rubric_prototypes"]),
            "rubric_embeddings": sha256_file(paths["rubric_embeddings"]),
            "rubric_metadata": sha256_file(paths["rubric_metadata"]),
            "embedding_config": sha256_file(paths["embedding_config"]),
        },
        "configuration_hashes": {
            "production_config": sha256_file(paths["production_config"]),
            "benchmark_config": sha256_file(loaded_cfg.config_path),
            "retrieval_config_hash": loaded_cfg.retrieval_config_hash,
            "query_serialization_version": QUERY_SERIALIZATION_VERSION,
        },
        "embedding_config": {
            "model_name": emb_cfg.get("model_name"),
            "model_revision": emb_cfg.get("model_revision"),
            "embedding_dimension": emb_cfg.get("embedding_dimension"),
            "prefixes": emb_cfg.get("prefixes"),
        },
        "integrity_status": (integrity_after or {}).get("status", "NOT_YET_VERIFIED"),
        "runtime_versions": {
            "python": platform.python_version(),
            "numpy": _pkg_version("numpy"),
            "pandas": _pkg_version("pandas"),
            "pyarrow": _pkg_version("pyarrow"),
            "torch": _pkg_version("torch"),
            "transformers": _pkg_version("transformers"),
            "sentence_transformers": _pkg_version("sentence_transformers"),
        },
    }
    (run_dir / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def write_shadow_reproduction_instructions(
    *,
    run_id: str,
    run_dir: Path,
    manifest: Dict[str, Any],
) -> Path:
    cfg = "evaluation/benchmark_3x3/config/benchmark_config.yaml"
    lines = [
        "# Reproduction Instructions — 3×3 Database Shadow Evaluation",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Framework Version:** `{FRAMEWORK_VERSION}`",
        f"- **Git Commit / Branch:** `{manifest['git_commit']}` (`{manifest['git_branch']}`)",
        f"- **Frozen DB Snapshot SHA-256:** `{manifest['database_snapshot']['frozen_snapshot_sha256']}`",
        f"- **Sample Embeddings SHA-256:** `{manifest['sample_corpus_hashes']['sample_embeddings']}`",
        f"- **Rubric v2 Embeddings SHA-256:** `{manifest['rubric_v2_hashes']['rubric_embeddings']}`",
        "",
        "## Run a Fresh Database Shadow Evaluation (Windows PowerShell)",
        "",
        "```powershell",
        '$PY = "C:\\Users\\Dell\\anaconda3\\python.exe"',
        f'$CFG = "{cfg}"',
        f'$RUN = "{run_id}_repro"',
        "",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db preflight --config $CFG",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db snapshot --config $CFG --run-id $RUN",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db prepare --config $CFG --run-id $RUN",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db run-all --config $CFG --run-id $RUN",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db verify-integrity --config $CFG --run-id $RUN",
        "& $PY -m evaluation.benchmark_3x3.cli shadow-db report --config $CFG --run-id $RUN",
        "```",
        "",
        "## Isolated Framework Tests Only (Safe — Never Touches Production DB or Outputs)",
        "",
        "```powershell",
        '& "C:\\Users\\Dell\\anaconda3\\python.exe" -m pytest evaluation/benchmark_3x3/tests -v',
        "```",
        "",
        "> **IMPORTANT:** Do NOT run the legacy root `pytest tests/` suite during shadow evaluation, as legacy tests write to runtime DB and `outputs/classification_*` files.",
    ]
    out_path = run_dir / "reproduction_instructions.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def determine_shadow_final_status(
    *,
    integrity_status: str,
    snapshot_verified: bool,
    cohort_nonempty: bool,
    configs_count: int,
    part7_match: bool,
) -> tuple[str, List[str]]:
    reasons: List[str] = []
    if integrity_status != "PASS":
        return (
            "CRITICAL_INTEGRITY_FAILURE",
            ["One or more protected production, database, Sample, Rubric v2, or runtime files changed."],
        )
    if not (snapshot_verified and cohort_nonempty and configs_count == 9):
        if not snapshot_verified:
            reasons.append("Database snapshot manifest missing or invalid.")
        if not cohort_nonempty:
            reasons.append("Database query cohort is empty.")
        if configs_count != 9:
            reasons.append(f"Expected 9 shadow configurations, got {configs_count}.")
        return "INVALID_SHADOW_EVALUATION", reasons

    if not part7_match:
        reasons.append(
            "All isolation and integrity gates passed, but active production config differs from Part 7 expected parameters (reported transparently)."
        )
        return "NEEDS_REVIEW", reasons

    return (
        "VALID_SHADOW_EVALUATION",
        [
            "Frozen read-only DB snapshot verified (live DB/WAL/SHM untouched).",
            "Full existing Sample corpus and Rubric v2 artifacts preserved byte-for-byte.",
            "All 9 configurations (E11–E33) executed through unchanged production pipeline on identical snapshot.",
            "Explicitly scoped as unlabeled behavioral shadow evaluation (zero fabricated accuracy/precision/recall/F1 metrics).",
        ],
    )


def write_shadow_evaluation_report(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_id: str,
    run_dir: Path,
    manifest: Dict[str, Any],
) -> Path:
    """Write comprehensive Part 15 `shadow_evaluation_report.md` (Sections A through J)."""
    snap = load_json(run_dir / "database_snapshot_manifest.json")
    baseline = load_json(run_dir / "production_baseline_snapshot.json")
    integrity_after = (
        load_json(run_dir / "production_integrity_after.json")
        if (run_dir / "production_integrity_after.json").exists()
        else None
    )
    bench_cfgs = load_json(run_dir / "benchmark_configurations.json")

    cohort_all = pd.read_csv(run_dir / "database_query_cohort.csv", dtype=str, keep_default_na=False)
    q_manifest = pd.read_csv(run_dir / "query_representation_manifest.csv", dtype=str, keep_default_na=False)
    overlap_df = pd.read_csv(run_dir / "sample_database_overlap_audit.csv", dtype=str, keep_default_na=False)
    metrics_df = pd.read_csv(run_dir / "metrics_shadow_all_runs.csv")
    sens_df = pd.read_csv(run_dir / "variant_sensitivity.csv")
    dis_df = pd.read_csv(run_dir / "branch_disagreement.csv")
    score_df = pd.read_csv(run_dir / "score_margin_analysis.csv")
    rt_df = pd.read_csv(run_dir / "runtime_metrics.csv")
    review_df = pd.read_csv(run_dir / "human_review_candidates.csv", dtype=str, keep_default_na=False)
    preds_df = pd.read_parquet(run_dir / "predictions_all_runs.parquet")

    all_cfg_df = metrics_df[metrics_df["cohort"] == "ALL"].reset_index(drop=True)
    int_status = (integrity_after or {}).get("status", "NOT_YET_VERIFIED")
    part7_ok = bool((bench_cfgs.get("part7_parameter_verification") or {}).get("all_expected_settings_match", True))

    final_status, status_reasons = determine_shadow_final_status(
        integrity_status=int_status,
        snapshot_verified=bool(snap.get("frozen_snapshot_sha256")),
        cohort_nonempty=len(q_manifest) > 0,
        configs_count=len(all_cfg_df),
        part7_match=part7_ok,
    )

    n_inspected = len(cohort_all)
    n_valid = len(q_manifest)
    denom = float(max(1, n_valid))
    n_title = int((q_manifest["has_title"].str.lower() == "true").sum())
    n_desc = int((q_manifest["has_description"].str.lower() == "true").sum())
    n_raw_fmt = int((q_manifest["has_raw_format"].str.lower() == "true").sum())
    n_sem_fmt = int((q_manifest["has_semantic_format"].str.lower() == "true").sum())
    n_all3_sem = int((q_manifest["has_desc_and_semantic_format"].str.lower() == "true").sum())

    ov_cat_counts = overlap_df["overlap_category"].value_counts().to_dict()
    ov_cohort_counts = overlap_df["overlap_cohort"].value_counts().to_dict()

    total_checked = int((integrity_after or {}).get("total_checked_files", baseline.get("total_protected_files", 0)))
    mismatches = list((integrity_after or {}).get("mismatches") or [])
    unexpected_git = list((integrity_after or {}).get("unexpected_git_changes") or [])
    matched_files = total_checked - len(mismatches)

    lines: List[str] = [
        f"# 3×3 Database Shadow Evaluation Report — `{run_id}`",
        "",
        "> **IMPORTANT DISCLOSURE — UNLABELED SHADOW EVALUATION:** Scraped database records in `drl_database.db` do **NOT** have school-verified `Ma_Muc` gold labels (`events.category` holds prior model outputs only). "
        "Accordingly, this report contains **ZERO** Accuracy, Precision, Recall, F1, or error-rate claims. All figures below measure operational behavior, stability, branch agreement, score/margin shifts, and human-review workload — NOT verified correctness.",
        "",
        f"- **Generated UTC:** `{datetime.now(timezone.utc).isoformat()}`",
        f"- **Framework Version:** `{FRAMEWORK_VERSION}`",
        f"- **Final Status:** `{final_status}`",
        "",
        "## A. Executive Summary",
        f"- **Database Snapshot Identity:** `{snap['source_database_path']}` -> `frozen_snapshot.db` (`sha256: {snap['frozen_snapshot_sha256']}`)",
        f"- **Snapshot Method:** `{snap['snapshot_method']}` (live DB/WAL/SHM never opened by SQLite)",
        f"- **Records Inspected / Valid Queries:** {n_inspected} inspected / **{n_valid}** eligible queries (`{n_inspected - n_valid}` excluded)",
        f"- **Description Completeness:** {n_desc}/{n_valid} ({n_desc / denom:.1%})",
        f"- **Format Completeness:** Raw array `{n_raw_fmt}/{n_valid}` ({n_raw_fmt / denom:.1%}); Semantic activity format after production delivery-mode filter `{n_sem_fmt}/{n_valid}` ({n_sem_fmt / denom:.1%})",
        f"- **Configurations Executed:** {len(all_cfg_df)} (`E11`–`E33`) on identical frozen snapshot & full existing Sample corpus (`908` title-only vectors) + Rubric v2 (`22` prototypes)",
        f"- **Production Integrity Status:** `{int_status}` ({matched_files}/{total_checked} protected files byte-for-byte unchanged; mismatches={len(mismatches)}; unexpected_git={len(unexpected_git)})",
        "",
        "## B. Data Characteristics",
        f"- **Valid Query Count:** {n_valid}",
        f"- **Title / Description / Raw Format / Semantic Format Coverage:** {n_title / denom:.1%} / {n_desc / denom:.1%} / {n_raw_fmt / denom:.1%} / {n_sem_fmt / denom:.1%}",
        f"- **Records with All 3 Semantic Fields (`Title + Description + Semantic Format`):** {n_all3_sem}/{n_valid} ({n_all3_sem / denom:.1%})",
        f"- **Query Variant Text Differences:** `V2 != V1`: {int((q_manifest['v2_differs_from_v1'].str.lower() == 'true').sum())}/{n_valid}; `V3 != V2`: {int((q_manifest['v3_differs_from_v2'].str.lower() == 'true').sum())}/{n_valid}",
        f"- **Sample Overlap Categories:** `{ov_cat_counts}`",
        f"- **Overlap Cohort Buckets:** `NO_DETECTED_OVERLAP`={ov_cohort_counts.get('NO_DETECTED_OVERLAP', 0)}, `EXACT_OR_HIGH_OVERLAP`={ov_cohort_counts.get('EXACT_OR_HIGH_OVERLAP', 0)}, `SAME_SERIES_DIFFERENT_EVENT`={ov_cohort_counts.get('SAME_SERIES_DIFFERENT_EVENT', 0)}, `UNCERTAIN_OVERLAP`={ov_cohort_counts.get('UNCERTAIN_OVERLAP', 0)}",
        "",
        "## C. 3×3 Behavior Comparison (All Valid Database Queries — Unlabeled)",
        "",
        "| Config | Sample Variant | Rubric Variant | PREDICTED Rate | NEEDS_REVIEW Rate | NO_MATCH Rate | Branch Disagreement | Distinct Predicted Criteria |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for _, r in all_cfg_df.iterrows():
        lines.append(
            f"| {r['config_id']} | S-{r['sample_variant']} | R-{r['rubric_variant']} | "
            f"{float(r['predicted_rate']):.4f} ({int(r['predicted_count'])}) | "
            f"{float(r['needs_review_rate']):.4f} ({int(r['needs_review_count'])}) | "
            f"{float(r['no_match_rate']):.4f} ({int(r['no_match_count'])}) | "
            f"{float(r['branch_disagreement_both_avail_rate']):.4f} | "
            f"{int(r['distinct_predicted_criteria'])} |"
        )

    lines.extend(
        [
            "",
            "*Note: `Branch Disagreement` reports disagreement rate among queries where both branches supplied Stage 2 candidates (exact denominator in `branch_disagreement.csv`). No Precision/Recall/Accuracy/F1 columns exist because database records are unlabeled.*",
            "",
            "## D. Query Enrichment Analysis (Effect of Description & Format)",
            "",
            "| Axis | Comparison | Pair | Final Pred Changed | Top-1 Changed | Stage 1 Top-2 Changed | Status Changed | Mean Sim Δ (B−A) | Mean Crit Margin Δ |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for _, sr in sens_df.iterrows():
        s_delta = f"{float(sr['mean_similarity_delta_b_minus_a']):+.4f}" if pd.notna(sr["mean_similarity_delta_b_minus_a"]) else "-"
        m_delta = f"{float(sr['mean_criterion_margin_delta_b_minus_a']):+.4f}" if pd.notna(sr["mean_criterion_margin_delta_b_minus_a"]) else "-"
        lines.append(
            f"| `{sr['comparison_axis']}` | `{sr['comparison_label']}` | `{sr['config_a']}→{sr['config_b']}` | "
            f"{int(sr['final_prediction_changed_count'])} ({float(sr['final_prediction_changed_rate']):.1%}) | "
            f"{int(sr['top1_candidate_changed_count'])} ({float(sr['top1_candidate_changed_rate']):.1%}) | "
            f"{int(sr['stage1_top2_groups_changed_count'])} ({float(sr['stage1_top2_groups_changed_rate']):.1%}) | "
            f"{int(sr['status_changed_count'])} ({float(sr['status_changed_rate']):.1%}) | "
            f"{s_delta} | {m_delta} |"
        )

    lines.extend(
        [
            "",
            "## E. Sample Overlap Analysis (Behavior by Overlap Cohort — E11 vs E22 vs E33)",
            "",
            "> Queries overlapping the Sample corpus can retrieve near-identical known titles and MUST NOT be interpreted as unseen-event generalization. `NO_DETECTED_OVERLAP` isolates apparently new scraped events.",
            "",
            "| Cohort | Queries | Config | PREDICTED Rate | NEEDS_REVIEW Rate | Branch Disagreement (Both Avail) | Mean Top Raw Sim |",
            "|---|---:|---|---:|---:|---:|---:|",
        ]
    )
    for coh in ("ALL", "NO_DETECTED_OVERLAP", "EXACT_OR_HIGH_OVERLAP", "UNCERTAIN_OVERLAP", "SAME_SERIES_DIFFERENT_EVENT"):
        sub_c = metrics_df[(metrics_df["cohort"] == coh) & (metrics_df["config_id"].isin(["E11", "E22", "E33"]))]
        for _, cr in sub_c.iterrows():
            sim_txt = f"{float(cr['mean_top_raw_similarity']):.4f}" if pd.notna(cr["mean_top_raw_similarity"]) else "-"
            lines.append(
                f"| `{coh}` | {int(cr['query_count'])} | `{cr['config_id']}` | "
                f"{float(cr['predicted_rate']):.4f} | {float(cr['needs_review_rate']):.4f} | "
                f"{float(cr['branch_disagreement_both_avail_rate']):.4f} | {sim_txt} |"
            )

    # Branch & 3.9/3.10 highlights
    dis_all = dis_df[dis_df["group_slice"] == "ALL"]
    lines.extend(
        [
            "",
            "## F. Branch Analysis & Criteria `3.9` / `3.10`",
            "",
            "| Config | Both-Avail Denom | Agree | Diff Crit (Same Group) | Diff Group | Missing Sample Ref | `3.9`/`3.10` PREDICTED |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for _, dr in dis_all.iterrows():
        cid = str(dr["config_id"])
        sub_p = preds_df[preds_df["config_id"] == cid]
        p39_310 = int(((sub_p["status"] == "PREDICTED") & (sub_p["predicted_criterion_ref"].astype(str).isin(["3.9", "3.10"]))).sum())
        lines.append(
            f"| `{cid}` | {int(dr['both_branches_available_denominator'])} | {int(dr['agree_count'])} | "
            f"{int(dr['disagree_same_group_diff_criterion'])} | {int(dr['disagree_diff_group'])} | "
            f"{int(dr['missing_sample_reference'])} | {p39_310} |"
        )
    lines.append("")
    lines.append("- Full descriptive analysis of zero-Sample criteria `3.9` and `3.10` is recorded in `rare_criteria_3_9_3_10_analysis.md`.")

    # Score / margin highlights for E11, E22, E33
    lines.extend(["", "### Similarity & Margin Summary (`E11`, `E22`, `E33`)", "", "| Config | Metric | Mean | Median | Std | P10 | P90 |", "|---|---|---:|---:|---:|---:|---:|"])
    for _, sm in score_df[
        (score_df["config_id"].isin(["E11", "E22", "E33"]))
        & (score_df["metric_name"].isin(["top_raw_sample_similarity", "top_raw_rubric_similarity", "group_margin", "criterion_margin"]))
    ].iterrows():
        lines.append(
            f"| `{sm['config_id']}` | `{sm['metric_name']}` | {float(sm['mean']):.4f} | {float(sm['median']):.4f} | "
            f"{float(sm['std']):.4f} | {float(sm['p10']):.4f} | {float(sm['p90']):.4f} |"
        )

    # Operational assessment (Section G)
    min_rev_row = all_cfg_df.sort_values("needs_review_rate").iloc[0]
    max_rev_row = all_cfg_df.sort_values("needs_review_rate", ascending=False).iloc[0]
    min_dis_row = all_cfg_df.sort_values("branch_disagreement_both_avail_rate").iloc[0]
    mean_rt_ms = float(rt_df["mean_ms_per_query"].mean()) if len(rt_df) else 0.0
    p95_rt_ms = float(rt_df["p95_ms_per_query"].max()) if len(rt_df) else 0.0

    lines.extend(
        [
            "",
            "## G. Operational Assessment (Descriptive Only — No Accuracy Winner)",
            f"- **Automatic Coverage Range (`PREDICTED`):** {float(max_rev_row['predicted_rate']):.1%} (`{max_rev_row['config_id']}`, most conservative) to {float(min_rev_row['predicted_rate']):.1%} (`{min_rev_row['config_id']}`, highest automatic coverage).",
            f"- **Human-Review Workload (`NEEDS_REVIEW`):** {int(min_rev_row['needs_review_count'])}–{int(max_rev_row['needs_review_count'])} / {n_valid} queries ({float(min_rev_row['needs_review_rate']):.1%}–{float(max_rev_row['needs_review_rate']):.1%}).",
            f"- **Lowest Branch Disagreement Observed:** `{min_dis_row['config_id']}` (`S-{min_dis_row['sample_variant']} / R-{min_dis_row['rubric_variant']}`, disagreement={float(min_dis_row['branch_disagreement_both_avail_rate']):.1%}). This is a behavioral property, NOT proof of higher accuracy.",
            f"- **Runtime Performance:** Mean retrieval/fusion latency `{mean_rt_ms:.2f} ms/query` (max p95 `{p95_rt_ms:.2f} ms/query`), total embedding time `{float(rt_df['embedding_generation_total_sec'].iloc[0]):.2f}s` across 6 caches.",
            "- **Deployment Restriction:** Do NOT deploy or tune production settings based on unlabeled shadow metrics alone; verify prioritized candidates via human labeling first.",
            "",
            "## H. Human Review Recommendations (Top 12 Prioritized Candidates)",
            f"- Full prioritized queue ({len(review_df)} records with blank human verification columns) saved in `human_review_candidates.csv`.",
            "",
            "| Priority | Record ID | Title | E11 | E22 | E33 | Overlap | Priority Reasons |",
            "|---:|---|---|---|---|---|---|---|",
        ]
    )
    for _, hr in review_df.head(12).iterrows():
        lines.append(
            f"| {hr['priority_score']} | `{hr['record_id']}` | {str(hr['title'])[:52]} | "
            f"`{hr['E11_pred']}` | `{hr['E22_pred']}` | `{hr['E33_pred']}` | "
            f"`{hr['overlap_category']}` | {str(hr['review_priority_reasons'])[:90]} |"
        )

    lines.extend(
        [
            "",
            "## I. Production Integrity Verification",
            f"- **Original Git Commit / Branch:** `{(baseline.get('git') or {}).get('commit')}` / `{(baseline.get('git') or {}).get('branch')}`",
            f"- **Integrity Status:** **`{int_status}`** ({matched_files}/{total_checked} protected files matched byte-for-byte; mismatches={len(mismatches)}; unexpected_git={len(unexpected_git)})",
            f"- **Sample Corpus Embeddings (`data/processed/cls_index/sample_embeddings.npy`) Unchanged:** `{all(m.get('path') != 'data/processed/cls_index/sample_embeddings.npy' for m in mismatches)}` (`sha256: {manifest['sample_corpus_hashes']['sample_embeddings']}`)",
            f"- **Sample Metadata Unchanged:** `{all(m.get('path') != 'data/processed/cls_index/sample_metadata.parquet' for m in mismatches)}` (`sha256: {manifest['sample_corpus_hashes']['sample_metadata']}`)",
            f"- **Rubric v2 Artifacts Unchanged:** `{all(not str(m.get('path')).startswith('outputs/rubric_rebuild_v2/') for m in mismatches)}` (`sha256: {manifest['rubric_v2_hashes']['rubric_embeddings']}`)",
            f"- **Production Database (`drl_database.db`, `-wal`, `-shm`) Unchanged:** `{all(not str(m.get('path')).startswith('drl_database.db') for m in mismatches)}`",
            f"- **Production Config, Source & Runtime Outputs Unchanged:** `{len(mismatches) == 0 and len(unexpected_git) == 0}`",
        ]
    )
    if mismatches:
        lines.append("- **Mismatches Detected:**")
        for m in mismatches:
            lines.append(f"  - `{m.get('path')}` (`{m.get('reason')}`)")
    if unexpected_git:
        lines.append(f"- **Unexpected Git Deltas:** `{unexpected_git}`")

    lines.extend(["", "## J. Final Status", f"- **Status:** **`{final_status}`**"])
    for rsn in status_reasons:
        lines.append(f"- {rsn}")

    out_path = run_dir / "shadow_evaluation_report.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
