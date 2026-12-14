# Rubric Validation & Freeze Verification Report

- **Experiment ID:** `rubric_improvement_20261213`
- **Git Commit:** `3c8335c84fe9c0652538b3d1312bad4062bcf37c`
- **Random Seed:** `42`
- **Frozen Timestamp (UTC):** `2026-12-12T18:23:53.310257+00:00`
- **Frozen Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe`

---

## 1. Purpose
This report documents the technical, schema, provenance, leakage-safety, and freeze-integrity validation of `rubric_improved.yaml`, `rubric_improved.json`, `anchor_bank_train_only.csv`, and all frozen configurations prior to the single untouched Locked Test evaluation.

---

## 2. Structural & Policy-Schema Validation
Checked `rubric_improved.yaml` and `rubric_improved.json` against `outputs/rubric_rebuild_v2/rubric_v2.yaml`:

1. **Preserved 3×3 Query-Profile Matrix & Item Space:** All 51 rubric items remain in their exact canonical hierarchy across `C1–C6`.
2. **Event Matchability Invariance (`event_matchable`):**
   - `true`: `18` criteria (`1.5, 1.6, 1.9, 2.2, 2.3, 3.1, 3.2, 3.3, 3.5, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.3, 4.5, 4.6`).
   - `false`: `30` non-event items (grades, discipline, attendance, organizational offices, personal awards/prizes).
   - `null` (unresolved): `3` criteria (`3.6, 3.11, 6.4`), kept `null` rather than inventing matchability (`CHG-07`).
3. **Expired Normative Source Preservation:** `meta.source_validity` retains the warning that `QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` has **expired** (`accepted_for_mvp` only); zero point values, caps, or statutory eligibility conditions were fabricated or modified.
4. **Sanitization Validation:** Checked all `125` entries in `anchor_bank_train_only.csv` for explicit DRL criterion tags (`Mục 1.6`, `Điều 3.5`, `+5 ĐRL`, etc.) and raw noisy `format` tokens (`CHG-08`); count of leaked target codes in anchors = **`0`**.

---

## 3. Anchor Provenance & Balance Validation
From `anchor_bank_train_only.csv` (`125` rows total):

| Anchor / Provenance Metric | Count | Verification Status |
|---|---:|---|
| Total frozen prototypes | `125` | Matches `frozen_rubric_v3_prototype_count = 125` in `freeze_manifest.json` |
| `OFFICIAL_SAMPLE_VERIFIED` | `50` | Title-only ground truth from Cohort 2 `Train` families only |
| `STRONG_IDENTITY` | `39` | Crawled Facebook posts verified by exact URL + unambiguous identity match (Cohort 1 `Train` only) |
| `POLICY_PDF` | `32` | Core semantic / exclusion / boundary rules grounded in `res/drl2025.pdf` (`23 core_semantic`, `6 boundary`, `3 exclusion`) |
| `POTENTIALLY_STRONG_REVIEWED` | `4` | Reviewed Cohort 1 `Train` posts (marked explicitly for optional sensitivity checks) |
| `CONFLICTING_EVIDENCE` / `WEAK_FUZZY_MATCH` / `UNVERIFIED_MATCH` | `0` | Strictly excluded (`42` suspicious + `61` unverified quarantined) |
| Empirical anchor cap per criterion | `<= 8` | Prevents `1.9` and `3.5` from dominating similarity retrieval |
| Locked Test family overlap | `0` | Hard-asserted via `phase2_create_splits.py` and `phase3_build_rubric.py` |

Per-criterion anchor types (verified with string dtype in `anchor_bank_train_only.csv`):
- `1.5`: 3 (`1 core, 2 typical`)
- `1.6`: 11 (`2 core, 8 typical, 1 boundary`)
- `1.9`: 12 (`2 core, 8 typical, 1 boundary, 1 exclusion`)
- `2.2`: 2 (`1 core, 1 typical`)
- `2.3`: 7 (`1 core, 6 typical`)
- `3.1`: 11 (`2 core, 8 typical, 1 boundary`)
- `3.2`: 9 (`1 core, 8 typical`)
- `3.3`: 9 (`1 core, 8 typical`)
- `3.5`: 12 (`2 core, 8 typical, 1 boundary, 1 exclusion`)
- `3.8`: 8 (`1 core, 7 typical`)
- `3.9`: 1 (`1 core`)
- `3.10`: 1 (`1 core`)
- `3.12`: 9 (`1 core, 8 typical`)
- `3.13`: 2 (`1 core, 1 typical`)
- `4.2`: 4 (`1 core, 3 typical`)
- `4.3`: 12 (`2 core, 8 typical, 1 boundary, 1 exclusion`)
- `4.5`: 10 (`1 core, 8 typical, 1 boundary`)
- `4.6`: 2 (`1 core, 1 typical`)

---

## 4. Zero-Leakage Partition Validation
Verified prior to Rubric build and again at Freeze (`artifacts/locked_test/freeze_manifest.json`):
- **Cohort 1 Crawled (`104` eligible records / `100` families):**
  - `train_manifest.csv`: `68` records / `64` families.
  - `dev_manifest.csv`: `17` records / `17` families.
  - `locked_test_manifest.csv`: `19` records / `19` families (`19.0%` family share, `6` criteria).
  - Cross-split overlap across `event_family_id`, `record_id`, `canonical_url`, `matched_sample_stts`, `normalized_title`, and `canonical_stem` = **`0`**.
- **Cohort 2 Official Sample (`880` eligible records after excluding `20` Cohort 1 Locked Test-linked Sample records from the `900` universe):**
  - `cohort2_dev_cv_manifest.csv`: `746` records / `685` distinct unified families (`5-fold StratifiedGroupKFold`).
  - `cohort2_historical_holdout_manifest.csv`: `134` records / `126` families (labeled `HISTORICALLY_OBSERVED_NOT_INDEPENDENT`).
- **CV Fold Isolation Assertion:** Within each Dev CV fold *f*, candidate Sample neighbors, Rubric empirical anchors, TF-IDF/L2 logistic calibrators, and feature normalization exclude fold *f* validation families.

---

## 5. Frozen Artifact Integrity Manifest
Recorded in [`artifacts/locked_test/freeze_manifest.json`](artifacts/locked_test/freeze_manifest.json) prior to running Locked Test evaluation:

| Artifact | SHA-256 Prefix (Full Hash in `freeze_manifest.json`) |
|---|---|
| `rubric_improved.yaml` | `2fc2bccaaac4bb3a42eea0e28f19ba180dc38565a4ed343f5b1fecca08aea461` |
| `rubric_improved.json` | `c23ea32b718f0aa1a8d3f6c3fd1b510ae1dfb6cdc33e7a426fe10c8a53a4f959` |
| `anchor_bank_train_only.csv` | `deef130be7a7cb340b3760f93cec449b474d1ea42864e54f62126a529c5f39f4` |
| `train_manifest.csv` | `c0917f9915588dcffc3ca087c9dff102972dff2c162ddec091c60209a90d05cb` |
| `dev_manifest.csv` | `2c2fefcc18227107cf52ddfe06a8b18ae49432c0e776007f937a1c6baf7d5a15` |
| `locked_test_manifest.csv` | `7dbabe2f677f2ae82c342d3161e008eda37d9d0714638353e1c91d0dc4584731` |
| `flat_knn_config.json` | `a9efc2c86d5d27989c213e834f3e7daabf4a1f3c4cd256b60f78ee9af9d857d7` |
| `two_branch_knn_config.json` | `a94e86cc8272dbc07472987024aca357daa1ae831ca6b1984e4568df96bc7576` |
| `experiment_config.json` | `e5c65c43f130f3efc9150a497fae48152dc8920922dfa111a56bbacceb6a3935` |
| `frozen_rubric_v3_embeddings.npy` | `10e7acb325c9e9312ddd68c6cd441b2b90fd80f1f75a6ed3db8f225c0cbdbcf7` |

**Validation Conclusion:** All structural, schema, anchor-balance, provenance, and zero-leakage assertions pass. However, **normative policy validation remains incomplete** because `QĐ 1028/QĐ-KHTN-CTSV` is expired and CTSV resolutions on `Q-001..Q-017` are pending.
