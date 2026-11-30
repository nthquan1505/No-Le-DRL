"""Source Sample dataset loader preserving exact row identity and string `Ma_Muc` labels."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig


def _clean_str(val: Any) -> str:
    if val is None or pd.isna(val):
        return ""
    return str(val).strip()


def load_sample_dataset(loaded_cfg: LoadedBenchmarkConfig) -> pd.DataFrame:
    """Load Sample CSV strictly with dtype=str so labels like '3.10' are never coerced to floats."""
    csv_path: Path = loaded_cfg.resolved_paths["sample_dataset"]
    cols_cfg: Dict[str, Any] = loaded_cfg.raw["dataset"]["columns"]

    raw_df = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    id_col = cols_cfg["record_id"]
    title_col = cols_cfg["title"]
    label_col = cols_cfg["label"]

    for req in (id_col, title_col, label_col):
        if req not in raw_df.columns:
            raise KeyError(f"Required column {req!r} not found in {csv_path}")

    desc_col = cols_cfg.get("description")
    fmt_col = cols_cfg.get("format")
    org_col = cols_cfg.get("organizer")
    role_col = cols_cfg.get("role")
    post_id_col = cols_cfg.get("source_post_id")
    url_col = cols_cfg.get("source_url")
    reg_url_col = cols_cfg.get("registration_url")
    date_col = cols_cfg.get("event_date")
    sem_col = cols_cfg.get("semester")
    fam_col = cols_cfg.get("event_family_id")

    def opt_series(col_name: Optional[str]) -> list[str]:
        if col_name and col_name in raw_df.columns:
            return [_clean_str(v) for v in raw_df[col_name]]
        return [""] * len(raw_df)

    source_stts = [_clean_str(v) for v in raw_df[id_col]]
    if len(set(source_stts)) != len(source_stts) or any(not s for s in source_stts):
        # Deterministic unique fallback if an external CSV has empty/duplicate IDs
        record_ids = [
            f"row_{idx + 1:04d}_{stt}" if stt else f"row_{idx + 1:04d}"
            for idx, stt in enumerate(source_stts)
        ]
    else:
        record_ids = [f"activities_sample_stt_{s}" for s in source_stts]

    canonical_df = pd.DataFrame(
        {
            "record_id": record_ids,
            "source_stt": source_stts,
            "csv_row_index": list(range(len(raw_df))),
            "source_row_index": [i + 1 for i in range(len(raw_df))],
            "title": [_clean_str(v) for v in raw_df[title_col]],
            "description": opt_series(desc_col),
            "format": opt_series(fmt_col),
            "Ma_Muc": [_clean_str(v) for v in raw_df[label_col]],
            "organizer": opt_series(org_col),
            "role": opt_series(role_col),
            "source_post_id": opt_series(post_id_col),
            "source_url": opt_series(url_col),
            "registration_url": opt_series(reg_url_col),
            "event_date": opt_series(date_col),
            "semester": opt_series(sem_col),
            "provided_event_family_id": opt_series(fam_col),
        }
    )
    return canonical_df
