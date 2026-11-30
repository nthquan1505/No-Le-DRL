"""Dev-only configuration selection with parsimony tie-breaking and Test-lock enforcement."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.config import VARIANT_TO_PROFILE, canonical_json_sha256


BENCHMARK_GRID: Tuple[Tuple[str, str, str], ...] = (
    ("E11", "V1", "V1"),
    ("E12", "V1", "V2"),
    ("E13", "V1", "V3"),
    ("E21", "V2", "V1"),
    ("E22", "V2", "V2"),
    ("E23", "V2", "V3"),
    ("E31", "V3", "V1"),
    ("E32", "V3", "V2"),
    ("E33", "V3", "V3"),
)

GRID_BY_ID: Dict[str, Tuple[str, str]] = {cid: (sv, rv) for cid, sv, rv in BENCHMARK_GRID}


def rank_dev_configurations(dev_metrics_df: pd.DataFrame) -> Tuple[pd.DataFrame, bool]:
    """Rank E11..E33 deterministically using Dev metrics only, preferring simpler variants on ties."""
    variant_order = {"V1": 1, "V2": 2, "V3": 3}
    df = dev_metrics_df.copy()
    df["parsimony_rank"] = [
        variant_order[str(r["sample_variant"])] + variant_order[str(r["rubric_variant"])]
        for _, r in df.iterrows()
    ]
    df["sort_key"] = [
        (
            round(float(r["correct_auto_rate"]), 6),
            round(float(r["selective_precision"]), 6),
            round(float(r["macro_f1_end_to_end"]), 6),
            -round(float(r["wrong_auto_rate"]), 6),
            round(float(r["auto_coverage"]), 6),
            -round(float(r["needs_review_rate"]), 6),
            -int(r["parsimony_rank"]),
        )
        for _, r in df.iterrows()
    ]
    metric_cols = [
        "correct_auto_rate",
        "selective_precision",
        "macro_f1_end_to_end",
        "wrong_auto_rate",
        "auto_coverage",
        "needs_review_rate",
    ]
    distinct_metric_vectors = len(df[metric_cols].drop_duplicates())
    all_tied = distinct_metric_vectors == 1 and len(df) > 1
    ranked = df.sort_values(by="sort_key", ascending=False).drop(columns=["sort_key"]).reset_index(drop=True)
    return ranked, all_tied


def select_configuration_from_dev(
    *,
    run_dir: Path,
    run_id: str,
    requested_config_id: Optional[str] = None,
    rationale: Optional[str] = None,
) -> Dict[str, Any]:
    """Select ONE configuration using Dev metrics ONLY; reject changes after Locked Test is consumed."""
    test_log_path = run_dir / "locked_test_access_log.json"
    if test_log_path.exists():
        existing_log = json.loads(test_log_path.read_text(encoding="utf-8"))
        raise RuntimeError(
            f"INVALID SELECTION CHANGE: Locked Test was already consumed under config "
            f"{existing_log.get('selected_configuration_id')!r} at {existing_log.get('executed_at_utc')}. "
            "A new independent Test set is required before changing configuration selection."
        )

    dev_metrics_path = run_dir / "metrics_dev_all_runs.csv"
    if not dev_metrics_path.exists():
        raise FileNotFoundError(
            f"Dev metrics not found at {dev_metrics_path}. Run `run-dev` before `select-config`."
        )

    dev_df = pd.read_csv(dev_metrics_path, dtype={"config_id": str, "sample_variant": str, "rubric_variant": str})
    if len(dev_df) != 9:
        raise ValueError(f"Expected 9 Dev configurations in {dev_metrics_path}, found {len(dev_df)}.")

    ranked_df, all_tied = rank_dev_configurations(dev_df)
    top_dev_config = str(ranked_df.iloc[0]["config_id"])

    chosen_id = str(requested_config_id or top_dev_config).strip().upper()
    if chosen_id not in GRID_BY_ID:
        raise ValueError(f"Invalid config_id {chosen_id!r}. Must be one of {sorted(GRID_BY_ID.keys())}.")

    chosen_row = dev_df[dev_df["config_id"] == chosen_id].iloc[0].to_dict()
    s_var, r_var = GRID_BY_ID[chosen_id]

    if rationale:
        full_rationale = rationale.strip()
    elif all_tied:
        full_rationale = (
            f"All 9 Dev configurations (E11-E33) achieved identical Dev metrics because description and format "
            f"fields are empty in the current Sample dataset (V1 == V2 == V3). Per Dev parsimony rule, selected "
            f"{chosen_id} (S-{s_var} / R-{r_var}), matching top Dev ranking."
        )
    else:
        full_rationale = (
            f"Selected {chosen_id} (S-{s_var} / R-{r_var}) based solely on Dev evaluation "
            f"(top Dev candidate: {top_dev_config}): selective_precision={chosen_row['selective_precision']:.4f}, "
            f"auto_coverage={chosen_row['auto_coverage']:.4f}, correct_auto_rate={chosen_row['correct_auto_rate']:.4f}, "
            f"macro_f1_e2e={chosen_row['macro_f1_end_to_end']:.4f}, wrong_auto_rate={chosen_row['wrong_auto_rate']:.4f}."
        )

    snapshot = {k: (None if pd.isna(v) else v) for k, v in chosen_row.items()}
    base_payload = {
        "schema_version": "selected-configuration-v1",
        "run_id": run_id,
        "config_id": chosen_id,
        "sample_variant": s_var,
        "rubric_variant": r_var,
        "sample_profile": VARIANT_TO_PROFILE[s_var],
        "rubric_profile": VARIANT_TO_PROFILE[r_var],
        "selection_source": "dev_only",
        "top_dev_ranked_config": top_dev_config,
        "all_nine_tied_on_dev": bool(all_tied),
        "selected_at_utc": datetime.now(timezone.utc).isoformat(),
        "rationale": full_rationale,
        "dev_metrics_snapshot": snapshot,
    }
    base_payload["selection_sha256"] = canonical_json_sha256(base_payload)

    sel_json_path = run_dir / "selected_configuration.json"
    sel_json_path.write_text(json.dumps(base_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Write configuration_selection.md
    md_lines = [
        "# Configuration Selection (Dev-Only)",
        "",
        f"- **Selected Configuration:** `{chosen_id}` (`S-{s_var}` / `R-{r_var}` -> `{VARIANT_TO_PROFILE[s_var]}` / `{VARIANT_TO_PROFILE[r_var]}`)",
        f"- **Selection Source:** `{base_payload['selection_source']}` (Locked Test never inspected)",
        f"- **Selected At (UTC):** `{base_payload['selected_at_utc']}`",
        f"- **Dev All-9 Exact Tie Detected:** `{all_tied}`",
        f"- **Selection SHA-256:** `{base_payload['selection_sha256']}`",
        "",
        "## Rationale",
        f"{full_rationale}",
        "",
        "## Dev Comparison Table (Ranked)",
        "",
        "| Rank | Config | Sample | Rubric | Selective Precision | Auto Coverage | Correct Auto Rate | Macro F1 (E2E) | Wrong Auto Rate | NEEDS_REVIEW Rate |",
        "|---:|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for rank_idx, (_, r) in enumerate(ranked_df.iterrows(), start=1):
        md_lines.append(
            f"| {rank_idx} | `{r['config_id']}` | `S-{r['sample_variant']}` | `R-{r['rubric_variant']}` | "
            f"{float(r['selective_precision']):.4f} | {float(r['auto_coverage']):.4f} | "
            f"{float(r['correct_auto_rate']):.4f} | {float(r['macro_f1_end_to_end']):.4f} | "
            f"{float(r['wrong_auto_rate']):.4f} | {float(r['needs_review_rate']):.4f} |"
        )

    sel_md_path = run_dir / "configuration_selection.md"
    sel_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return base_payload
