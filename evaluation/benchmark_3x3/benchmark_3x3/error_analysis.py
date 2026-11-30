"""Error analysis table builder preserving gold labels untouched."""

from __future__ import annotations

import json
from typing import Any, Dict, List

import pandas as pd


def _parse_json_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x) for x in val]
    if val is None or (isinstance(val, float) and pd.isna(val)) or val == "":
        return []
    return [str(x) for x in json.loads(str(val))]


def build_error_analysis_rows(
    joined_df: pd.DataFrame,
    queries_df: pd.DataFrame,
    *,
    partition: str,
) -> pd.DataFrame:
    """Inspect all non-correct records (wrong auto predictions + abstentions) with failure attribution."""
    title_map = dict(zip(queries_df["record_id"].astype(str), queries_df["title"].astype(str)))
    rows: List[Dict[str, Any]] = []

    for _, r in joined_df.iterrows():
        status = str(r["status"])
        gold_crit = str(r["gold_criterion_ref"])
        gold_grp = str(r["gold_group_ref"])
        pred_crit = str(r.get("predicted_criterion_ref") or "")
        is_correct_auto = (status == "PREDICTED") and (pred_crit == gold_crit)
        if is_correct_auto:
            continue

        s1_groups = _parse_json_list(r.get("stage1_fused_top2_groups"))
        s2_top5 = _parse_json_list(r.get("top5_fused_criteria"))
        s1_hit = gold_grp in s1_groups
        s2_top1_hit = s2_top5[:1] == [gold_crit]

        if status == "PREDICTED":
            error_category = "WRONG_AUTO_PREDICTION"
        elif status == "NEEDS_REVIEW":
            error_category = "ABSTAIN_NEEDS_REVIEW"
        elif status == "NO_MATCH":
            error_category = "ABSTAIN_NO_MATCH"
        else:
            error_category = "ABSTAIN_SKIPPED_NOT_EVENT"

        if not s1_hit:
            failure_stage = "STAGE1_GROUP_MISS"
        elif not s2_top1_hit:
            failure_stage = "STAGE2_CRITERION_RANKING_ERROR"
        else:
            failure_stage = "DECISION_THRESHOLD_OR_GUARD_ABSTENTION"

        rows.append(
            {
                "partition": partition,
                "config_id": str(r["config_id"]),
                "sample_variant": str(r["sample_variant"]),
                "rubric_variant": str(r["rubric_variant"]),
                "record_id": str(r["record_id"]),
                "source_stt": str(r.get("source_stt") or ""),
                "event_family_id": str(r["event_family_id"]),
                "title": title_map.get(str(r["record_id"]), ""),
                "gold_group_ref": gold_grp,
                "gold_criterion_ref": gold_crit,
                "status": status,
                "predicted_criterion_ref": pred_crit if pred_crit else None,
                "top_candidate_criterion_ref": r.get("top_candidate_criterion_ref"),
                "stage1_fused_top2_groups": r.get("stage1_fused_top2_groups"),
                "stage1_hit_top2": s1_hit,
                "stage2_sample_top1": r.get("stage2_sample_top1"),
                "stage2_rubric_top1": r.get("stage2_rubric_top1"),
                "stage2_top1_hit": s2_top1_hit,
                "branch_agreement": r.get("branch_agreement"),
                "top_raw_sample_similarity": r.get("top_raw_sample_similarity"),
                "top_raw_rubric_similarity": r.get("top_raw_rubric_similarity"),
                "group_margin": r.get("group_margin"),
                "criterion_margin": r.get("criterion_margin"),
                "error_category": error_category,
                "failure_stage": failure_stage,
                "review_reasons_json": r.get("review_reasons_json"),
            }
        )

    return pd.DataFrame(rows)
