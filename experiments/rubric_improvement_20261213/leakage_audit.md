# Historical Exposure & Leakage Audit

- **Generated (UTC):** `2026-12-12 17:47:04 UTC`
- **Random Seed:** `42`

## 1. Historical Data Usage & Contaminated Artifacts Disclosure

1. **Legacy `data/raw/rubric.yaml` (`khtn-2025-26-verified-v5-mvp`):** Cross-referenced in `outputs/rubric_quality_overlap_audit/rubric_anchor_provenance.csv` — contains school titles overlapping directly with `activities_sample.csv` (`212` matched anchor rows). **Excluded as clean baseline**; `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`0` event-derived anchors) is used as baseline `B0`.
2. **Historical `benchmark_3x3_v2` Locked Test (`136` records / `128` families in `split_manifest.csv`):** Already evaluated in Benchmark 3×3 (`benchmark_3x3_v2`) and Experiments A, B, and C. Therefore, that historical `136`-record split is explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** and is NEVER treated as an untouched test set.
3. **Prior `sample_events.db` Inspection (`outputs/rubric_evidence_analysis_203_events.md`):** The `203` crawled rows were previously read in an earlier repository audit. We disclose this prior corpus familiarity transparently as a limitation in the final verdict. Programmatically, however, `locked_test_manifest.csv` is **strictly blinded and isolated** during all Rubric construction, archetype extraction, anchor selection, hyperparameter tuning, and Dev CV error analysis (Phases 3–7).
4. **Cross-Split Overlap Between Cohort 1 Verified Posts and Historical 900-Row Split:**
   - Total Cohort 1 (`N = 104`): `{'train': 83, 'test': 10, 'dev': 11}`
   - New Cohort 1 Dev Pool (`N = 85`): `{'train': 66, 'test': 8, 'dev': 11}`
   - New Cohort 1 Untouched Locked Test (`N = 19`): `{'train': 17, 'test': 2}`
   - Notice that because Cohort 1 crawled posts correspond to official `activities_sample.csv` events, **any Sample retrieval index or Rubric anchor bank used when evaluating Cohort 1 Locked Test MUST exclude ALL Cohort 1 Locked Test `event_family_id`s, `source_stt`s, normalized titles, and canonical stems**.

## 2. Explicit DRL Code Leakage Within Post Texts

- Among all `210` reconciled crawled posts, **`15`** contain explicit DRL/criterion/point clues (`Mục 6.4`, `+X điểm rèn luyện`, etc.); within Cohort 1 verified corpus (`N = 104`), **`9`** (`6` in Dev Pool, `3` in Locked Test) contain explicit DRL mentions.
- Primary model evaluation uses **`F3` (leakage-controlled sanitized title + description + reliable format)** where explicit criterion codes and DRL point promises are deterministically stripped (`scripts/text_sanitizer.py`), while `F2` (unsanitized) is reported separately to quantify explicit-clue inflation.

## 3. Partition Summary (Family-Grouped, Stratified by `verified_category`)

| Cohort / Partition | Records | Families | Criteria Covered | Independence / Role |
|---|---:|---:|---:|---|
| Cohort 1 — `train_manifest.csv` | 68 | 64 | 9 | Primary Development Train |
| Cohort 1 — `dev_manifest.csv` | 17 | 17 | 8 | Primary Development Validation |
| **Cohort 1 — Dev Pool (`5`-fold `StratifiedGroupKFold`)** | **85** | **81** | **9** | **Primary Grouped CV Tuning & Model Comparison** |
| **Cohort 1 — `locked_test_manifest.csv`** | **19** | **19** | **6** | **Untouched Frozen Test (Blinded in Phases 3–7)** |
| Cohort 2 — `cohort2_dev_cv_manifest.csv` | 746 | 685 | 16 | Title-Only Official Sample Dev CV (excludes all C1 Test families) |
| Cohort 2 — Historical Holdout | 134 | 126 | 13 | `HISTORICALLY_OBSERVED_NOT_INDEPENDENT` Reference Only |

### Cohort 1 Per-Criterion Support & Statistical Sufficiency Warning

| Criterion | Total (Rec / Fam) | Dev Pool (Rec / Fam) | Locked Test (Rec / Fam) | Evaluation Sufficiency Note |
|---|---:|---:|---:|---|
| `1.5` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `1.6` | 12 / 11 | 10 / 9 | 2 / 2 | ok |
| `1.9` | 39 / 38 | 31 / 30 | 8 / 8 | ok |
| `2.2` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `2.3` | 2 / 2 | 2 / 2 | 0 / 0 | statistically_insufficient_locked_test_support (<2 families) |
| `3.1` | 8 / 6 | 6 / 4 | 2 / 2 | ok |
| `3.2` | 1 / 1 | 1 / 1 | 0 / 0 | statistically_insufficient_locked_test_support (<2 families) |
| `3.3` | 2 / 2 | 2 / 2 | 0 / 0 | statistically_insufficient_locked_test_support (<2 families) |
| `3.5` | 27 / 27 | 22 / 22 | 5 / 5 | ok |
| `3.8` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `3.9` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `3.10` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `3.12` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `3.13` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `4.2` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |
| `4.3` | 7 / 7 | 6 / 6 | 1 / 1 | statistically_insufficient_locked_test_support (<2 families) |
| `4.5` | 6 / 6 | 5 / 5 | 1 / 1 | statistically_insufficient_locked_test_support (<2 families) |
| `4.6` | 0 / 0 | 0 / 0 | 0 / 0 | zero_crawled_examples |

## 4. Programmatic Zero-Leakage Verification Results

- Cohort 1 Dev Pool vs Locked Test `event_family_id` overlap: **0** (asserted)
- Cohort 1 Dev Pool vs Locked Test `record_id` overlap: **0** (asserted)
- Cohort 1 Dev Pool vs Locked Test `canonical_url` overlap: **0** (asserted)
- Cohort 2 Dev Pool vs Cohort 1 Locked Test `event_family_id` / `source_stt` / `normalized_title` / `canonical_stem` overlap: **0** (asserted)
- Fold-level `event_family_id` overlap across all 5 outer folds in Cohort 1 & Cohort 2: **0** (asserted)
- Fold-specific Rubric anchors in Phases 4–5 will filter out ALL validation-fold families dynamically before embedding.
