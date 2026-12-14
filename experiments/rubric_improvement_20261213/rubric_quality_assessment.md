# Rubric Quality Assessment (Mandatory Standalone Report)

- **Experiment ID:** `rubric_improvement_20261213`
- **Evaluated Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe` ([`rubric_improved.yaml`](rubric_improved.yaml))
- **Previous Baseline:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`)
- **Evaluator Disclosure:** Conducted by a **single technical evaluator**; no independent second human annotator or official CTSV reviewer was available during this run. All semantic judgments are therefore **provisional**.

---

## 1. Quality Scorecard (0–4 Scale) & Hard-Gate Summary
Saved numerically in [`rubric_quality_scorecard.csv`](rubric_quality_scorecard.csv):

| Dimension | Score (0–4) | Hard Gate? | Supporting Evidence | Major Weakness | Required Action |
|---|---:|---|---|---|---|
| **A. Policy fidelity** | **2** *(Partially adequate)* | **YES — INCOMPLETE** | Expired `QĐ 1028/QĐ-KHTN-CTSV` (`04/09/2020`) status preserved verbatim; `0` points/rules invented; `3.6/3.11/6.4` kept `event_matchable: null`; `Q-001..Q-017` cited explicitly. | Active institutional DRL regulation is absent from workspace; `Q-001` (`3.5` catch-all) and `Q-005/Q-007/Q-009/Q-011/Q-012` lack official CTSV ruling. | Obtain current official HCMUS regulation and formal CTSV rulings on `Q-001..Q-017`. |
| **B. Semantic clarity** | **3** *(Good, provisional)* | No | Two-sided inclusion/exclusion/boundary rules across 18 criteria; fixed `3.9/3.10` footer traps (`0` FPs under `zero_fill` vs `63`); standalone `B3-V3` lifted `+12.06` to `+26.32 pp` across all cohorts. | `1.9 ↔ 3.5` (skill/AI talkshows) and `3.1 ↔ 1.6/4.6` remain sensitive to institutional convention; single-evaluator review. | Independent dual human & CTSV adjudication of `1.9 vs 3.5` and `3.1 vs 1.6/4.6`. |
| **C. Coverage & representativeness** | **2** *(Partially adequate)* | No | All `18` `event_matchable=true` criteria represented in `125` balanced train-only prototypes (`cap <= 8` empirical); `6` core criteria well covered across full posts + Official Sample. | `5` criteria have `<= 3` Dev families (`1.5, 2.2, 3.13, 4.2, 4.6`); `3.9` and `3.10` have `0` empirical examples; Locked Test covers only `6/18` criteria. | Collect verified CTSV positives and full announcements for the `10` sparse/zero criteria. |
| **D. Anchor reliability** | **3** *(Good)* | **YES — PASSED** | 100% of `125` anchors carry full source/family provenance; `42` suspicious + `61` unverified rows excluded; `0` Locked Test / CV fold overlap; `0` leaked DRL codes; `CHG-08` purged `3.3` noise. | `50` anchors are title-only `OFFICIAL_SAMPLE_VERIFIED` strings; `4` anchors carry `POTENTIALLY_STRONG_REVIEWED` status rather than URL-exact `STRONG_IDENTITY`. | Obtain rich post descriptions for Sample-only criteria and re-verify the 4 reviewed posts. |
| **E. Empirical validity** | **2** *(Partially adequate)* | **YES — LEAKAGE-FREE PASSED / GEN UNCONFIRMED** | Strict zero-leakage protocol passed; standalone `B3-V3` beat `B3-V2` in all 4 evals; `B1_HierZF` improved Cohort 2 Dev (`+9.12 pp`) and Holdout (`+12.69 pp`) with `+13` net Rubric rescue on C2 Dev. | Failed to improve complete `2-branch-kNN` Top-1 over `A0` (`57.89%`) or `B0_Hier_V2` (`57.89%`) on untouched `N=19` Locked Test; `E13_B4_FlatZF` dropped to `42.11%` (`ECE=0.3073`). | Collect a larger real-event Locked Test (`>= 5` families/criterion) and replace raw `min_max` flat fusion. |

*(Hard-Gate Rule: High scores in Dimensions B/D cannot override an incomplete Policy Fidelity gate or unconfirmed Locked Test generalization.)*

---

## 2. Dimension-by-Dimension Assessment

### 2.1 Dimension A — Policy Fidelity & Semantic Correctness (Score: 2/4)
- Consistent with `res/drl2025.pdf` (`QĐ 1028/QĐ-KHTN-CTSV`), keeping its `expired` metadata status (`accepted_for_mvp`).
- Did **not** invent scoring units, caps, student-role eligibility, or statutory rules for unresolved items `3.6`, `3.11`, and `6.4` (all remain `event_matchable: null`).
- Properly separated **activity-to-criterion classification** (`event_matchable: true`) from **role/attendance/award verification** (`3` verified non-event crawled posts quarantined in `artifacts/non_event_matchable_evidence.csv`).
- **Hard-gate limitation:** Because current post-2020 HCMUS DRL regulations are not in the workspace and CTSV has not adjudicated `Q-001` (`3.5` scope expansion to club games/AI talkshows), full statutory compliance **cannot yet be verified**.

### 2.2 Dimension B — Semantic Clarity & Discriminative Boundaries (Score: 3/4)
- **Concrete two-sided boundary clarification examples:**
  1. **`1.9` vs `3.5` (Top error pair):** `1.9` requires academic curriculum/research/faculty career focus (*Seminar Bộ môn Công nghệ Tri thức* `CRAWL_CSV_031_DB_031`; *Sinh viên ứng dụng tiếng Anh trong học tập* `CRAWL_CSV_027_DB_027`), whereas `3.5` covers extracurricular club life, cultural quizzes, and general e-sports/soft-skill events (*Workshop Decode the Silence* `CRAWL_CSV_120_DB_123`; *Southeast Asian Culture Quiz* `CRAWL_CSV_142_DB_146`). Yet generic tech/soft-skill talkshows (*Talkshow Trí tuệ nhân tạo hướng đến...* `CRAWL_CSV_156_DB_158` in Locked Test) remain genuinely ambiguous without CTSV policy clarification (`Q-001/Q-007`).
  2. **`4.3` vs `4.5`:** `4.3` captures direct voluntary labor/social care (*Vượt nắng* `CRAWL_CSV_177_DB_179`; *Bữa cơm yêu thương* `CRAWL_CSV_185_DB_186`), while `4.5` captures financial/in-kind fundraising even in workshop format (*Workshop Gây Quỹ Clay Your Dreams* `CRAWL_CSV_203_DB_201`; *Quyên góp Tủ sách yêu thương* `CRAWL_CSV_204_DB_202`).
  3. **`1.6` vs `3.1`:** `1.6` encompasses academic/STEM/foreign-language contests including mock TOEIC/VSTEP (`CRAWL_CSV_006_DB_006`) and Hackathons (`CRAWL_CSV_004_DB_004`), whereas `3.1` governs ideological, civic, historical, arts, and general-regulation quizzes (*Hồ Tùng Mậu* `CRAWL_CSV_097_DB_100`, *HCMUS Unlock the Rules* `CRAWL_CSV_103_DB_106`).
  4. **`3.9` / `3.10` Exclusion:** Stripping `Trường ĐH KHTN` / `ĐHQG-HCM` footer strings and adding exclusion rules completely eliminated false-positive magnetic attraction when `zero_fill` is enabled.

### 2.3 Dimension C — Coverage Matrix (`criterion_coverage.csv`)

| Criterion | Matchable | Positive Anchors | Distinct Families | C1 Families | C2 Dev Families | Archetypes | Boundary Ex. | Exclusion Ex. | Coverage Judgment | Dev Readiness |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `1.5` | `true` | 3 | 2 | 0 | 2 | 1 | 0 | 0 | `SPARSE_COVERAGE` | Provisional (Insufficient Test) |
| **`1.6`** | `true` | 11 | 8 | 11 | 30 | 2 | 1 | 0 | **`WELL_COVERED`** | Usable w/ Review Guard |
| **`1.9`** | `true` | 11* | 8 | 38 | 189 | 3 | 1 | 1 | **`WELL_COVERED`** | Core Supported (Monitor `1.9↔3.5`) |
| `2.2` | `true` | 2 | 1 | 0 | 1 | 0 | 0 | 0 | `SPARSE_COVERAGE` | Provisional (Insufficient) |
| `2.3` | `true` | 7 | 6 | 2 | 6 | 1 | 0 | 0 | `MODERATELY_COVERED` | Provisional (Sample-heavy) |
| **`3.1`** | `true` | 11 | 8 | 6 | 22 | 2 | 1 | 0 | **`WELL_COVERED`** | Manual Review (Weak Sample/Rubric precision) |
| `3.2` | `true` | 9 | 8 | 1 | 9 | 1 | 0 | 0 | `MODERATELY_COVERED` | Manual Review (`C2` Top-1 only `11–22%`) |
| `3.3` | `true` | 9 | 8 | 2 | 39 | 1 | 0 | 0 | `MODERATELY_COVERED` | Manual Review (`Q-009` mobilization needed) |
| **`3.5`** | `true` | 11* | 8 | 27 | 228 | 2 | 1 | 1 | **`WELL_COVERED`** | Usable w/ `Q-001` caveat |
| `3.6` | `null` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | `UNRESOLVED_NULL` | Blocked (`Q-002` CTSV gate) |
| `3.8` | `true` | 8 | 7 | 0 | 7 | 0 | 0 | 0 | `MODERATELY_COVERED` | Provisional (Title-only) |
| `3.9` | `true` | 1 | 0 | 0 | 0 | 0 | 0 | 0 | `ZERO_EMPIRICAL` | Manual Review Only |
| `3.10` | `true` | 1 | 0 | 0 | 0 | 0 | 0 | 0 | `ZERO_EMPIRICAL` | Manual Review Only |
| `3.11` | `null` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | `UNRESOLVED_NULL` | Blocked (`Q-003` CTSV gate) |
| `3.12` | `true` | 9 | 8 | 0 | 13 | 0 | 0 | 0 | `MODERATELY_COVERED` | Provisional (`C2` B4 F1 `0.52`) |
| `3.13` | `true` | 2 | 1 | 0 | 1 | 0 | 0 | 0 | `SPARSE_COVERAGE` | Provisional (Insufficient) |
| `4.2` | `true` | 4 | 3 | 0 | 3 | 0 | 0 | 0 | `SPARSE_COVERAGE` | Provisional (Insufficient) |
| **`4.3`** | `true` | 11* | 8 | 7 | 78 | 1 | 1 | 1 | **`WELL_COVERED`** | Core Supported (Monitor `4.3↔4.5`) |
| **`4.5`** | `true` | 10 | 8 | 6 | 66 | 1 | 1 | 0 | **`WELL_COVERED`** | Core Supported (`100%` LT `PREDICTED` w/ Sample) |
| `4.6` | `true` | 2 | 1 | 0 | 1 | 0 | 0 | 0 | `SPARSE_COVERAGE` | Provisional (Insufficient) |
| `6.4` | `null` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | `UNRESOLVED_NULL` | Blocked (`Q-004` CTSV gate) |

*(\*Note: `criterion_coverage.csv` counted positive anchors excluding the `3` `exclusion_example` anchors in `anchor_bank_train_only.csv`, so `anchor_bank_train_only.csv` totals `125` rows = `122` positive/core/boundary + `3` exclusion.)*

### 2.4 Dimension D — Anchor Reliability & Provenance (Score: 3/4)
- Passed the **Anchor Provenance Hard Gate**: every single anchor has `anchor_id`, `source_record_id`, `source_event_family_id`, `identity_verification_status`, and `created_from_split`.
- Excluded `38 CONFLICTING_EVIDENCE`, `4 WEAK_FUZZY_MATCH`, and `61 UNVERIFIED_MATCH` rows prior to dataset splitting.
- Capped empirical anchors at `<= 8` per criterion and stripped explicit DRL point/code strings from all texts.

### 2.5 Dimension E — Empirical Validity & Generalization (Score: 2/4)
- Passed the **Leakage-Free Hard Gate** (`0` overlap with Locked Test; nested Dev CV grouped by `event_family_id`).
- **Rubric Branch Standalone Improvement (`B3-V3 > B3-V2`):** Statistically significant in Cohort 1 Dev (`+24.71 pp`, `p = 0.000324`), Cohort 2 Dev (`+12.06 pp`, `p < 0.0005`), and Cohort 2 Holdout (`+13.43 pp`, `p = 0.0079`), and positive on untouched Cohort 1 Locked Test (`0%` → `26.32%`, `5/19` rescued vs `0` broken, `p = 0.0625`).
- **Complete `2-branch-kNN` Generalization Gap:** While `B1_HierZF_V3` and `B4_FlatZF_V3_a65` improved strongly on Dev CV and Cohort 2 Historical Holdout, on the untouched `N=19` Cohort 1 Locked Test `E13_B1_HierZF_V3` (`52.63%`, Top-3 `84.21%`, SelPrec `100% @ 21.05%`) and `E13_B4_FlatZF_V3` (`42.11%`) **did not outperform `E13_A0_flat_knn_V1` (`57.89%`) or `E13_B0_Hier_V2` (`57.89%`)**.

---

## 3. Standalone Answer to Key Rubric Readiness Questions
- **Is the Rubric semantically better than `rubric_v2`?** **Yes.** Substantive semantic representation, boundary clarity, and zero-shot Rubric-only matching improved consistently across every cohort.
- **Which criteria are ready vs provisional vs unsupported?**
  - **Strongest operational support (limited research scope):** `1.6, 1.9, 3.5, 4.3, 4.5` (subject to CTSV confirmation of `Q-001` & `Q-011`).
  - **Provisional / High review dependency:** `2.3, 3.1, 3.2, 3.3, 3.8, 3.12`.
  - **Insufficient evidence (`<= 3` Dev families or `0` samples):** `1.5, 2.2, 3.9, 3.10, 3.13, 4.2, 4.6`.
  - **Statutorily blocked (`null` matchability):** `3.6, 3.11, 6.4`.
- **Mandatory Acceptance Decision:** **`D. Insufficient evidence — Cannot conclude yet`** (see [`rubric_acceptance_decision.md`](rubric_acceptance_decision.md)).
