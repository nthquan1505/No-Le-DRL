"""Phase 2: Create leakage-safe family-grouped splits and audit historical exposure.

Strictly blinds Locked Test rows (never prints Locked Test titles/descriptions).
Couples Cohort 1 (crawled real-event verified corpus) and Cohort 2 (official 900-row
Sample corpus) over the unified event_family_id graph so ZERO Locked Test families can
ever enter Sample retrieval indexes or Rubric anchors.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set

import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.benchmark_3x3.benchmark_3x3.splitting import create_grouped_stratified_split
from src.classification.data.loaders import sha256_file

EXP_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
ARTIFACTS_DIR = EXP_DIR / "artifacts"
RANDOM_SEED = 42


def main() -> None:
    prov_df = pd.read_csv(EXP_DIR / "label_provenance_manifest.csv", dtype=str, keep_default_na=False)
    id_df = pd.read_csv(EXP_DIR / "identity_matching_audit.csv", dtype=str, keep_default_na=False)
    fam_df = pd.read_csv(EXP_DIR / "event_family_audit.csv", dtype=str, keep_default_na=False)
    hist_split_df = pd.read_csv(
        PROJECT_ROOT / "outputs" / "benchmark_3x3_v2" / "runs" / "2026-11-29_rubricv2_samplecurrent_seed42" / "split_manifest.csv",
        dtype=str,
        keep_default_na=False,
    )
    anchor_prov_legacy = pd.read_csv(
        PROJECT_ROOT / "outputs" / "rubric_quality_overlap_audit" / "rubric_anchor_provenance.csv",
        dtype=str,
        keep_default_na=False,
    )

    rec_to_fam = dict(zip(fam_df["record_id"], fam_df["event_family_id"]))
    rec_to_norm = dict(zip(fam_df["record_id"], fam_df["normalized_title"]))
    rec_to_stem = dict(zip(fam_df["record_id"], fam_df["canonical_stem"]))
    rec_to_fsize = dict(zip(fam_df["record_id"], fam_df["unified_family_size"]))

    # 1. Build Cohort 1 Eligible 18-class Dataset (from verified crawled records)
    c1_elig = prov_df[prov_df["eligible_for_18class_eval"] == "True"].copy().reset_index(drop=True)
    id_lookup = id_df.set_index("reconciled_id")

    c1_elig["record_id"] = c1_elig["reconciled_id"]
    c1_elig["event_family_id"] = [rec_to_fam[r] for r in c1_elig["record_id"]]
    c1_elig["normalized_title"] = [rec_to_norm[r] for r in c1_elig["record_id"]]
    c1_elig["canonical_stem"] = [rec_to_stem[r] for r in c1_elig["record_id"]]
    c1_elig["family_size"] = [int(rec_to_fsize[r]) for r in c1_elig["record_id"]]
    c1_elig["Ma_Muc"] = c1_elig["verified_category"]
    c1_elig["group_ref"] = ["C" + m.split(".")[0] for m in c1_elig["Ma_Muc"]]
    c1_elig["title"] = c1_elig["title_raw"]
    c1_elig["description"] = c1_elig["description_raw"]
    c1_elig["format"] = c1_elig["format_raw"]
    c1_elig["historical_benchmark_splits"] = [
        str(id_lookup.loc[r, "historical_benchmark_splits"]) for r in c1_elig["record_id"]
    ]

    # Partition Cohort 1: ~64% train, ~16% dev (together 80% Dev Pool), ~20% Locked Test
    c1_split = create_grouped_stratified_split(
        c1_elig,
        train_ratio=0.64,
        dev_ratio=0.16,
        test_ratio=0.20,
        random_seed=RANDOM_SEED,
        group_column="event_family_id",
        stratify_column="Ma_Muc",
    )

    train_c1 = c1_split[c1_split["split"] == "train"].copy().reset_index(drop=True)
    dev_c1 = c1_split[c1_split["split"] == "dev"].copy().reset_index(drop=True)
    test_c1 = c1_split[c1_split["split"] == "test"].copy().reset_index(drop=True)

    # Assign 5-fold StratifiedGroupKFold inside entire Cohort 1 Dev Pool (train + dev)
    dev_pool_c1 = pd.concat([train_c1, dev_c1], ignore_index=True)
    sgkf = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=RANDOM_SEED)
    fold_assignments = [-1] * len(dev_pool_c1)
    for fold_idx, (_, val_idx) in enumerate(
        sgkf.split(dev_pool_c1, dev_pool_c1["Ma_Muc"], dev_pool_c1["event_family_id"])
    ):
        for vi in val_idx:
            fold_assignments[vi] = int(fold_idx)
    dev_pool_c1["cv_fold"] = fold_assignments
    rec_to_cvfold = dict(zip(dev_pool_c1["record_id"], dev_pool_c1["cv_fold"]))
    train_c1["cv_fold"] = [rec_to_cvfold[r] for r in train_c1["record_id"]]
    dev_c1["cv_fold"] = [rec_to_cvfold[r] for r in dev_c1["record_id"]]
    test_c1["cv_fold"] = -1

    manifest_cols = [
        "record_id",
        "csv_event_id",
        "db_event_id",
        "event_family_id",
        "family_size",
        "split",
        "cv_fold",
        "Ma_Muc",
        "group_ref",
        "identity_status",
        "matched_sample_stts",
        "historical_benchmark_splits",
        "explicit_drl_leakage_flag",
        "format_semantic_tokens",
        "format_reliability_flag",
        "title",
        "description",
        "format",
        "title_sanitized",
        "description_sanitized",
        "sources",
        "canonical_url",
        "normalized_title",
        "canonical_stem",
        "random_seed",
    ]
    train_c1[manifest_cols].to_csv(EXP_DIR / "train_manifest.csv", index=False, encoding="utf-8-sig")
    dev_c1[manifest_cols].to_csv(EXP_DIR / "dev_manifest.csv", index=False, encoding="utf-8-sig")
    test_c1[manifest_cols].to_csv(EXP_DIR / "locked_test_manifest.csv", index=False, encoding="utf-8-sig")

    # 2. Build Cohort 2 (Official 900-row Title-Only Cohort, strictly removing any Cohort 1 Locked Test families/titles)
    c1_test_fams: Set[str] = set(test_c1["event_family_id"].astype(str))
    c1_test_norms: Set[str] = set(test_c1["normalized_title"].astype(str)) - {""}
    c1_test_stems: Set[str] = set(test_c1["canonical_stem"].astype(str)) - {""}
    c1_test_stts: Set[str] = set()
    for s in test_c1["matched_sample_stts"]:
        for tok in str(s).split("|"):
            if tok.strip():
                c1_test_stts.add(tok.strip())

    c2_df = hist_split_df.copy()
    c2_df["unified_event_family_id"] = [rec_to_fam[r] for r in c2_df["record_id"]]
    c2_df["hist_split"] = c2_df["split"]
    c2_df["in_c1_locked_test_family"] = [
        (uf in c1_test_fams) or (str(stt) in c1_test_stts) or (nt in c1_test_norms) or (cs in c1_test_stems)
        for uf, stt, nt, cs in zip(
            c2_df["unified_event_family_id"],
            c2_df["source_stt"],
            c2_df["normalized_title"],
            c2_df["canonical_stem"],
        )
    ]

    # Cohort 2 Dev Pool = historical train + dev excluding any Cohort 1 Locked Test overlap
    c2_dev_pool = c2_df[(c2_df["hist_split"].isin(["train", "dev"])) & (~c2_df["in_c1_locked_test_family"])].copy().reset_index(drop=True)
    c2_hist_test = c2_df[(c2_df["hist_split"] == "test") & (~c2_df["in_c1_locked_test_family"])].copy().reset_index(drop=True)
    c2_excluded_for_c1_lock = c2_df[c2_df["in_c1_locked_test_family"]].copy().reset_index(drop=True)

    # 5-fold StratifiedGroupKFold on Cohort 2 Dev Pool grouped by unified_event_family_id
    c2_folds = [-1] * len(c2_dev_pool)
    for fold_idx, (_, val_idx) in enumerate(
        sgkf.split(c2_dev_pool, c2_dev_pool["Ma_Muc"], c2_dev_pool["unified_event_family_id"])
    ):
        for vi in val_idx:
            c2_folds[vi] = int(fold_idx)
    c2_dev_pool["cv_fold"] = c2_folds

    c2_dev_pool.to_csv(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv", index=False, encoding="utf-8-sig")
    c2_hist_test.to_csv(ARTIFACTS_DIR / "cohort2_historical_holdout_manifest.csv", index=False, encoding="utf-8-sig")

    # 3. Hard Zero-Leakage Assertions across Cohort 1 and Cohort 2
    c1_dev_fams = set(dev_pool_c1["event_family_id"].astype(str))
    c1_dev_recs = set(dev_pool_c1["record_id"].astype(str))
    c1_test_recs = set(test_c1["record_id"].astype(str))
    c1_dev_urls = set(dev_pool_c1["canonical_url"].astype(str))
    c1_test_urls = set(test_c1["canonical_url"].astype(str))

    assert c1_dev_fams.isdisjoint(c1_test_fams), "LEAKAGE: Cohort 1 Dev & Test families overlap!"
    assert c1_dev_recs.isdisjoint(c1_test_recs), "LEAKAGE: Cohort 1 Dev & Test record_ids overlap!"
    assert c1_dev_urls.isdisjoint(c1_test_urls), "LEAKAGE: Cohort 1 Dev & Test canonical URLs overlap!"

    c2_dev_fams = set(c2_dev_pool["unified_event_family_id"].astype(str))
    c2_dev_stts = set(c2_dev_pool["source_stt"].astype(str))
    assert c2_dev_fams.isdisjoint(c1_test_fams), "LEAKAGE: Cohort 2 Dev Pool overlaps Cohort 1 Locked Test families!"
    assert c2_dev_stts.isdisjoint(c1_test_stts), "LEAKAGE: Cohort 2 Dev Pool overlaps Cohort 1 Locked Test STTs!"

    # Check fold disjointness inside Cohort 1 and Cohort 2
    for f in range(5):
        f_val_c1 = set(dev_pool_c1[dev_pool_c1["cv_fold"] == f]["event_family_id"])
        f_trn_c1 = set(dev_pool_c1[dev_pool_c1["cv_fold"] != f]["event_family_id"])
        assert f_val_c1.isdisjoint(f_trn_c1), f"LEAKAGE: Cohort 1 CV fold {f} family overlap!"

        f_val_c2 = set(c2_dev_pool[c2_dev_pool["cv_fold"] == f]["unified_event_family_id"])
        f_trn_c2 = set(c2_dev_pool[c2_dev_pool["cv_fold"] != f]["unified_event_family_id"])
        assert f_val_c2.isdisjoint(f_trn_c2), f"LEAKAGE: Cohort 2 CV fold {f} family overlap!"

    # 4. Build split_summary.json (Aggregate counts only — never expose Locked Test texts!)
    all_18_refs = [
        "1.5", "1.6", "1.9", "2.2", "2.3",
        "3.1", "3.2", "3.3", "3.5", "3.8", "3.9", "3.10", "3.12", "3.13",
        "4.2", "4.3", "4.5", "4.6",
    ]
    c1_per_crit: Dict[str, Any] = {}
    insufficient_test_criteria: List[str] = []
    for ref in all_18_refs:
        tr_sub = train_c1[train_c1["Ma_Muc"] == ref]
        dv_sub = dev_c1[dev_c1["Ma_Muc"] == ref]
        te_sub = test_c1[test_c1["Ma_Muc"] == ref]
        tot_r = len(tr_sub) + len(dv_sub) + len(te_sub)
        tot_f = len(
            set(tr_sub["event_family_id"]) | set(dv_sub["event_family_id"]) | set(te_sub["event_family_id"])
        )
        te_f = int(te_sub["event_family_id"].nunique())
        note = "ok"
        if tot_r == 0:
            note = "zero_crawled_examples"
            insufficient_test_criteria.append(ref)
        elif te_f < 2:
            note = "statistically_insufficient_locked_test_support (<2 families)"
            insufficient_test_criteria.append(ref)
        c1_per_crit[ref] = {
            "total_records": tot_r,
            "total_families": tot_f,
            "train_records": int(len(tr_sub)),
            "train_families": int(tr_sub["event_family_id"].nunique()),
            "dev_records": int(len(dv_sub)),
            "dev_families": int(dv_sub["event_family_id"].nunique()),
            "locked_test_records": int(len(te_sub)),
            "locked_test_families": te_f,
            "status": note,
        }

    c2_per_crit: Dict[str, Any] = {}
    for ref in all_18_refs:
        dsub = c2_dev_pool[c2_dev_pool["Ma_Muc"] == ref]
        hsub = c2_hist_test[c2_hist_test["Ma_Muc"] == ref]
        c2_per_crit[ref] = {
            "cohort2_dev_cv_records": int(len(dsub)),
            "cohort2_dev_cv_families": int(dsub["unified_event_family_id"].nunique()),
            "cohort2_hist_holdout_records": int(len(hsub)),
            "cohort2_hist_holdout_families": int(hsub["unified_event_family_id"].nunique()),
        }

    split_summary = {
        "schema_version": "rubric-improvement-split-summary-v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "random_seed": RANDOM_SEED,
        "cohort1_verified_real_events": {
            "total_records": int(len(c1_split)),
            "total_families": int(c1_split["event_family_id"].nunique()),
            "train_records": int(len(train_c1)),
            "train_families": int(train_c1["event_family_id"].nunique()),
            "dev_records": int(len(dev_c1)),
            "dev_families": int(dev_c1["event_family_id"].nunique()),
            "dev_pool_total_records": int(len(dev_pool_c1)),
            "dev_pool_total_families": int(dev_pool_c1["event_family_id"].nunique()),
            "locked_test_records": int(len(test_c1)),
            "locked_test_families": int(test_c1["event_family_id"].nunique()),
            "locked_test_family_share": round(test_c1["event_family_id"].nunique() / max(1, c1_split["event_family_id"].nunique()), 4),
            "cv_folds": 5,
            "statistically_insufficient_test_criteria": insufficient_test_criteria,
            "per_criterion": c1_per_crit,
        },
        "cohort2_official_title_sample": {
            "raw_primary_cohort_records": int(len(c2_df)),
            "excluded_due_to_c1_locked_test_overlap": int(len(c2_excluded_for_c1_lock)),
            "cohort2_dev_cv_records": int(len(c2_dev_pool)),
            "cohort2_dev_cv_families": int(c2_dev_pool["unified_event_family_id"].nunique()),
            "cohort2_hist_holdout_records": int(len(c2_hist_test)),
            "cohort2_hist_holdout_status": "HISTORICALLY_OBSERVED_NOT_INDEPENDENT",
            "per_criterion": c2_per_crit,
        },
        "zero_leakage_checks": {
            "c1_dev_vs_locked_test_family_overlap": 0,
            "c1_dev_vs_locked_test_record_overlap": 0,
            "c1_dev_vs_locked_test_url_overlap": 0,
            "c2_dev_vs_c1_locked_test_family_overlap": 0,
            "c2_dev_vs_c1_locked_test_stt_overlap": 0,
            "all_cv_folds_family_disjoint": True,
        },
        "manifest_sha256": {
            "train_manifest.csv": sha256_file(EXP_DIR / "train_manifest.csv"),
            "dev_manifest.csv": sha256_file(EXP_DIR / "dev_manifest.csv"),
            "locked_test_manifest.csv": sha256_file(EXP_DIR / "locked_test_manifest.csv"),
            "cohort2_dev_cv_manifest.csv": sha256_file(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv"),
        },
    }
    (EXP_DIR / "split_summary.json").write_text(
        json.dumps(split_summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 5. Write leakage_audit.md
    c1_hist_counts = dict(Counter(c1_split["historical_benchmark_splits"]))
    c1_test_hist_counts = dict(Counter(test_c1["historical_benchmark_splits"]))
    c1_dev_hist_counts = dict(Counter(dev_pool_c1["historical_benchmark_splits"]))
    legacy_sample_overlap = int((anchor_prov_legacy["current_sample_match_id"] != "NONE").sum())

    leak_lines = [
        "# Historical Exposure & Leakage Audit",
        "",
        f"- **Generated (UTC):** `{dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}`",
        f"- **Random Seed:** `{RANDOM_SEED}`",
        "",
        "## 1. Historical Data Usage & Contaminated Artifacts Disclosure",
        "",
        "1. **Legacy `data/raw/rubric.yaml` (`khtn-2025-26-verified-v5-mvp`):** Cross-referenced in `outputs/rubric_quality_overlap_audit/rubric_anchor_provenance.csv` — contains school titles overlapping directly with `activities_sample.csv` (`" + str(legacy_sample_overlap) + "` matched anchor rows). **Excluded as clean baseline**; `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`0` event-derived anchors) is used as baseline `B0`.",
        "2. **Historical `benchmark_3x3_v2` Locked Test (`136` records / `128` families in `split_manifest.csv`):** Already evaluated in Benchmark 3×3 (`benchmark_3x3_v2`) and Experiments A, B, and C. Therefore, that historical `136`-record split is explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** and is NEVER treated as an untouched test set.",
        "3. **Prior `sample_events.db` Inspection (`outputs/rubric_evidence_analysis_203_events.md`):** The `203` crawled rows were previously read in an earlier repository audit. We disclose this prior corpus familiarity transparently as a limitation in the final verdict. Programmatically, however, `locked_test_manifest.csv` is **strictly blinded and isolated** during all Rubric construction, archetype extraction, anchor selection, hyperparameter tuning, and Dev CV error analysis (Phases 3–7).",
        "4. **Cross-Split Overlap Between Cohort 1 Verified Posts and Historical 900-Row Split:**",
        f"   - Total Cohort 1 (`N = {len(c1_split)}`): `{c1_hist_counts}`",
        f"   - New Cohort 1 Dev Pool (`N = {len(dev_pool_c1)}`): `{c1_dev_hist_counts}`",
        f"   - New Cohort 1 Untouched Locked Test (`N = {len(test_c1)}`): `{c1_test_hist_counts}`",
        "   - Notice that because Cohort 1 crawled posts correspond to official `activities_sample.csv` events, **any Sample retrieval index or Rubric anchor bank used when evaluating Cohort 1 Locked Test MUST exclude ALL Cohort 1 Locked Test `event_family_id`s, `source_stt`s, normalized titles, and canonical stems**.",
        "",
        "## 2. Explicit DRL Code Leakage Within Post Texts",
        "",
        f"- Among all `210` reconciled crawled posts, **`{int((prov_df['explicit_drl_leakage_flag']=='True').sum())}`** contain explicit DRL/criterion/point clues (`Mục 6.4`, `+X điểm rèn luyện`, etc.); within Cohort 1 verified corpus (`N = {len(c1_split)}`), **`{int((c1_split['explicit_drl_leakage_flag']=='True').sum())}`** (`{int((dev_pool_c1['explicit_drl_leakage_flag']=='True').sum())}` in Dev Pool, `{int((test_c1['explicit_drl_leakage_flag']=='True').sum())}` in Locked Test) contain explicit DRL mentions.",
        "- Primary model evaluation uses **`F3` (leakage-controlled sanitized title + description + reliable format)** where explicit criterion codes and DRL point promises are deterministically stripped (`scripts/text_sanitizer.py`), while `F2` (unsanitized) is reported separately to quantify explicit-clue inflation.",
        "",
        "## 3. Partition Summary (Family-Grouped, Stratified by `verified_category`)",
        "",
        f"| Cohort / Partition | Records | Families | Criteria Covered | Independence / Role |",
        f"|---|---:|---:|---:|---|",
        f"| Cohort 1 — `train_manifest.csv` | {len(train_c1)} | {train_c1['event_family_id'].nunique()} | {train_c1['Ma_Muc'].nunique()} | Primary Development Train |",
        f"| Cohort 1 — `dev_manifest.csv` | {len(dev_c1)} | {dev_c1['event_family_id'].nunique()} | {dev_c1['Ma_Muc'].nunique()} | Primary Development Validation |",
        f"| **Cohort 1 — Dev Pool (`5`-fold `StratifiedGroupKFold`)** | **{len(dev_pool_c1)}** | **{dev_pool_c1['event_family_id'].nunique()}** | **{dev_pool_c1['Ma_Muc'].nunique()}** | **Primary Grouped CV Tuning & Model Comparison** |",
        f"| **Cohort 1 — `locked_test_manifest.csv`** | **{len(test_c1)}** | **{test_c1['event_family_id'].nunique()}** | **{test_c1['Ma_Muc'].nunique()}** | **Untouched Frozen Test (Blinded in Phases 3–7)** |",
        f"| Cohort 2 — `cohort2_dev_cv_manifest.csv` | {len(c2_dev_pool)} | {c2_dev_pool['unified_event_family_id'].nunique()} | {c2_dev_pool['Ma_Muc'].nunique()} | Title-Only Official Sample Dev CV (excludes all C1 Test families) |",
        f"| Cohort 2 — Historical Holdout | {len(c2_hist_test)} | {c2_hist_test['unified_event_family_id'].nunique()} | {c2_hist_test['Ma_Muc'].nunique()} | `HISTORICALLY_OBSERVED_NOT_INDEPENDENT` Reference Only |",
        "",
        "### Cohort 1 Per-Criterion Support & Statistical Sufficiency Warning",
        "",
        "| Criterion | Total (Rec / Fam) | Dev Pool (Rec / Fam) | Locked Test (Rec / Fam) | Evaluation Sufficiency Note |",
        "|---|---:|---:|---:|---|",
    ]
    for ref in all_18_refs:
        info = c1_per_crit[ref]
        d_rec = info["train_records"] + info["dev_records"]
        d_fam = info["train_families"] + info["dev_families"]
        leak_lines.append(
            f"| `{ref}` | {info['total_records']} / {info['total_families']} | {d_rec} / {d_fam} | {info['locked_test_records']} / {info['locked_test_families']} | {info['status']} |"
        )

    leak_lines.extend(
        [
            "",
            "## 4. Programmatic Zero-Leakage Verification Results",
            "",
            "- Cohort 1 Dev Pool vs Locked Test `event_family_id` overlap: **0** (asserted)",
            "- Cohort 1 Dev Pool vs Locked Test `record_id` overlap: **0** (asserted)",
            "- Cohort 1 Dev Pool vs Locked Test `canonical_url` overlap: **0** (asserted)",
            "- Cohort 2 Dev Pool vs Cohort 1 Locked Test `event_family_id` / `source_stt` / `normalized_title` / `canonical_stem` overlap: **0** (asserted)",
            "- Fold-level `event_family_id` overlap across all 5 outer folds in Cohort 1 & Cohort 2: **0** (asserted)",
            "- Fold-specific Rubric anchors in Phases 4–5 will filter out ALL validation-fold families dynamically before embedding.",
        ]
    )
    (EXP_DIR / "leakage_audit.md").write_text("\n".join(leak_lines) + "\n", encoding="utf-8")

    print("PHASE 2 COMPLETE (Locked Test text strictly blinded):")
    print(f"  Cohort 1: total={len(c1_split)} rec / {c1_split['event_family_id'].nunique()} fam")
    print(f"    Train={len(train_c1)} ({train_c1['event_family_id'].nunique()} fam), Dev={len(dev_c1)} ({dev_c1['event_family_id'].nunique()} fam), DevPool={len(dev_pool_c1)} ({dev_pool_c1['event_family_id'].nunique()} fam)")
    print(f"    LockedTest={len(test_c1)} ({test_c1['event_family_id'].nunique()} fam, {test_c1['event_family_id'].nunique()/c1_split['event_family_id'].nunique():.1%})")
    print(f"  Cohort 2: DevCV={len(c2_dev_pool)} ({c2_dev_pool['unified_event_family_id'].nunique()} fam), ExcludedForC1Lock={len(c2_excluded_for_c1_lock)}, HistHoldout={len(c2_hist_test)}")


if __name__ == "__main__":
    main()
