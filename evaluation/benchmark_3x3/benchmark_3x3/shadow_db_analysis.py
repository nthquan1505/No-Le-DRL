"""Unlabeled Shadow Evaluation behavioral metrics, 3.9/3.10 analysis, and human-review queue.

STRICT DISCIPLINE:
  - NEVER computes Accuracy, Precision, Recall, F1, or error rates on unlabeled scraped DB records.
  - NEVER treats similarity, confidence, coverage, or branch agreement as proof of correctness.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import BENCHMARK_GRID


ALL_STATUSES = ("PREDICTED", "NEEDS_REVIEW", "NO_MATCH", "SKIPPED_NOT_EVENT")
OVERLAP_COHORTS = (
    "ALL",
    "NO_DETECTED_OVERLAP",
    "EXACT_OR_HIGH_OVERLAP",
    "UNCERTAIN_OVERLAP",
    "SAME_SERIES_DIFFERENT_EVENT",
)


def _parse_list(val: Any) -> List[Any]:
    if isinstance(val, list):
        return val
    if val is None or (isinstance(val, float) and pd.isna(val)) or val == "":
        return []
    try:
        out = json.loads(str(val))
        return out if isinstance(out, list) else []
    except Exception:
        return []


def _disagreement_cause(row: pd.Series) -> str:
    s_top = row.get("stage2_sample_top1")
    r_top = row.get("stage2_rubric_top1")
    s_grp = row.get("stage2_sample_top1_group")
    r_grp = row.get("stage2_rubric_top1_group")
    missing_b = _parse_list(row.get("top_candidate_missing_branches"))

    s_empty = s_top is None or (isinstance(s_top, float) and pd.isna(s_top)) or str(s_top).strip() == ""
    r_empty = r_top is None or (isinstance(r_top, float) and pd.isna(r_top)) or str(r_top).strip() == ""

    if "sample" in missing_b or s_empty:
        return "MISSING_SAMPLE_REFERENCE"
    if "rubric" in missing_b or r_empty:
        return "MISSING_RUBRIC_CANDIDATE"
    if str(s_top) == str(r_top):
        return "AGREE"
    if str(s_grp) == str(r_grp):
        return "DIFF_CRITERION_SAME_GROUP"
    return "DIFF_GROUP"


def _dist_stats(series: pd.Series) -> Dict[str, Any]:
    vals = pd.to_numeric(series, errors="coerce").dropna().to_numpy(dtype=np.float64)
    if len(vals) == 0:
        return {k: None for k in ("count", "mean", "median", "std", "p10", "p25", "p75", "p90", "min", "max")}
    return {
        "count": int(len(vals)),
        "mean": round(float(np.mean(vals)), 6),
        "median": round(float(np.median(vals)), 6),
        "std": round(float(np.std(vals, ddof=0)), 6),
        "p10": round(float(np.percentile(vals, 10)), 6),
        "p25": round(float(np.percentile(vals, 25)), 6),
        "p75": round(float(np.percentile(vals, 75)), 6),
        "p90": round(float(np.percentile(vals, 90)), 6),
        "min": round(float(np.min(vals)), 6),
        "max": round(float(np.max(vals)), 6),
    }


def _compute_cohort_config_row(sub: pd.DataFrame, *, cohort_name: str, cfg_id: str, s_var: str, r_var: str) -> Dict[str, Any]:
    n = len(sub)
    denom = float(max(1, n))
    st_counts = {st: int((sub["status"] == st).sum()) for st in ALL_STATUSES}

    causes = [ _disagreement_cause(r) for _, r in sub.iterrows() ]
    both_avail_n = sum(1 for c in causes if c in ("AGREE", "DIFF_CRITERION_SAME_GROUP", "DIFF_GROUP"))
    disagree_both_n = sum(1 for c in causes if c in ("DIFF_CRITERION_SAME_GROUP", "DIFF_GROUP"))
    overall_disagree_n = sum(1 for c in causes if c != "AGREE")
    missing_sample_n = sum(1 for c in causes if c == "MISSING_SAMPLE_REFERENCE")

    pred_sub = sub[sub["status"] == "PREDICTED"]
    distinct_pred_crit = int(pred_sub["predicted_criterion_ref"].dropna().astype(str).nunique())
    distinct_pred_grp = int(pred_sub["predicted_group_id"].dropna().astype(str).nunique())
    distinct_top1_crit = int(sub["top_candidate_criterion_ref"].dropna().astype(str).nunique())

    high_margin_conflict_n = int(
        sum(
            1
            for (_, r), c in zip(sub.iterrows(), causes)
            if c in ("DIFF_CRITERION_SAME_GROUP", "DIFF_GROUP")
            and r.get("criterion_margin") is not None
            and not pd.isna(r.get("criterion_margin"))
            and float(r.get("criterion_margin")) >= 0.08
        )
    )

    sim_s = pd.to_numeric(sub["top_raw_similarity"], errors="coerce").dropna()
    cm_s = pd.to_numeric(sub["criterion_margin"], errors="coerce").dropna()
    gm_s = pd.to_numeric(sub["group_margin"], errors="coerce").dropna()

    return {
        "cohort": cohort_name,
        "config_id": cfg_id,
        "sample_variant": s_var,
        "rubric_variant": r_var,
        "query_count": n,
        "predicted_count": st_counts["PREDICTED"],
        "predicted_rate": round(st_counts["PREDICTED"] / denom, 6) if n else 0.0,
        "needs_review_count": st_counts["NEEDS_REVIEW"],
        "needs_review_rate": round(st_counts["NEEDS_REVIEW"] / denom, 6) if n else 0.0,
        "no_match_count": st_counts["NO_MATCH"],
        "no_match_rate": round(st_counts["NO_MATCH"] / denom, 6) if n else 0.0,
        "skipped_not_event_count": st_counts["SKIPPED_NOT_EVENT"],
        "skipped_not_event_rate": round(st_counts["SKIPPED_NOT_EVENT"] / denom, 6) if n else 0.0,
        "distinct_predicted_criteria": distinct_pred_crit,
        "distinct_predicted_groups": distinct_pred_grp,
        "distinct_top1_candidates": distinct_top1_crit,
        "branch_both_available_count": both_avail_n,
        "branch_disagreement_both_avail_rate": round(disagree_both_n / float(both_avail_n), 6) if both_avail_n else 0.0,
        "branch_disagreement_overall_rate": round(overall_disagree_n / denom, 6) if n else 0.0,
        "missing_sample_reference_count": missing_sample_n,
        "high_margin_conflicting_count": high_margin_conflict_n,
        "mean_top_raw_similarity": round(float(sim_s.mean()), 6) if len(sim_s) else None,
        "median_top_raw_similarity": round(float(sim_s.median()), 6) if len(sim_s) else None,
        "mean_group_margin": round(float(gm_s.mean()), 6) if len(gm_s) else None,
        "mean_criterion_margin": round(float(cm_s.mean()), 6) if len(cm_s) else None,
        "is_labeled_accuracy_benchmark": False,
    }


def _compute_variant_sensitivity(preds_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Compare S-V1/V2/V3 holding Rubric fixed, R-V1/V2/V3 holding Sample fixed, plus 9x9 pairwise matrix."""
    comparisons = [
        ("sample_branch", "S-V1_vs_S-V2", [("E11", "E21"), ("E12", "E22"), ("E13", "E23")]),
        ("sample_branch", "S-V2_vs_S-V3", [("E21", "E31"), ("E22", "E32"), ("E23", "E33")]),
        ("sample_branch", "S-V1_vs_S-V3", [("E11", "E31"), ("E12", "E32"), ("E13", "E33")]),
        ("rubric_branch", "R-V1_vs_R-V2", [("E11", "E12"), ("E21", "E22"), ("E31", "E32")]),
        ("rubric_branch", "R-V2_vs_R-V3", [("E12", "E13"), ("E22", "E23"), ("E32", "E33")]),
        ("rubric_branch", "R-V1_vs_R-V3", [("E11", "E13"), ("E21", "E23"), ("E31", "E33")]),
    ]
    by_cfg = {cid: preds_df[preds_df["config_id"] == cid].set_index("record_id") for cid, _, _ in BENCHMARK_GRID}

    sens_rows: List[Dict[str, Any]] = []
    for axis, label, pairs in comparisons:
        for cfg_a, cfg_b in pairs:
            df_a = by_cfg[cfg_a]
            df_b = by_cfg[cfg_b]
            rids = df_a.index.intersection(df_b.index)
            n = max(1, len(rids))

            final_pred_changed = 0
            top1_changed = 0
            top5_changed = 0
            group_changed = 0
            status_changed = 0
            sim_deltas: List[float] = []
            margin_deltas: List[float] = []

            for rid in rids:
                ra = df_a.loc[rid]
                rb = df_b.loc[rid]
                pa = (str(ra["status"]), str(ra["predicted_criterion_ref"] or ""))
                pb = (str(rb["status"]), str(rb["predicted_criterion_ref"] or ""))
                if pa != pb:
                    final_pred_changed += 1
                if str(ra["top_candidate_criterion_ref"] or "") != str(rb["top_candidate_criterion_ref"] or ""):
                    top1_changed += 1
                if str(ra["stage2_top5_fused_criteria"]) != str(rb["stage2_top5_fused_criteria"]):
                    top5_changed += 1
                if str(ra["stage1_selected_top2_groups"]) != str(rb["stage1_selected_top2_groups"]):
                    group_changed += 1
                if str(ra["status"]) != str(rb["status"]):
                    status_changed += 1

                sa, sb = ra.get("top_raw_similarity"), rb.get("top_raw_similarity")
                if sa is not None and sb is not None and not pd.isna(sa) and not pd.isna(sb):
                    sim_deltas.append(float(sb) - float(sa))
                ma, mb = ra.get("criterion_margin"), rb.get("criterion_margin")
                if ma is not None and mb is not None and not pd.isna(ma) and not pd.isna(mb):
                    margin_deltas.append(float(mb) - float(ma))

            sens_rows.append(
                {
                    "comparison_axis": axis,
                    "comparison_label": label,
                    "config_a": cfg_a,
                    "config_b": cfg_b,
                    "query_count": len(rids),
                    "final_prediction_changed_count": final_pred_changed,
                    "final_prediction_changed_rate": round(final_pred_changed / float(n), 6),
                    "top1_candidate_changed_count": top1_changed,
                    "top1_candidate_changed_rate": round(top1_changed / float(n), 6),
                    "top5_ranking_changed_count": top5_changed,
                    "top5_ranking_changed_rate": round(top5_changed / float(n), 6),
                    "stage1_top2_groups_changed_count": group_changed,
                    "stage1_top2_groups_changed_rate": round(group_changed / float(n), 6),
                    "status_changed_count": status_changed,
                    "status_changed_rate": round(status_changed / float(n), 6),
                    "mean_similarity_delta_b_minus_a": round(float(np.mean(sim_deltas)), 6) if sim_deltas else None,
                    "mean_criterion_margin_delta_b_minus_a": round(float(np.mean(margin_deltas)), 6) if margin_deltas else None,
                }
            )

    # Pairwise 9x9 exact final-output agreement matrix
    cids = [c for c, _, _ in BENCHMARK_GRID]
    pair_rows: List[Dict[str, Any]] = []
    for ca in cids:
        row_d: Dict[str, Any] = {"config_id": ca}
        df_a = by_cfg[ca]
        for cb in cids:
            df_b = by_cfg[cb]
            rids = df_a.index.intersection(df_b.index)
            same = sum(
                1
                for rid in rids
                if (str(df_a.loc[rid]["status"]), str(df_a.loc[rid]["predicted_criterion_ref"] or ""))
                == (str(df_b.loc[rid]["status"]), str(df_b.loc[rid]["predicted_criterion_ref"] or ""))
            )
            row_d[cb] = round(same / float(max(1, len(rids))), 4)
        pair_rows.append(row_d)

    return pd.DataFrame(sens_rows), pd.DataFrame(pair_rows)


def _write_rare_criteria_3_9_3_10_analysis(
    *,
    preds_df: pd.DataFrame,
    query_manifest_df: pd.DataFrame,
    run_dir: Path,
) -> Dict[str, Any]:
    """Generate Part 10 descriptive analysis for zero-Sample criteria 3.9 and 3.10."""
    title_map = dict(zip(query_manifest_df["record_id"].astype(str), query_manifest_df["title"].astype(str)))
    target_refs = ("3.9", "3.10")

    per_cfg_rows: List[Dict[str, Any]] = []
    highlighted_records: List[Dict[str, Any]] = []

    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        sub = preds_df[preds_df["config_id"] == cfg_id]
        rubric_top1_39 = int((sub["stage2_rubric_top1"].astype(str) == "3.9").sum())
        rubric_top1_310 = int((sub["stage2_rubric_top1"].astype(str) == "3.10").sum())
        fused_top1_39 = int((sub["top_candidate_criterion_ref"].astype(str) == "3.9").sum())
        fused_top1_310 = int((sub["top_candidate_criterion_ref"].astype(str) == "3.10").sum())
        pred_39 = int(((sub["status"] == "PREDICTED") & (sub["predicted_criterion_ref"].astype(str) == "3.9")).sum())
        pred_310 = int(((sub["status"] == "PREDICTED") & (sub["predicted_criterion_ref"].astype(str) == "3.10")).sum())
        single_branch_pred = 0
        guard_counts: Dict[str, int] = {}

        for _, r in sub.iterrows():
            tref = str(r.get("top_candidate_criterion_ref") or "")
            if tref in target_refs:
                mb = _parse_list(r.get("top_candidate_missing_branches"))
                if r["status"] == "PREDICTED" and "sample" in mb:
                    single_branch_pred += 1
                for g in _parse_list(r.get("guards_triggered_json")):
                    guard_counts[g] = guard_counts.get(g, 0) + 1
                if cfg_id in ("E11", "E22", "E33"):
                    highlighted_records.append(
                        {
                            "config_id": cfg_id,
                            "record_id": str(r["record_id"]),
                            "title": title_map.get(str(r["record_id"]), ""),
                            "status": str(r["status"]),
                            "top_candidate": tref,
                            "sample_top1": str(r.get("stage2_sample_top1") or ""),
                            "rubric_top1": str(r.get("stage2_rubric_top1") or ""),
                            "missing_branches": ", ".join(mb),
                            "guards": ", ".join(_parse_list(r.get("guards_triggered_json"))),
                        }
                    )

        per_cfg_rows.append(
            {
                "config_id": cfg_id,
                "sample_variant": s_var,
                "rubric_variant": r_var,
                "rubric_top1_3_9": rubric_top1_39,
                "rubric_top1_3_10": rubric_top1_310,
                "fused_top1_3_9": fused_top1_39,
                "fused_top1_3_10": fused_top1_310,
                "predicted_3_9": pred_39,
                "predicted_3_10": pred_310,
                "single_branch_predicted_3_9_or_3_10": single_branch_pred,
                "top_guards": guard_counts,
            }
        )

    lines = [
        "# Special Descriptive Analysis: Criteria `3.9` and `3.10` (Zero Sample Corpus Coverage)",
        "",
        "> **Scope Note:** This is a purely descriptive behavioral analysis on unlabeled scraped database records. "
        "Absence of Sample examples reflects current data distribution and is NOT evidence that `3.9` or `3.10` should be removed or altered in Rubric v2.",
        "",
        "## 1. Structural Mechanism Observed",
        "- In `data/processed/cls_index/sample_metadata.parquet`, **0 / 908** Sample vectors have `criterion_ref` equal to `3.9` or `3.10`.",
        "- Consequently, for **100% of database queries** where Stage 1 selects Group `C3`, the Sample Branch has `no_reference_samples` for both `3.9` and `3.10` (`missing_branches = ['sample']`).",
        "- Under production `missing_branch_reference_policy = reweight_available_branch`, Rubric Branch supplies 100% of the fused score for `3.9` and `3.10`, and Guard E (`require_branch_agreement_when_both_available`) does not fire when `missing_branches` is non-empty.",
        "",
        "## 2. Behavior Across Configurations E11–E33",
        "",
        "| Config | Sample | Rubric | Rubric Top-1 (`3.9` / `3.10`) | Fused Top-1 (`3.9` / `3.10`) | `PREDICTED` (`3.9` / `3.10`) | Single-Branch `PREDICTED` |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in per_cfg_rows:
        lines.append(
            f"| `{row['config_id']}` | `S-{row['sample_variant']}` | `R-{row['rubric_variant']}` | "
            f"{row['rubric_top1_3_9']} / {row['rubric_top1_3_10']} | "
            f"{row['fused_top1_3_9']} / {row['fused_top1_3_10']} | "
            f"{row['predicted_3_9']} / {row['predicted_3_10']} | "
            f"{row['single_branch_predicted_3_9_or_3_10']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Historical Reference (Previous Labeled Sample Benchmark `2026-11-29_rubricv2_samplecurrent_seed42`)",
            "- In the prior labeled title-only Sample benchmark (`E11`), `12/20` automatic errors on Locked Test were routed into `3.9` or `3.10` (`3.5 -> 3.9`: 5, `3.5 -> 3.10`: 4, `3.1 -> 3.9/3.10`: 2, `3.12 -> 3.10`: 1) due to single-branch Rubric reweighting without Sample coverage.",
            "- In this unlabeled DB shadow evaluation, comparing `R-V1` vs `R-V2` vs `R-V3` shows how adding scraped Description and Format shifts whether Rubric v2 ranks `3.9`/`3.10` at Top-1.",
            "",
            "## 4. Representative Records Ranked Top-1 as `3.9` or `3.10` (`E11` / `E22` / `E33`)",
            "",
        ]
    )
    if not highlighted_records:
        lines.append("- None observed in `E11`, `E22`, or `E33`.")
    else:
        lines.append("| Config | Record ID | Title | Status | Top-1 | Sample Top-1 | Rubric Top-1 | Missing Branch | Guards |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for rec in highlighted_records[:35]:
            lines.append(
                f"| `{rec['config_id']}` | `{rec['record_id']}` | {rec['title'][:70]} | `{rec['status']}` | "
                f"`{rec['top_candidate']}` | `{rec['sample_top1']}` | `{rec['rubric_top1']}` | `{rec['missing_branches']}` | `{rec['guards']}` |"
            )

    (run_dir / "rare_criteria_3_9_3_10_analysis.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"per_config": per_cfg_rows, "highlighted_count": len(highlighted_records)}


def _build_human_review_candidates(
    *,
    preds_df: pd.DataFrame,
    query_manifest_df: pd.DataFrame,
    sample_metadata_path: Path,
    run_dir: Path,
) -> pd.DataFrame:
    """Create prioritized Part 11 human_review_candidates.csv with blank human verification columns."""
    sample_meta = pd.read_parquet(sample_metadata_path)
    sample_counts = sample_meta["criterion_ref"].astype(str).value_counts().to_dict()
    rare_refs = {ref for ref, cnt in sample_counts.items() if cnt < 15} | {"3.9", "3.10"}

    q_by_rid = query_manifest_df.set_index("record_id").to_dict("index")
    rows: List[Dict[str, Any]] = []

    for rid, grp in preds_df.groupby("record_id", sort=True):
        qinfo = q_by_rid.get(str(rid)) or {}
        by_cfg = grp.set_index("config_id")

        e11 = by_cfg.loc["E11"]
        e22 = by_cfg.loc["E22"]
        e33 = by_cfg.loc["E33"]

        preds_summary = {
            cid: f"{by_cfg.loc[cid]['status']}:{by_cfg.loc[cid]['predicted_criterion_ref'] or by_cfg.loc[cid]['top_candidate_criterion_ref'] or '-'}"
            for cid, _, _ in BENCHMARK_GRID
            if cid in by_cfg.index
        }
        distinct_final = {
            (str(by_cfg.loc[cid]["status"]), str(by_cfg.loc[cid]["predicted_criterion_ref"] or ""))
            for cid in by_cfg.index
        }
        distinct_top1 = {str(by_cfg.loc[cid]["top_candidate_criterion_ref"] or "") for cid in by_cfg.index}
        distinct_s1 = {str(by_cfg.loc[cid]["stage1_selected_top2_groups"]) for cid in by_cfg.index}

        reasons: List[str] = []
        priority = 0

        # Check criteria 3.9 / 3.10
        if any(str(by_cfg.loc[c]["top_candidate_criterion_ref"] or "") in ("3.9", "3.10") for c in by_cfg.index):
            reasons.append("zero_sample_criterion_3_9_or_3_10")
            priority += 35

        # Single-branch decisive evidence on PREDICTED
        if any(
            by_cfg.loc[c]["status"] == "PREDICTED" and len(_parse_list(by_cfg.loc[c]["top_candidate_missing_branches"])) > 0
            for c in by_cfg.index
        ):
            reasons.append("single_branch_decisive_predicted")
            priority += 30

        # Prediction changed across V1/V2/V3
        if len(distinct_final) > 1:
            reasons.append(f"final_prediction_sensitive_across_variants ({len(distinct_final)}_states)")
            priority += 25
        elif len(distinct_top1) > 1:
            reasons.append(f"top1_candidate_sensitive_across_variants ({len(distinct_top1)}_candidates)")
            priority += 15

        # Stage 1 Top-2 group selection changed across V1/V2/V3
        if len(distinct_s1) > 1:
            reasons.append("stage1_group_selection_changed_by_enrichment")
            priority += 20

        # Branch disagreement on E22 or E33
        disagree_any = any(
            _disagreement_cause(by_cfg.loc[c]) in ("DIFF_CRITERION_SAME_GROUP", "DIFF_GROUP") for c in by_cfg.index
        )
        if disagree_any:
            reasons.append("sample_rubric_branch_disagreement")
            priority += 15

        # Low margin (< 0.08) on E22
        cm_e22 = e22.get("criterion_margin")
        if cm_e22 is not None and not pd.isna(cm_e22) and float(cm_e22) < 0.08:
            reasons.append(f"low_criterion_margin_E22 ({float(cm_e22):.4f})")
            priority += 10

        # Rare criterion predicted or top-1
        if any(str(by_cfg.loc[c]["top_candidate_criterion_ref"] or "") in rare_refs for c in by_cfg.index):
            reasons.append("rare_criterion_candidate")
            priority += 10

        # NO_MATCH / unusual low similarity
        if any(by_cfg.loc[c]["status"] in ("NO_MATCH", "SKIPPED_NOT_EVENT") for c in by_cfg.index):
            reasons.append("no_match_or_skipped_status")
            priority += 20

        if not reasons:
            reasons.append("stable_baseline_audit_sample")

        desc_txt = str(qinfo.get("description") or "")
        rows.append(
            {
                "priority_score": priority,
                "record_id": str(rid),
                "event_id": int(e11["event_id"]),
                "overlap_category": str(e11["overlap_category"]),
                "title": str(qinfo.get("title") or ""),
                "description_excerpt": desc_txt[:200],
                "format_semantic": str(qinfo.get("format_semantic_json") or "[]"),
                "E11_pred": preds_summary.get("E11", ""),
                "E12_pred": preds_summary.get("E12", ""),
                "E13_pred": preds_summary.get("E13", ""),
                "E21_pred": preds_summary.get("E21", ""),
                "E22_pred": preds_summary.get("E22", ""),
                "E23_pred": preds_summary.get("E23", ""),
                "E31_pred": preds_summary.get("E31", ""),
                "E32_pred": preds_summary.get("E32", ""),
                "E33_pred": preds_summary.get("E33", ""),
                "E22_sample_top1": str(e22.get("stage2_sample_top1") or ""),
                "E22_rubric_top1": str(e22.get("stage2_rubric_top1") or ""),
                "branch_disagreement_any": disagree_any,
                "variant_sensitive": len(distinct_final) > 1 or len(distinct_top1) > 1,
                "E11_E22_E33_top_raw_sim": (
                    f"{e11.get('top_raw_similarity'):.4f} / {e22.get('top_raw_similarity'):.4f} / {e33.get('top_raw_similarity'):.4f}"
                    if all(x is not None and not pd.isna(x) for x in (e11.get("top_raw_similarity"), e22.get("top_raw_similarity"), e33.get("top_raw_similarity")))
                    else ""
                ),
                "E11_E22_E33_criterion_margin": (
                    f"{e11.get('criterion_margin'):.4f} / {e22.get('criterion_margin'):.4f} / {e33.get('criterion_margin'):.4f}"
                    if all(x is not None and not pd.isna(x) for x in (e11.get("criterion_margin"), e22.get("criterion_margin"), e33.get("criterion_margin")))
                    else ""
                ),
                "review_priority_reasons": "; ".join(reasons),
                "human_verified_criterion": "",
                "reviewer_notes": "",
                "review_status": "",
            }
        )

    queue_df = pd.DataFrame(rows).sort_values(
        by=["priority_score", "event_id"], ascending=[False, True]
    ).reset_index(drop=True)
    queue_df.to_csv(run_dir / "human_review_candidates.csv", index=False, encoding="utf-8-sig")
    return queue_df


def run_shadow_analyses(
    *,
    run_dir: Path,
    sample_metadata_path: Path,
) -> Dict[str, Any]:
    """Compute all Part 9, Part 10, and Part 11 unlabeled shadow-evaluation artifacts."""
    preds_df = pd.read_parquet(run_dir / "predictions_all_runs.parquet")
    query_manifest_df = pd.read_csv(run_dir / "query_representation_manifest.csv", dtype=str, keep_default_na=False)

    # 1. metrics_shadow_all_runs.csv (ALL + per overlap cohort) & status_distribution.csv
    shadow_metric_rows: List[Dict[str, Any]] = []
    status_rows: List[Dict[str, Any]] = []
    for cohort_name in OVERLAP_COHORTS:
        c_df = preds_df if cohort_name == "ALL" else preds_df[preds_df["overlap_cohort"] == cohort_name]
        for cfg_id, s_var, r_var in BENCHMARK_GRID:
            sub = c_df[c_df["config_id"] == cfg_id]
            row = _compute_cohort_config_row(sub, cohort_name=cohort_name, cfg_id=cfg_id, s_var=s_var, r_var=r_var)
            shadow_metric_rows.append(row)
            if cohort_name == "ALL":
                status_rows.append(
                    {
                        "config_id": cfg_id,
                        "sample_variant": s_var,
                        "rubric_variant": r_var,
                        "query_count": row["query_count"],
                        "PREDICTED_count": row["predicted_count"],
                        "PREDICTED_rate": row["predicted_rate"],
                        "NEEDS_REVIEW_count": row["needs_review_count"],
                        "NEEDS_REVIEW_rate": row["needs_review_rate"],
                        "NO_MATCH_count": row["no_match_count"],
                        "NO_MATCH_rate": row["no_match_rate"],
                        "SKIPPED_NOT_EVENT_count": row["skipped_not_event_count"],
                        "SKIPPED_NOT_EVENT_rate": row["skipped_not_event_rate"],
                    }
                )
    pd.DataFrame(shadow_metric_rows).to_csv(run_dir / "metrics_shadow_all_runs.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(status_rows).to_csv(run_dir / "status_distribution.csv", index=False, encoding="utf-8-sig")

    # 2. criterion_prediction_distribution.csv & group_prediction_distribution.csv
    crit_dist_rows: List[Dict[str, Any]] = []
    grp_dist_rows: List[Dict[str, Any]] = []
    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        sub = preds_df[preds_df["config_id"] == cfg_id]
        n = max(1, len(sub))
        pred_only = sub[sub["status"] == "PREDICTED"]

        all_crits = sorted(
            set(pred_only["predicted_criterion_ref"].dropna().astype(str))
            | set(sub["top_candidate_criterion_ref"].dropna().astype(str))
        )
        for cref in all_crits:
            pc = int((pred_only["predicted_criterion_ref"].astype(str) == cref).sum())
            tc = int((sub["top_candidate_criterion_ref"].astype(str) == cref).sum())
            crit_dist_rows.append(
                {
                    "config_id": cfg_id,
                    "sample_variant": s_var,
                    "rubric_variant": r_var,
                    "criterion_ref": cref,
                    "predicted_count": pc,
                    "predicted_share_of_all_queries": round(pc / float(n), 6),
                    "top1_candidate_count": tc,
                    "top1_candidate_share": round(tc / float(n), 6),
                }
            )

        all_grps = sorted(
            set(pred_only["predicted_group_id"].dropna().astype(str))
            | set(sub["stage1_fused_top1_group"].dropna().astype(str))
        )
        for gid in all_grps:
            pg = int((pred_only["predicted_group_id"].astype(str) == gid).sum())
            s1g = int((sub["stage1_fused_top1_group"].astype(str) == gid).sum())
            grp_dist_rows.append(
                {
                    "config_id": cfg_id,
                    "sample_variant": s_var,
                    "rubric_variant": r_var,
                    "group_id": gid,
                    "predicted_count": pg,
                    "predicted_share_of_all_queries": round(pg / float(n), 6),
                    "stage1_top1_count": s1g,
                    "stage1_top1_share": round(s1g / float(n), 6),
                }
            )
    pd.DataFrame(crit_dist_rows).to_csv(run_dir / "criterion_prediction_distribution.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(grp_dist_rows).to_csv(run_dir / "group_prediction_distribution.csv", index=False, encoding="utf-8-sig")

    # 3. branch_disagreement.csv (overall + by group + root causes)
    dis_rows: List[Dict[str, Any]] = []
    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        sub = preds_df[preds_df["config_id"] == cfg_id].copy()
        sub["disagreement_cause"] = [_disagreement_cause(r) for _, r in sub.iterrows()]
        groups_to_slice = ["ALL"] + sorted(sub["stage1_fused_top1_group"].dropna().astype(str).unique().tolist())
        for gslice in groups_to_slice:
            sl = sub if gslice == "ALL" else sub[sub["stage1_fused_top1_group"].astype(str) == gslice]
            n = len(sl)
            vc = sl["disagreement_cause"].value_counts().to_dict()
            agree_n = int(vc.get("AGREE", 0))
            diff_same_g = int(vc.get("DIFF_CRITERION_SAME_GROUP", 0))
            diff_g = int(vc.get("DIFF_GROUP", 0))
            miss_s = int(vc.get("MISSING_SAMPLE_REFERENCE", 0))
            miss_r = int(vc.get("MISSING_RUBRIC_CANDIDATE", 0))
            both_n = agree_n + diff_same_g + diff_g
            dis_rows.append(
                {
                    "config_id": cfg_id,
                    "sample_variant": s_var,
                    "rubric_variant": r_var,
                    "group_slice": gslice,
                    "total_records": n,
                    "both_branches_available_denominator": both_n,
                    "agree_count": agree_n,
                    "disagree_same_group_diff_criterion": diff_same_g,
                    "disagree_diff_group": diff_g,
                    "missing_sample_reference": miss_s,
                    "missing_rubric_candidate": miss_r,
                    "disagreement_rate_both_available": round((diff_same_g + diff_g) / float(both_n), 6) if both_n else 0.0,
                    "disagreement_rate_overall": round((n - agree_n) / float(max(1, n)), 6),
                }
            )
    pd.DataFrame(dis_rows).to_csv(run_dir / "branch_disagreement.csv", index=False, encoding="utf-8-sig")

    # 4. variant_sensitivity.csv (+ pairwise 9x9 summary saved as JSON alongside)
    sens_df, pairwise_df = _compute_variant_sensitivity(preds_df)
    sens_df.to_csv(run_dir / "variant_sensitivity.csv", index=False, encoding="utf-8-sig")
    pairwise_df.to_csv(run_dir / "pairwise_config_agreement_9x9.csv", index=False, encoding="utf-8-sig")

    # 5. score_margin_analysis.csv
    score_rows: List[Dict[str, Any]] = []
    metric_cols = (
        "top_raw_similarity",
        "top_raw_sample_similarity",
        "top_raw_rubric_similarity",
        "top_group_score",
        "top_criterion_score",
        "group_margin",
        "criterion_margin",
    )
    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        sub = preds_df[preds_df["config_id"] == cfg_id]
        for mcol in metric_cols:
            st = _dist_stats(sub[mcol])
            score_rows.append(
                {
                    "config_id": cfg_id,
                    "sample_variant": s_var,
                    "rubric_variant": r_var,
                    "metric_name": mcol,
                    **st,
                }
            )
    pd.DataFrame(score_rows).to_csv(run_dir / "score_margin_analysis.csv", index=False, encoding="utf-8-sig")

    # 6. Special analysis: criteria 3.9 and 3.10
    rare_39_310 = _write_rare_criteria_3_9_3_10_analysis(
        preds_df=preds_df, query_manifest_df=query_manifest_df, run_dir=run_dir
    )

    # 7. Human review queue
    queue_df = _build_human_review_candidates(
        preds_df=preds_df,
        query_manifest_df=query_manifest_df,
        sample_metadata_path=sample_metadata_path,
        run_dir=run_dir,
    )

    return {
        "shadow_metrics_rows": len(shadow_metric_rows),
        "human_review_candidates_count": int(len(queue_df)),
        "rare_39_310_summary": rare_39_310,
    }
