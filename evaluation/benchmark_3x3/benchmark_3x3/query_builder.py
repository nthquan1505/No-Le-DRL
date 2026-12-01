"""Deterministic, label-free V1 / V2 / V3 query construction and gold-label separation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd

from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    extract_activity_format_tokens,
)
from evaluation.benchmark_3x3.benchmark_3x3.config import VARIANT_TO_PROFILE


FORBIDDEN_QUERY_COLUMNS = frozenset(
    {
        "Ma_Muc",
        "criterion_ref",
        "criterion_key",
        "group_id",
        "group_ref",
        "Tieu_Chi_Quy_Che",
        "Vai_Tro",
        "Diem_Toi_Da",
        "gold_label",
        "label",
    }
)

QUERY_TABLE_COLUMNS = [
    "record_id",
    "event_family_id",
    "title",
    "description",
    "format",
    "query_text_V1",
    "query_text_V2",
    "query_text_V3",
]

GOLD_TABLE_COLUMNS = [
    "record_id",
    "event_family_id",
    "source_stt",
    "Ma_Muc",
    "group_ref",
]


def row_to_sanitized_event_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    """Build sanitized event dictionary containing ZERO gold labels, roles, or rubric text."""
    return {
        "event_id": str(row.get("record_id") or ""),
        "title": str(row.get("title") or ""),
        "description": str(row.get("description") or ""),
        "format": extract_activity_format_tokens({"format": row.get("format") or ""}),
    }


def serialize_query_variants(row: Dict[str, Any]) -> Dict[str, str]:
    """Serialize V1, V2, V3 deterministically using production `build_classification_profile_text`."""
    sanitized = row_to_sanitized_event_dict(row)
    out: Dict[str, str] = {}
    for variant, profile in VARIANT_TO_PROFILE.items():
        out[variant] = build_classification_profile_text(
            sanitized,
            profile=profile,
            query_prefix="query: ",
        )
    return out


def assert_queries_contain_no_labels(df: pd.DataFrame) -> None:
    forbidden_present = [c for c in df.columns if c in FORBIDDEN_QUERY_COLUMNS]
    if forbidden_present:
        raise ValueError(
            f"Gold-label isolation violation: forbidden columns present in query dataframe: {forbidden_present}"
        )


def build_partition_queries_and_gold(partition_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Split a partition into label-free inference queries and isolated gold-label truth."""
    query_rows: List[Dict[str, Any]] = []
    gold_rows: List[Dict[str, Any]] = []

    for _, row in partition_df.iterrows():
        rec = row.to_dict()
        qtexts = serialize_query_variants(rec)
        query_rows.append(
            {
                "record_id": str(rec["record_id"]),
                "event_family_id": str(rec["event_family_id"]),
                "title": str(rec.get("title") or ""),
                "description": str(rec.get("description") or ""),
                "format": str(rec.get("format") or ""),
                "query_text_V1": qtexts["V1"],
                "query_text_V2": qtexts["V2"],
                "query_text_V3": qtexts["V3"],
            }
        )
        gold_rows.append(
            {
                "record_id": str(rec["record_id"]),
                "event_family_id": str(rec["event_family_id"]),
                "source_stt": str(rec.get("source_stt") or ""),
                "Ma_Muc": str(rec["Ma_Muc"]),
                "group_ref": str(rec.get("group_ref") or ""),
            }
        )

    queries_df = pd.DataFrame(query_rows, columns=QUERY_TABLE_COLUMNS)
    gold_df = pd.DataFrame(gold_rows, columns=GOLD_TABLE_COLUMNS)
    assert_queries_contain_no_labels(queries_df)
    return queries_df, gold_df


def write_partition_query_and_gold_files(
    *,
    split_df: pd.DataFrame,
    run_dir: Path,
) -> Dict[str, Any]:
    """Write dev_queries.csv, dev_gold_labels.csv, test_queries.csv, test_gold_labels.csv."""
    audit_stats: Dict[str, Any] = {}
    for partition in ("dev", "test"):
        sub = split_df[split_df["split"] == partition].copy().reset_index(drop=True)
        qdf, gdf = build_partition_queries_and_gold(sub)
        q_path = run_dir / f"{partition}_queries.csv"
        g_path = run_dir / f"{partition}_gold_labels.csv"
        qdf.to_csv(q_path, index=False, encoding="utf-8-sig")
        gdf.to_csv(g_path, index=False, encoding="utf-8-sig")

        n = max(1, len(qdf))
        desc_non_empty = int(qdf["description"].astype(str).str.strip().ne("").sum())
        fmt_non_empty = int(qdf["format"].astype(str).str.strip().ne("").sum())
        v1_eq_v2 = int((qdf["query_text_V1"] == qdf["query_text_V2"]).sum())
        v1_eq_v3 = int((qdf["query_text_V1"] == qdf["query_text_V3"]).sum())
        v2_eq_v3 = int((qdf["query_text_V2"] == qdf["query_text_V3"]).sum())

        audit_stats[partition] = {
            "count": int(len(qdf)),
            "description_non_empty": desc_non_empty,
            "format_non_empty": fmt_non_empty,
            "v1_eq_v2_count": v1_eq_v2,
            "v1_eq_v3_count": v1_eq_v3,
            "v2_eq_v3_count": v2_eq_v3,
            "v1_eq_v2_rate": v1_eq_v2 / float(n),
            "v1_eq_v3_rate": v1_eq_v3 / float(n),
        }

    return audit_stats


def write_query_representation_audit_md(
    output_path: Path,
    *,
    audit_stats: Dict[str, Any],
    dev_queries_df: pd.DataFrame,
) -> Path:
    lines = [
        "# Query Representation & Leakage Audit",
        "",
        "## Variant Definitions",
        "- **V1 (`title`):** `query: {title}`",
        "- **V2 (`title_description`):** `query: {title} {description}`",
        "- **V3 (`title_description_format`):** `query: {title}. Hình thức: {format}. {description}`",
        "",
        "## Rules Enforced",
        "- Missing `description` or `format` fields are NEVER synthesized or imputed.",
        "- Gold labels (`Ma_Muc`), rubric criterion names (`Tieu_Chi_Quy_Che`), and roles (`Vai_Tro`) are strictly excluded from query tables and query text.",
        "- Production Sample corpus embeddings remain title-only (asymmetry documented; corpus is not re-encoded).",
        "",
        "## Field Availability & Variant Differentiation",
        "",
        "| Partition | Records | Desc Non-Empty | Format Non-Empty | V1 == V2 Count | V1 == V3 Count | V2 == V3 Count |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for p in ("dev", "test"):
        st = audit_stats[p]
        lines.append(
            f"| `{p}` | {st['count']} | {st['description_non_empty']} | {st['format_non_empty']} | "
            f"{st['v1_eq_v2_count']} | {st['v1_eq_v3_count']} | {st['v2_eq_v3_count']} |"
        )

    dev_st = audit_stats["dev"]
    if dev_st["description_non_empty"] == 0 and dev_st["format_non_empty"] == 0:
        lines.extend(
            [
                "",
                "## Empirical Degeneracy Disclosure (Current Dataset)",
                "- Both `description` and `format` have **0% coverage** in the current Sample CSV (`data/raw/activities_sample.csv`).",
                "- Therefore, for this dataset, `query_text_V1 == query_text_V2 == query_text_V3` for 100% of Dev and Test records.",
                "- All nine configurations (`E11`..`E33`) are still executed for methodological completeness, while empirical V1 vs V2 vs V3 comparison awaits a labeled dataset with populated descriptions/formats.",
            ]
        )

    lines.extend(["", "## Sample Serialized Queries (First 3 Dev Records, Gold-Label-Free)", ""])
    for _, row in dev_queries_df.head(3).iterrows():
        lines.extend(
            [
                f"- **`{row['record_id']}`**",
                f"  - V1: `{row['query_text_V1']}`",
                f"  - V2: `{row['query_text_V2']}`",
                f"  - V3: `{row['query_text_V3']}`",
            ]
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path
