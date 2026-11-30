"""Grouped stratified Train / Dev / Locked Test splitting with frozen manifest hashing."""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.integrity import sha256_file


PARTITIONS = ("train", "dev", "test")


def _majority_label_for_family(labels: List[str]) -> str:
    counts: Dict[str, int] = {}
    for lbl in labels:
        counts[lbl] = counts.get(lbl, 0) + 1
    # Sort by highest count, then rarest-friendly deterministic string order
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def create_grouped_stratified_split(
    family_df: pd.DataFrame,
    *,
    train_ratio: float = 0.70,
    dev_ratio: float = 0.15,
    test_ratio: float = 0.15,
    random_seed: int = 42,
    group_column: str = "event_family_id",
    stratify_column: str = "Ma_Muc",
) -> pd.DataFrame:
    """Assign each `event_family_id` atomically to train / dev / test with per-stratum balance."""
    if abs((train_ratio + dev_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("Split ratios must sum to 1.0")
    if len(family_df) == 0:
        raise ValueError("Cannot split an empty primary cohort.")

    ratios = {"train": float(train_ratio), "dev": float(dev_ratio), "test": float(test_ratio)}
    rng = random.Random(int(random_seed))

    # Build family metadata units sorted deterministically
    fam_groups: Dict[str, Dict[str, Any]] = {}
    for fid, grp in family_df.groupby(group_column, sort=True):
        labels = grp[stratify_column].astype(str).tolist()
        fam_groups[str(fid)] = {
            "family_id": str(fid),
            "size": int(len(grp)),
            "stratum": _majority_label_for_family(labels),
        }

    # Group families by stratum, process rarest strata first
    by_stratum: Dict[str, List[Dict[str, Any]]] = {}
    for info in fam_groups.values():
        by_stratum.setdefault(info["stratum"], []).append(info)

    ordered_strata = sorted(
        by_stratum.keys(),
        key=lambda s: (len(by_stratum[s]), sum(x["size"] for x in by_stratum[s]), s),
    )

    fam_to_split: Dict[str, str] = {}
    global_counts = {"train": 0, "dev": 0, "test": 0}
    total_records = int(len(family_df))

    for stratum in ordered_strata:
        units = list(by_stratum[stratum])
        rng.shuffle(units)
        # Keep deterministic stability for equal-random draws while keeping giant families placed cleanly
        units.sort(key=lambda u: -u["size"])

        n_fam = len(units)
        stratum_total = sum(u["size"] for u in units)

        if n_fam == 1:
            fam_to_split[units[0]["family_id"]] = "train"
            global_counts["train"] += units[0]["size"]
            continue

        if n_fam == 2:
            # Put larger unit in train so Sample retrieval retains exemplar; second in dev (or test if dev ahead)
            fam_to_split[units[0]["family_id"]] = "train"
            global_counts["train"] += units[0]["size"]
            second_part = "dev" if (global_counts["dev"] / max(1, total_records)) <= ratios["dev"] else "test"
            fam_to_split[units[1]["family_id"]] = second_part
            global_counts[second_part] += units[1]["size"]
            continue

        stratum_counts = {"train": 0, "dev": 0, "test": 0}
        stratum_fams = {"train": 0, "dev": 0, "test": 0}
        for idx, unit in enumerate(units):
            remaining = n_fam - idx
            missing_core = [p for p in ("train", "dev", "test") if stratum_fams[p] == 0]
            if missing_core and remaining <= len(missing_core):
                # Guarantee >=1 family in dev & test whenever n_families >= 3
                chosen = missing_core[0] if "train" not in missing_core else "train"
            else:
                def score_partition(p: str) -> Tuple[float, float, int]:
                    s_target = max(1e-6, ratios[p] * stratum_total)
                    g_target = max(1e-6, ratios[p] * total_records)
                    s_deficit = (s_target - (stratum_counts[p] + unit["size"] * 0.5)) / s_target
                    g_deficit = (g_target - global_counts[p]) / g_target
                    priority = 2 if p == "train" else (1 if p == "dev" else 0)
                    return (round(s_deficit, 6), round(g_deficit, 6), priority)

                chosen = max(PARTITIONS, key=score_partition)

            fam_to_split[unit["family_id"]] = chosen
            stratum_counts[chosen] += unit["size"]
            stratum_fams[chosen] += 1
            global_counts[chosen] += unit["size"]

    out = family_df.copy()
    out["split"] = [fam_to_split[str(fid)] for fid in out[group_column]]
    out["random_seed"] = int(random_seed)
    return out


def write_split_manifest(split_df: pd.DataFrame, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "record_id",
        "source_stt",
        "source_row_index",
        "event_family_id",
        "split",
        "Ma_Muc",
        "group_ref",
        "title",
        "description",
        "format",
        "organizer",
        "role",
        "normalized_title",
        "canonical_stem",
        "family_size",
        "mapping_method",
        "review_status",
        "random_seed",
    ]
    out = split_df.copy()
    for c in cols:
        if c not in out.columns:
            out[c] = ""
    out[cols].to_csv(output_path, index=False, encoding="utf-8-sig")
    return output_path


def freeze_split_manifest(
    *,
    run_dir: Path,
    sample_dataset_path: Path,
    event_family_mapping_path: Path,
    split_manifest_path: Path,
    split_df: pd.DataFrame,
    random_seed: int,
) -> Path:
    """Persist immutable SHA-256 lock record after leakage checks pass."""
    lock_payload = {
        "schema_version": "split-manifest-lock-v1",
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        "random_seed": int(random_seed),
        "sample_dataset_path": str(sample_dataset_path),
        "sample_dataset_sha256": sha256_file(sample_dataset_path),
        "event_family_mapping_sha256": sha256_file(event_family_mapping_path),
        "split_manifest_sha256": sha256_file(split_manifest_path),
        "partition_counts": split_df["split"].value_counts().to_dict(),
        "partition_family_counts": split_df.groupby("split")["event_family_id"].nunique().to_dict(),
        "total_primary_records": int(len(split_df)),
        "total_event_families": int(split_df["event_family_id"].nunique()),
    }
    lock_path = run_dir / "split_manifest_lock.json"
    lock_path.write_text(json.dumps(lock_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return lock_path


def load_and_verify_frozen_split(
    *,
    frozen_run_dir: Path,
    sample_dataset_path: Path,
    current_family_mapping_path: Optional[Path] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Verify frozen split hashes against current dataset & family mapping before reuse."""
    lock_path = frozen_run_dir / "split_manifest_lock.json"
    manifest_path = frozen_run_dir / "split_manifest.csv"
    fam_path = frozen_run_dir / "event_family_mapping.csv"

    for req in (lock_path, manifest_path, fam_path):
        if not req.exists():
            raise FileNotFoundError(f"Frozen split artifact missing: {req}")

    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    cur_data_sha = sha256_file(sample_dataset_path)
    if cur_data_sha != lock["sample_dataset_sha256"]:
        raise ValueError(
            "Frozen split reuse rejected: source dataset SHA-256 changed "
            f"(expected {lock['sample_dataset_sha256']}, got {cur_data_sha}). "
            "Create a new split and new run ID for modified datasets."
        )

    cur_manifest_sha = sha256_file(manifest_path)
    if cur_manifest_sha != lock["split_manifest_sha256"]:
        raise ValueError(
            "Frozen split reuse rejected: frozen split_manifest.csv SHA-256 mismatch "
            f"(expected {lock['split_manifest_sha256']}, got {cur_manifest_sha})."
        )

    fam_to_check = current_family_mapping_path if current_family_mapping_path is not None else fam_path
    cur_fam_sha = sha256_file(fam_to_check)
    if cur_fam_sha != lock["event_family_mapping_sha256"]:
        raise ValueError(
            "Frozen split reuse rejected: event_family_mapping.csv SHA-256 changed "
            f"(expected {lock['event_family_mapping_sha256']}, got {cur_fam_sha}). "
            "Rebuild split cleanly under a new run."
        )

    split_df = pd.read_csv(manifest_path, dtype=str, keep_default_na=False)
    return split_df, lock


def write_split_summary_md(
    output_path: Path,
    *,
    split_df: pd.DataFrame,
    excluded_df: pd.DataFrame,
    event_matchable_refs: List[str],
    zero_support_refs: List[str],
    random_seed: int,
) -> Path:
    total = max(1, len(split_df))
    part_counts = split_df["split"].value_counts().to_dict()
    fam_counts = split_df.groupby("split")["event_family_id"].nunique().to_dict()

    lines = [
        "# Split Summary",
        "",
        f"- **Random Seed:** `{random_seed}`",
        f"- **Primary Cohort Records:** {len(split_df)}",
        f"- **Excluded Records:** {len(excluded_df)}",
        f"- **Distinct Event Families (Primary Cohort):** {split_df['event_family_id'].nunique()}",
        "",
        "## Partition Totals",
        "",
        "| Partition | Records | Share | Distinct Event Families |",
        "|---|---:|---:|---:|",
    ]
    for p in PARTITIONS:
        rc = int(part_counts.get(p, 0))
        fc = int(fam_counts.get(p, 0))
        lines.append(f"| `{p}` | {rc} | {rc / total:.1%} | {fc} |")

    lines.extend(
        [
            "",
            "## Per-Criterion Breakdown (Records / Distinct Families)",
            "",
            "| `Ma_Muc` | Group | Total Records | Total Families | Train (Rec / Fam) | Dev (Rec / Fam) | Test (Rec / Fam) | Note |",
            "|---|---|---:|---:|---:|---:|---:|---|",
        ]
    )

    for ref in sorted(set(event_matchable_refs) | set(split_df["Ma_Muc"].astype(str))):
        sub = split_df[split_df["Ma_Muc"].astype(str) == ref]
        if len(sub) == 0:
            lines.append(f"| `{ref}` | - | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 | zero_sample_support_in_dataset |")
            continue
        grp = str(sub["group_ref"].iloc[0])
        tot_r = len(sub)
        tot_f = int(sub["event_family_id"].nunique())
        cells = []
        for p in PARTITIONS:
            ps = sub[sub["split"] == p]
            cells.append(f"{len(ps)} / {int(ps['event_family_id'].nunique())}")
        note = "single_family_rare_class" if tot_f == 1 else ("two_family_rare_class" if tot_f == 2 else "ok")
        lines.append(f"| `{ref}` | `{grp}` | {tot_r} | {tot_f} | {cells[0]} | {cells[1]} | {cells[2]} | {note} |")

    if zero_support_refs:
        lines.extend(
            [
                "",
                "## Zero-Support Rubric v2 `event_matchable: true` Criteria",
                f"- Criteria with 0 rows in current dataset: `{', '.join(zero_support_refs)}`",
            ]
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path
