# Model Comparison & Evaluation Report (`flat-kNN` vs `2-branch-kNN`, `3×3` Matrix, and `F0–F3`)

- **Experiment ID:** `rubric_improvement_20261213`
- **Preserved Architecture:** `3×3` Query-Profile Matrix (`V1=title`, `V2=title_description`, `V3=title_description_format`), `flat-kNN (A0/A1)`, and `2-branch-kNN (E0 Hierarchical & E3A Flat Late Fusion)`.
- **Random Seed:** `42` | **Embedding Model:** `intfloat/multilingual-e5-small` (`384-d`)

---

## 1. Experimental Design & Leakage Controls
We evaluate across **two cohorts** under strictly documented independence levels:
1. **Cohort 1 (Real Crawled Facebook Corpus with Full Descriptions & Sanitization):**
   - **Dev Pool (`N = 85`, `81` families, `9` observed criteria):** 5-fold `StratifiedGroupKFold` grouped by `event_family_id`. Primary comparison uses **F3_Sanitized** (`explicit_drl_leakage_flag` posts stripped of criterion codes & point strings: `6/85` in Dev, `3/19` in Locked Test).
   - **Untouched Locked Test (`N = 19`, `19` families, `6` criteria: `1.6:2, 1.9:8, 3.1:2, 3.5:5, 4.3:1, 4.5:1`):** Evaluated **once** after freeze. Zero family/URL/title overlap with Dev Pool or Anchor Bank.
2. **Cohort 2 (Official CTSV Title-Only Sample Corpus, 16 Observed Criteria):**
   - **Dev CV (`N = 746`, `685` families):** Eligible `event_matchable=true` rows after purging `20` Sample records overlapping Cohort 1 Locked Test families. Within each CV fold, Sample retrieval AND Rubric empirical anchors exclude the validation fold.
   - **Historical Holdout (`N = 134`, `126` families, `13` criteria):** Legacy test split from `2026-11-29`. Explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** because it was inspected in historical Experiments A/B/C.

---

## 2. Controlled Feature Ablation (`F0 -> F3`) & `3×3` Matrix Behavior
Why asymmetric **`E13` (`Sample=V1 Title` × `Rubric=V3 Sanitized`)** matters on real full-text events (`N=85`, Cohort 1 Dev CV):

| Config / Matrix Cell | Sample Input | Rubric Input | `A0_flat_knn` Top-1 | `B1_HierZF_V3` Top-1 | `B3_rubric_only_V3` Top-1 | Key Observation |
|---|---|---|---|---|---|---|
| `F0_Title` (`E11`) | `V1` (title) | `V1` (title) | `63.53%` | `64.71%` | `27.06%` | Sample index (`sample_embeddings.npy`) is title-only; `V1` matches it well, whereas `B3` loses description signal. |
| `F1_TitleDesc` (`E22`) | `V2` (title+desc) | `V2` (title+desc) | `51.76%` | `61.18%` | `32.94%` | Long full posts cause **`-11.76 pp`** drop in `A0` due to embedding length/domain shift against title-only Sample bank. |
| `F2_TitleDescFmt_Raw` (`E33`) | `V3` (raw) | `V3` (raw) | `51.76%` | `62.35%` | `32.94%` | Raw format adds minor noise; raw labels unchanged. |
| `F3_Sanitized` (`E33`, `v3.1`) | `V3_san` | `V3_san` | `51.76%` | `63.53%` | **`36.47%`** | `v3.1` (`CHG-08`) raises `B3` to `36.47%` (`+24.71 pp` over V2 `11.76%`). |
| **`E13_Asymmetric` (`v3.1`, Dev)** | **`V1_san` (title)** | **`V3_san` (title+desc+fmt)** | **`63.53%`** | **`68.24%`** | **`36.47%`** | Resolves the `3×3` mismatch: Sample queries title↔title while Rubric leverages full post context! (`E13_B1_FlatZF_V3` reaches **`70.59%`**). |

*(Note: Full `E11..E33` grid is saved in `artifacts/dev_cv/matrix_3x3_dev_results.csv` and `artifacts/locked_test/matrix_3x3_locked_test.csv`.)*

---

## 3. Main Aggregate Model Comparisons

### 3.1 Cohort 1 Dev CV (`N = 85`, `E13` Asymmetric + `F3` Rubric-Only)

| Model Variant | Top-1 Acc | Fold Mean ± Std | Top-3 Acc | MRR | Macro-F1 (Obs) | Weighted-F1 | Sel. Prec @ Cov | `3.9/3.10` FPs |
|---|---:|---|---:|---:|---:|---:|---|---:|
| `E13_A0_flat_knn_V1` | `63.53%` | `0.6353 ± 0.0492` | `87.06%` | `0.7502` | `0.4020` | `0.6115` | — | `0` |
| `E13_B0_Hier_V2` (`reweight`) | `58.82%` | `0.5882 ± 0.0930` | `81.18%` | `0.7263` | `0.3839` | `0.5790` | — | `6` |
| `E13_B0_FlatZF_V2` (`zero_fill`) | `55.29%` | — | — | `0.6900` | `0.3155` | — | — | `0` |
| **`E13_B1_HierZF_V3`** (`zero_fill`) | **`68.24%`** | `0.6824 ± 0.0671` | `87.06%` | `0.7697` | `0.4767` | — | **`88.57% @ 41.18%`** | **`0`** |
| **`E13_B1_FlatZF_V3`** (`α=0.50`) | **`70.59%`** | `0.7059 ± 0.0588` | — | **`0.7851`** | **`0.5258`** | **`0.6777`** | — | `0` |
| `E13_B4_FlatZF_V3_a65` (`α=0.65`) | `69.41%` | `0.6941 ± 0.0767` | — | `0.7848` | `0.4865` | `0.6642` | — | `0` |
| `B3_rubric_only_V2` (`F3 E33`) | `11.76%` | — | `37.65%` | `0.3210` | `0.1498` | — | — | — |
| `B3_rubric_only_V3` (`F3 E33`) | `36.47%` | — | `65.88%` | `0.5388` | `0.2779` | — | — | — |

### 3.2 Cohort 2 Official Dev CV (`N = 746`, Title-Only) & Historical Holdout (`N = 134`)

| Model Variant | C2 Dev Top-1 | C2 Dev Fold Mean ± Std | C2 Dev Top-3 | C2 Dev MRR | C2 Dev Macro-F1 | C2 Dev Weighted-F1 | C2 Dev Sel. Prec @ Cov | C2 `3.9/3.10` FPs | C2 Hist Holdout Top-1 (`N=134`) |
|---|---:|---|---:|---:|---:|---:|---|---:|---:|
| `A0_flat_knn` (`k=10`) | **`64.61%`** | `0.6461 ± 0.0132` | **`88.47%`** | **`0.7641`** | `0.3543` | `0.6329` | — | `0` | **`70.15%`** |
| `A1_flat_knn_k5_power2` | **`64.61%`** | — | — | — | `0.3992` | `0.6388` | — | `0` | — |
| `B0_2branch_hier_V2` | `53.49%` | `0.5348 ± 0.0777` | — | `0.6741` | `0.3898` | — | `50.93% @ 21.58%` | `63` | `52.99%` |
| `B0_2branch_hierZF_V2` | `59.92%` | — | — | `0.7204` | `0.3440` | — | — | `1` | — |
| `B0_2branch_flatZF_V2` | `56.03%` | — | — | `0.6719` | `0.4264` | — | — | — | `55.97%` |
| `B1_2branch_hier_V3` (`reweight`) | `56.17%` | — | — | — | `0.4303` | — | — | `76` | — |
| `B1_2branch_hierZF_V3` (`zero_fill`) | `62.60%` | `0.6261 ± 0.0300` | — | `0.7230` | **`0.4266`** | `0.6249` | **`84.96% @ 32.98%`** | **`0`** | `65.67%` |
| `B1_2branch_flatZF_V3` (`α=0.50`) | `58.31%` | — | — | `0.7060` | `0.3865` | — | — | — | — |
| `B4_flatZF_V3_a65` (`α=0.65`) | `63.40%` | `0.6341 ± 0.0288` | — | `0.7489` | `0.4229` | **`0.6412`** | — | `0` | `67.91%` |
| `B3_rubric_only_V2` | `16.35%` | `0.1636 ± 0.0265` | — | `0.3201` | `0.1756` | — | — | — | `14.18%` |
| `B3_rubric_only_V3` | `28.42%` | `0.2842 ± 0.0121` | — | `0.4442` | `0.3139` | — | — | — | `27.61%` |

### 3.3 Cohort 1 Untouched Locked Test (`N = 19` Records / `19` Families — Evaluated Once)

| Model Variant | Matrix Cell | Top-1 Acc (Hits/19) | Top-3 Acc | MRR | Macro-F1 (Obs 6) | Sel. Prec @ Cov | `3.9/3.10` FPs |
|---|---|---:|---:|---:|---:|---|---:|
| `E13_A0_flat_knn_V1` | `E13` (`V1`) | **`57.89%`** (`11/19`) | — | — | — | — | `0` |
| `E13_B0_Hier_V2` | `E13` | **`57.89%`** (`11/19`) | — | — | — | — | — |
| `E13_B0_FlatZF_V2` | `E13` | `52.63%` (`10/19`) | — | — | — | — | — |
| `E13_B1_HierZF_V3` | `E13` | `52.63%` (`10/19`) | **`84.21%`** | **`0.6991`** | — | **`100.00% (4/4) @ 21.05%`** | **`0`** |
| `E13_B1_FlatZF_V3` | `E13` | `31.58%` (`6/19`) | — | — | — | — | — |
| `E13_B4_FlatZF_V3_a65` | `E13` | `42.11%` (`8/19`) | — | — | — | — | — |
| `A0_flat_knn` (`E33`) | `E33` (`V3_san`) | `47.37%` (`9/19`) | — | — | — | — | `0` |
| `A1_flat_knn_k5_power2` | `E33` | `42.11%` (`8/19`) | — | — | — | — | `0` |
| `B0_2branch_hier_V2` (`E33`) | `E33` | `52.63%` (`10/19`) | `57.89%` | — | — | — | — |
| `B1_2branch_hierZF_V3` (`E33`) | `E33` | `47.37%` (`9/19`) | `73.68%` | — | — | `71.43% @ 36.84%` | `0` |
| `B4_flatZF_V3_a65` (`E33`) | `E33` | `47.37%` (`9/19`) | `78.95%` | — | — | — | `0` |
| `B4_flatZF_V3_a65` (`E11 V1`) | `E11` | `52.63%` (`10/19`) | — | `0.6886` | — | — | `0` |
| `B3_rubric_only_V2` (`F3 E33`) | `E33` | `0.00%` (`0/19`) | `47.37%` | `0.2359` | — | — | — |
| **`B3_rubric_only_V3`** (`F3 E33`) | `E33` | **`26.32%`** (`5/19`) | `57.89%` | **`0.4686`** | `0.2889` | — | — |

*(Exact per-event comparison for all `19` Locked Test items shows `B1_HierZF_V3` achieved `7/19` = `36.84%` `rubric_branch_top1` vs `0/19` for `V2`, and `B3_V3` uniquely predicted `4.3` on `CRAWL_CSV_189_DB_190` where Sample-based models predicted `3.5`; however, `B1/B4` overrode Sample's correct `1.9` and `3.5` talkshow predictions on `CRAWL_CSV_039_DB_039` -> `3.3` and `CRAWL_CSV_156_DB_158` -> `1.9`.)*

---

## 4. Paired Family-Clustered Statistical Comparisons
Using paired bootstrap (`2000` replicates clustered by `event_family_id`), exact McNemar test, and family permutation test:

| Cohort & Split | Comparison | Delta Top-1 | 95% Family Bootstrap CI | Rescued / Broken (Net) | McNemar Exact p | Family Perm p |
|---|---|---:|---|---:|---:|---:|
| C1 Dev (`N=85`) | `B3_V3` vs `B3_V2` (`F3`) | **`+24.71 pp`** | `[+11.90, +37.35]` | `27 / 6 (+21)` | **`0.000324`** | **`0.0005`** |
| C1 Dev (`N=85`) | `E13_B1_FlatZF_V3` vs `E13_B0_FlatZF_V2` | **`+15.29 pp`** | `[+7.14, +24.10]` | — | — | **`0.00235`** |
| C2 Dev (`N=746`) | `B3_V3` vs `B3_V2` | **`+12.06 pp`** | `[+8.01, +15.98]` | `151 / 61 (+90)` | `< 0.0005` | `< 0.0005` |
| C2 Dev (`N=746`) | `B4_flatZF_V3_a65` vs `B0_Hier_V2` | **`+9.92 pp`** | `[+5.65, +14.29]` | — | `< 0.0005` | `< 0.0005` |
| C2 Dev (`N=746`) | `B4_flatZF_V3_a65` vs `A0_flat_knn` | `-1.21 pp` | `[-3.78, +1.23]` | — | `0.391` (n.s.) | `0.391` (n.s.) |
| C1 Locked Test (`N=19`) | `B3_V3` vs `B3_V2` (`F3`) | **`+26.32 pp`** | `[+10.53, +47.37]` | `5 / 0 (+5)` | `0.0625` | `0.0645` |
| C1 Locked Test (`N=19`) | `E13_B1_FlatZF_V3` vs `E13_B0_FlatZF_V2` | **`-21.05 pp`** | — | `0 / 4 (-4)` | — | — |
| C1 Locked Test (`N=19`) | `E13_B4_FlatZF_V3_a65` vs `E13_A0_flat_knn_V1` | **`-15.79 pp`** | `[-31.58, 0.00]` | `0 / 3 (-3)` | — | — |
| C2 Hist Holdout (`N=134`) | `B1_HierZF_V3` vs `B0_Hier_V2` | **`+12.69 pp`** | `[+3.73, +21.33]` | — | — | **`0.009475`** |
| C2 Hist Holdout (`N=134`) | `B4_flatZF_V3_a65` vs `B0_Hier_V2` | **`+14.93 pp`** | — | — | — | **`0.002887`** |
| C2 Hist Holdout (`N=134`) | `B3_V3` vs `B3_V2` | **`+13.43 pp`** | — | — | — | **`0.007916`** |

---

## 5. Missing-Branch Policy, Calibration & Branch Contribution (Section 12)
1. **`reweight_available_branch` vs `zero_fill`:** Replacing `reweight_available_branch` with `zero_fill` is the **single highest-impact architectural fix** inside `2-branch-kNN`, reducing Cohort 2 Dev `3.9/3.10` FPs from `63–76` down to **`0–1`** and lifting `B1_Hier` from `56.17%` to `62.60%` (`C2 Dev`) and `52.99%` (`B0`) to `65.67%` (`C2 Holdout`).
2. **Branch Contribution Balance (`artifacts/dev_cv/branch_contribution_dev.csv` & `locked_test`):**
   - On Cohort 2 Dev (`N=746`), `B1_HierZF_V3` shows **`41` rescued by Rubric vs `28` broken by Rubric (`net +13`)**, reversing the historically harmful `-44` net destruction in `B0_V2`.
   - On Cohort 1 Locked Test (`N=19`), `E13_B1_HierZF_V3` rescued `1` Sample miss (`CRAWL_CSV_141_DB_145` `[3.5]`) while `B4_FlatZF_V3` broke `3` Sample wins without rescuing any (`0 vs 3`).
3. **Probability Calibration (`calibration_dev_results.csv` & `calibration_locked_test.csv`):** Raw cosine similarity is **uncalibrated** (`raw cosine ∈ [0.70, 0.90]` does not equal true probability). Nested logistic calibration trained on Dev Pool achieved low error in-domain (`C2 Dev B4`: **`ECE = 0.0407`**, **`Brier = 0.1839`**), **but deteriorated sharply on Cohort 1 Locked Test (`E13_B4`: `ECE = 0.3073`, `Brier = 0.2620` vs `A0 ECE = 0.1954`)**, showing overconfidence under distribution shift (`N=19`).
4. **Principal Error Modes:**
   - **`1.9` ↔ `3.5` mutual confusion:** Top Dev error across both cohorts (`36` mutual errors in `C2_B4`, `13` `3.5->1.9` errors in `C1_F3_B4`).
   - **Flat `min_max` amplification bug:** When `min_max` scales weak Rubric similarities `[0.76, 0.80]` to `1.0`, Flat Late Fusion (`B1_FlatZF` / `B4`) overrides strong `Sample` consensus (`0.89`) even when Rubric discrimination is weak (`E13` Locked Test `31.58–42.11%`).
