"""Primary evaluation cohort selection driven dynamically by Rubric v2."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
import yaml


@dataclass(frozen=True)
class CohortBuildResult:
    """Separated primary evaluation cohort and out-of-scope exclusion records."""

    primary_df: pd.DataFrame
    excluded_df: pd.DataFrame
    rubric_criteria_map: Dict[str, Dict[str, Any]]
    event_matchable_refs: List[str]
    zero_support_matchable_refs: List[str]


def load_rubric_v2_criteria_map(rubric_yaml_path: Path) -> Dict[str, Dict[str, Any]]:
    """Parse Rubric v2 criteria cleanly with string `ref` keys (supports v2 list or v1 dict)."""
    raw = yaml.safe_load(rubric_yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {rubric_yaml_path}")

    criteria_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw.get("criteria"), list):
        for c in raw["criteria"]:
            if isinstance(c, dict) and c.get("ref") is not None:
                ref = str(c["ref"]).strip()
                criteria_map[ref] = {
                    "criterion_ref": ref,
                    "group_ref": str(c.get("group_ref") or "").strip(),
                    "tieu_chi_ref": str(c.get("tieu_chi_ref") or "").strip(),
                    "official_name": str(c.get("official_name") or c.get("official_text") or ref),
                    "event_matchable": c.get("event_matchable"),
                }
    elif isinstance(raw.get("items"), dict):
        for item in raw["items"].values():
            if isinstance(item, dict) and item.get("ref") is not None:
                ref = str(item["ref"]).strip()
                criteria_map[ref] = {
                    "criterion_ref": ref,
                    "group_ref": str(item.get("group") or "").strip(),
                    "tieu_chi_ref": str(item.get("tieu_chi") or "").strip(),
                    "official_name": str(item.get("name") or item.get("official_text") or ref),
                    "event_matchable": item.get("event_matchable"),
                }
    else:
        raise ValueError(f"Unsupported rubric schema in {rubric_yaml_path}")

    return criteria_map


def build_primary_cohort(
    sample_df: pd.DataFrame,
    rubric_yaml_path: Path,
) -> CohortBuildResult:
    """Partition Sample dataset into Rubric v2 `event_matchable: true` cohort and exclusions."""
    criteria_map = load_rubric_v2_criteria_map(rubric_yaml_path)
    matchable_refs = sorted([ref for ref, info in criteria_map.items() if info.get("event_matchable") is True])

    primary_rows: List[Dict[str, Any]] = []
    excluded_rows: List[Dict[str, Any]] = []

    for _, row in sample_df.iterrows():
        rec = row.to_dict()
        label = str(rec.get("Ma_Muc") or "").strip()
        title = str(rec.get("title") or "").strip()
        desc = str(rec.get("description") or "").strip()

        if not label:
            rec["group_ref"] = ""
            rec["exclusion_reason"] = "missing_or_invalid_label"
            excluded_rows.append(rec)
            continue

        info = criteria_map.get(label)
        if info is None:
            rec["group_ref"] = ""
            rec["exclusion_reason"] = "absent_from_rubric_v2"
            excluded_rows.append(rec)
            continue

        em = info.get("event_matchable")
        rec["group_ref"] = info["group_ref"]
        if em is False:
            rec["exclusion_reason"] = "event_matchable_false"
            excluded_rows.append(rec)
            continue
        if em is None:
            rec["exclusion_reason"] = "event_matchable_null"
            excluded_rows.append(rec)
            continue
        if em is not True:
            rec["exclusion_reason"] = f"event_matchable_unexpected ({em!r})"
            excluded_rows.append(rec)
            continue

        if not title and not desc:
            rec["exclusion_reason"] = "empty_or_non_event_text"
            excluded_rows.append(rec)
            continue

        primary_rows.append(rec)

    primary_df = pd.DataFrame(primary_rows)
    excluded_df = pd.DataFrame(excluded_rows)

    observed_labels = set(primary_df["Ma_Muc"].astype(str)) if len(primary_df) else set()
    zero_support = sorted([ref for ref in matchable_refs if ref not in observed_labels])

    return CohortBuildResult(
        primary_df=primary_df,
        excluded_df=excluded_df,
        rubric_criteria_map=criteria_map,
        event_matchable_refs=matchable_refs,
        zero_support_matchable_refs=zero_support,
    )


def write_cohort_exclusion_report(excluded_df: pd.DataFrame, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "record_id",
        "source_stt",
        "source_row_index",
        "Ma_Muc",
        "group_ref",
        "title",
        "organizer",
        "role",
        "exclusion_reason",
    ]
    out = excluded_df.copy()
    for c in cols:
        if c not in out.columns:
            out[c] = ""
    out[cols].to_csv(output_path, index=False, encoding="utf-8-sig")
    return output_path
