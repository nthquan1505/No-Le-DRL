"""Evaluation metrics and confusion matrices preserving all statuses and abstentions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from sklearn.metrics import f1_score, precision_recall_fscore_support


ALL_STATUSES = ("PREDICTED", "NEEDS_REVIEW", "NO_MATCH", "SKIPPED_NOT_EVENT")
ABSTAIN_TOKEN = "__ABSTAIN__"


def _parse_json_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x) for x in val]
    if val is None or (isinstance(val, float) and pd.isna(val)) or val == "":
        return []
    return [str(x) for x in json.loads(str(val))]


def compute_run_metrics(
    *,
    predictions_df: pd.DataFrame,
    gold_df: pd.DataFrame,
    partition: str,
) -> Tuple[Dict[str, Any], pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Compute overall, per-criterion, and confusion matrices for one configuration run.

    Returns:
        (summary_metrics_dict, per_criterion_df, criterion_cm_df, group_cm_df, joined_df)
    """
    joined = predictions_df.merge(
        gold_df[["record_id", "Ma_Muc", "group_ref", "source_stt"]].rename(
            columns={"Ma_Muc": "gold_criterion_ref", "group_ref": "gold_group_ref"}
        ),
        on="record_id",
        how="inner",
        validate="one_to_one",
    )
    if len(joined) != len(predictions_df) or len(joined) != len(gold_df):
        raise ValueError(
            f"Prediction/Gold row count mismatch: preds={len(predictions_df)}, "
            f"gold={len(gold_df)}, joined={len(joined)}"
        )

    n_total = len(joined)
    cfg_id = str(joined["config_id"].iloc[0]) if n_total else ""
    s_var = str(joined["sample_variant"].iloc[0]) if n_total else ""
    r_var = str(joined["rubric_variant"].iloc[0]) if n_total else ""

    status_counts = {st: int((joined["status"] == st).sum()) for st in ALL_STATUSES}
    pred_mask = joined["status"] == "PREDICTED"
    n_pred = int(pred_mask.sum())

    pred_correct_crit = pred_mask & (joined["predicted_criterion_ref"].astype(str) == joined["gold_criterion_ref"].astype(str))
    pred_wrong_crit = pred_mask & (~pred_correct_crit)
    n_correct_auto = int(pred_correct_crit.sum())
    n_wrong_auto = int(pred_wrong_crit.sum())

    pred_correct_group = pred_mask & (joined["predicted_group_id"].astype(str) == joined["gold_group_ref"].astype(str))
    n_correct_group_auto = int(pred_correct_group.sum())

    auto_coverage = n_pred / float(n_total) if n_total else 0.0
    selective_precision = n_correct_auto / float(n_pred) if n_pred else 0.0
    correct_auto_rate = n_correct_auto / float(n_total) if n_total else 0.0
    wrong_auto_rate = n_wrong_auto / float(n_total) if n_total else 0.0
    needs_review_rate = status_counts["NEEDS_REVIEW"] / float(n_total) if n_total else 0.0
    no_match_rate = status_counts["NO_MATCH"] / float(n_total) if n_total else 0.0
    skipped_rate = status_counts["SKIPPED_NOT_EVENT"] / float(n_total) if n_total else 0.0

    group_accuracy_selective = n_correct_group_auto / float(n_pred) if n_pred else 0.0
    group_accuracy_end_to_end = n_correct_group_auto / float(n_total) if n_total else 0.0

    # End-to-end classification metrics (do NOT silently omit abstentions!)
    y_true = joined["gold_criterion_ref"].astype(str).tolist()
    gold_labels = sorted(set(y_true))
    y_pred_e2e = [
        str(r["predicted_criterion_ref"]) if r["status"] == "PREDICTED" and r["predicted_criterion_ref"] else ABSTAIN_TOKEN
        for _, r in joined.iterrows()
    ]

    p_e2e, r_e2e, f1_e2e, sup_e2e = precision_recall_fscore_support(
        y_true, y_pred_e2e, labels=gold_labels, zero_division=0
    )
    macro_f1_e2e = float(f1_score(y_true, y_pred_e2e, labels=gold_labels, average="macro", zero_division=0))
    micro_f1_e2e = float(f1_score(y_true, y_pred_e2e, labels=gold_labels, average="micro", zero_division=0))
    weighted_f1_e2e = float(f1_score(y_true, y_pred_e2e, labels=gold_labels, average="weighted", zero_division=0))

    # Top-1 candidate (un-abstained candidate ranking quality) for diagnostic comparison
    y_top1 = [
        str(r["top_candidate_criterion_ref"]) if r["top_candidate_criterion_ref"] else ABSTAIN_TOKEN
        for _, r in joined.iterrows()
    ]
    top1_macro_f1 = float(f1_score(y_true, y_top1, labels=gold_labels, average="macro", zero_division=0))
    top1_accuracy = (
        sum(1 for yt, yp in zip(y_true, y_top1) if yt == yp) / float(n_total) if n_total else 0.0
    )

    # Selective-only F1 on predicted subset
    if n_pred > 0:
        sub_pred = joined[pred_mask]
        sel_y_true = sub_pred["gold_criterion_ref"].astype(str).tolist()
        sel_y_pred = sub_pred["predicted_criterion_ref"].astype(str).tolist()
        sel_macro_f1 = float(f1_score(sel_y_true, sel_y_pred, labels=gold_labels, average="macro", zero_division=0))
    else:
        sel_macro_f1 = 0.0

    # Rare criterion performance (support <= 5 in this partition)
    rare_f1s = [float(f) for f, s in zip(f1_e2e, sup_e2e) if int(s) <= 5]
    rare_macro_f1_e2e = float(sum(rare_f1s) / len(rare_f1s)) if rare_f1s else None

    # Stage 1 & Stage 2 retrieval diagnostics
    s1_fused_top2_hits = 0
    s1_fused_top1_hits = 0
    s1_sample_top2_hits = 0
    s1_rubric_top2_hits = 0
    s2_fused_top1_hits = 0
    s2_fused_top3_hits = 0
    s2_fused_top5_hits = 0
    s2_fused_mrr_sum = 0.0
    s2_sample_top1_hits = 0
    s2_rubric_top1_hits = 0
    disagree_count = 0
    both_avail_count = 0

    for _, row in joined.iterrows():
        g_crit = str(row["gold_criterion_ref"])
        g_grp = str(row["gold_group_ref"])

        s1_f = _parse_json_list(row["stage1_fused_top2_groups"])
        s1_s = _parse_json_list(row["stage1_sample_top2_groups"])
        s1_r = _parse_json_list(row["stage1_rubric_top2_groups"])
        if g_grp in s1_f:
            s1_fused_top2_hits += 1
        if str(row.get("stage1_fused_top1_group") or "") == g_grp:
            s1_fused_top1_hits += 1
        if g_grp in s1_s:
            s1_sample_top2_hits += 1
        if g_grp in s1_r:
            s1_rubric_top2_hits += 1

        s2_f = _parse_json_list(row["top5_fused_criteria"])
        if s2_f[:1] == [g_crit]:
            s2_fused_top1_hits += 1
        if g_crit in s2_f[:3]:
            s2_fused_top3_hits += 1
        if g_crit in s2_f[:5]:
            s2_fused_top5_hits += 1
            s2_fused_mrr_sum += 1.0 / (s2_f[:5].index(g_crit) + 1)

        if str(row.get("stage2_sample_top1") or "") == g_crit:
            s2_sample_top1_hits += 1
        if str(row.get("stage2_rubric_top1") or "") == g_crit:
            s2_rubric_top1_hits += 1

        ba = row.get("branch_agreement")
        if ba is not None and not (isinstance(ba, float) and pd.isna(ba)):
            both_avail_count += 1
            if ba is False or str(ba).lower() == "false":
                disagree_count += 1

    # Per-criterion breakdown
    per_crit_rows: List[Dict[str, Any]] = []
    for idx, lbl in enumerate(gold_labels):
        crit_mask = joined["gold_criterion_ref"].astype(str) == lbl
        crit_sub = joined[crit_mask]
        c_sup = int(len(crit_sub))
        c_pred = int((crit_sub["status"] == "PREDICTED").sum())
        c_corr_auto = int(
            ((crit_sub["status"] == "PREDICTED") & (crit_sub["predicted_criterion_ref"].astype(str) == lbl)).sum()
        )
        c_top1_hits = int((crit_sub["top_candidate_criterion_ref"].astype(str) == lbl).sum())
        per_crit_rows.append(
            {
                "partition": partition,
                "config_id": cfg_id,
                "criterion_ref": lbl,
                "support": c_sup,
                "predicted_count": c_pred,
                "correct_auto_count": c_corr_auto,
                "wrong_auto_count": c_pred - c_corr_auto,
                "needs_review_count": int((crit_sub["status"] == "NEEDS_REVIEW").sum()),
                "no_match_count": int((crit_sub["status"] == "NO_MATCH").sum()),
                "precision_e2e": round(float(p_e2e[idx]), 6),
                "recall_e2e": round(float(r_e2e[idx]), 6),
                "f1_e2e": round(float(f1_e2e[idx]), 6),
                "auto_coverage": round(c_pred / float(c_sup), 6) if c_sup else 0.0,
                "selective_precision": round(c_corr_auto / float(c_pred), 6) if c_pred else None,
                "top1_candidate_recall": round(c_top1_hits / float(c_sup), 6) if c_sup else 0.0,
            }
        )
    per_criterion_df = pd.DataFrame(per_crit_rows)

    # Criterion-level confusion matrix (Gold rows x [Predicted labels + __ABSTAIN__])
    pred_cols = sorted(set(gold_labels) | set(y_pred_e2e))
    crit_cm_df = pd.crosstab(
        pd.Series(y_true, name="gold_criterion_ref"),
        pd.Series(y_pred_e2e, name="predicted_criterion_or_status"),
        dropna=False,
    ).reindex(index=gold_labels, columns=pred_cols, fill_value=0)

    # Group-level confusion matrix
    g_true = joined["gold_group_ref"].astype(str).tolist()
    g_pred = [
        str(r["predicted_group_id"]) if r["status"] == "PREDICTED" and r["predicted_group_id"] else ABSTAIN_TOKEN
        for _, r in joined.iterrows()
    ]
    g_labels = sorted(set(g_true))
    g_cols = sorted(set(g_labels) | set(g_pred))
    group_cm_df = pd.crosstab(
        pd.Series(g_true, name="gold_group_ref"),
        pd.Series(g_pred, name="predicted_group_or_status"),
        dropna=False,
    ).reindex(index=g_labels, columns=g_cols, fill_value=0)

    # Criterion F1 std (stability across criteria)
    f1_series = [float(x) for x in f1_e2e]
    f1_std = float(pd.Series(f1_series).std(ddof=0)) if f1_series else 0.0

    summary: Dict[str, Any] = {
        "partition": partition,
        "config_id": cfg_id,
        "sample_variant": s_var,
        "rubric_variant": r_var,
        "total_records": n_total,
        "predicted_count": n_pred,
        "needs_review_count": status_counts["NEEDS_REVIEW"],
        "no_match_count": status_counts["NO_MATCH"],
        "skipped_not_event_count": status_counts["SKIPPED_NOT_EVENT"],
        "correct_auto_count": n_correct_auto,
        "wrong_auto_count": n_wrong_auto,
        "selective_precision": round(selective_precision, 6),
        "auto_coverage": round(auto_coverage, 6),
        "correct_auto_rate": round(correct_auto_rate, 6),
        "wrong_auto_rate": round(wrong_auto_rate, 6),
        "needs_review_rate": round(needs_review_rate, 6),
        "no_match_rate": round(no_match_rate, 6),
        "skipped_rate": round(skipped_rate, 6),
        "macro_f1_end_to_end": round(macro_f1_e2e, 6),
        "micro_f1_end_to_end": round(micro_f1_e2e, 6),
        "weighted_f1_end_to_end": round(weighted_f1_e2e, 6),
        "selective_macro_f1": round(sel_macro_f1, 6),
        "rare_criterion_macro_f1_e2e": round(rare_macro_f1_e2e, 6) if rare_macro_f1_e2e is not None else None,
        "criterion_f1_std_e2e": round(f1_std, 6),
        "top1_candidate_accuracy": round(top1_accuracy, 6),
        "top1_candidate_macro_f1": round(top1_macro_f1, 6),
        "group_accuracy_selective": round(group_accuracy_selective, 6),
        "group_accuracy_end_to_end": round(group_accuracy_end_to_end, 6),
        "stage1_fused_top1_group_acc": round(s1_fused_top1_hits / float(n_total), 6) if n_total else 0.0,
        "stage1_fused_top2_group_recall": round(s1_fused_top2_hits / float(n_total), 6) if n_total else 0.0,
        "stage1_sample_top2_group_recall": round(s1_sample_top2_hits / float(n_total), 6) if n_total else 0.0,
        "stage1_rubric_top2_group_recall": round(s1_rubric_top2_hits / float(n_total), 6) if n_total else 0.0,
        "stage2_fused_top1_recall": round(s2_fused_top1_hits / float(n_total), 6) if n_total else 0.0,
        "stage2_fused_top3_recall": round(s2_fused_top3_hits / float(n_total), 6) if n_total else 0.0,
        "stage2_fused_top5_recall": round(s2_fused_top5_hits / float(n_total), 6) if n_total else 0.0,
        "stage2_fused_mrr_at5": round(s2_fused_mrr_sum / float(n_total), 6) if n_total else 0.0,
        "stage2_sample_top1_acc": round(s2_sample_top1_hits / float(n_total), 6) if n_total else 0.0,
        "stage2_rubric_top1_acc": round(s2_rubric_top1_hits / float(n_total), 6) if n_total else 0.0,
        "branch_disagreement_rate": round(disagree_count / float(both_avail_count), 6) if both_avail_count else 0.0,
        "verified_negative_examples": 0,
        "no_match_specificity": None,
    }
    return summary, per_criterion_df, crit_cm_df, group_cm_df, joined
