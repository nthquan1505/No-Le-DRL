# Only-Rubric v3.2 Classifier — Completion, Benchmark, and Operational Evaluation Report

> **Single Consolidated Deliverable:** `reports/only_rubric_v3_2_final_report.md`  
> **Run Timestamp (UTC):** `2026-12-13T15:46:56.043075+00:00`  
> **Scope Disclaimer:** This classifier predicts **event announcement type** against HCMUS DRL Rubric v3.2 only. It does **NOT** verify student attendance, completion, role, labor hours, certificates, or DRL point awards. Supervised accuracy/F1 metrics are strictly separated from unlabeled Shadow descriptive statistics.

## 1. Executive Summary

| Dimension | Status / Verdict | Evidence Summary |
|---|---|---|
| **Overall Task Status** | **PASSED** (Code + Tests + Multi-Axis CV + Locked Test + Shadow) | All 12 new Only-Rubric unit/integration tests pass (`12/12`); zero Sample branch access verified statically and at runtime; all protected production files retain identical pre/post SHA-256 checksums. |
| **Verified Rubric Source** | **`khtn-drl-rubric-v3.2-owner-refined`** | `experiments/rubric_v3_2_owner_refined/rubric_v3_2.yaml` (`SHA-256: 2372bf676b1411ab...`), `12` `event_matchable: true` / `39` `false` / `0` `null` across `4` dynamically eligible groups (`C1–C4`), `12` resolved and `5` open policy questions. |
| **Best Ranking Configuration (Full-Post)** | **`A5_GLOBAL` (`Q3_TITLE_DESC_FORMAT` + `multi_prototype_contrastive` + `family_weighted[mean]` + `CHILD_AGGREGATION` + `GLOBAL_CRITERION`)** | Track A C1 Dev CV (`N=85`, 5-fold leak-safe): **Criterion Macro-F1 = `0.6130`** (`95% CI [0.4420, 0.7379]`), Criterion Top-1 Acc = **`68.24%`**, Top-3 = **`88.24%`**, Group Acc (Stage 1) = **`82.35%`**, Group Macro-F1 = **`0.7268`**. Beats leakage-safe `v3.1` Q3 baseline (`0.5291` Macro-F1 / `60.00%` Acc) by **`+0.0839` Macro-F1 (`+8.24 pp` Acc)** and beats `v3.2 official_only` (`0.3626` / `41.18%`) by **`+0.2504` Macro-F1 (`+27.06 pp` Acc)**. |
| **Frozen Locked Test Generalization (`N=19`)** | **Consistent Ranking; High Abstention** | Track C Locked Test (`N=19`, `19` families, `0` anchor overlap): **Criterion Top-1 Acc = `68.42%` (`13/19`)**, **Criterion Macro-F1 = `0.6248`**, **Top-3 = `84.21%`**, **Group Acc (Stage 1) = `78.95%` (`15/19`)**. However, `19/19` route to `NEEDS_REVIEW` under strict `min_criterion_margin=0.015` due to tight E5 cosine margins. |
| **Title-Only 12-Class Coverage (`N=728`)** | **Title-Only Regime Caveat** | On Track B C2 Dev CV (`N=728`, `Q1` title-only, all `12/12` criteria), `multi_prototype` *without* contrastive penalty (`top2_mean`) reaches **`48.08%` Crit Acc / `0.4141` Macro-F1 / `70.05%` Group Acc**, outperforming full-post contrastive `mean` (`40.11%` / `0.3473`). Full post descriptions (`Q2/Q3`) are essential for fine-grained Only-Rubric quality. |
| **Unlabeled Shadow (`drl_database.db`, Real `N=116`)** | **Operational / Descriptive Only** | With E5-calibrated guard (`contrastive_conflict_gap=0.0`, `min_predict_score=0.76`, `min_criterion_margin=0.015`): **`22/116` (`19.0%`) `PREDICTED`**, **`94/116` (`81.0%`) `NEEDS_REVIEW`**, **`0/116` `NO_MATCH`** (vs `10/116` `PREDICTED` under initial `gap=0.015`). `3` `[Demo]` events evaluated separately (`3/3` rank onto expected criteria, `3/3` `NEEDS_REVIEW`). Zero accuracy/F1 claims on shadow data. |
| **Deployment Verdict & Confidence Level** | **SHADOW-ONLY / HUMAN-IN-THE-LOOP TRIAGE** (**Moderate** confidence on ranking; **Low** confidence on autonomous auto-accept) | **Not ready for unattended production auto-accept.** Broad group triage (`~79–82%` full-post) and Top-3 criterion retrieval (`88–94%`) are genuinely useful for human-assisted review, but narrow E5 cosine margins keep high-precision auto-accept coverage low (`12.94%` at `90.91%` criterion precision on C1 Dev CV), `QĐ 1028/QĐ-KHTN-CTSV` is expired, and `5` policy questions remain open. |

## 2. Scope & Provenance

| Artifact / Parameter | Value / Path | Version / SHA-256 / Status |
|---|---|---|
| Repository Root | `c:/Users/Dell/Desktop/HOCTAP/HCMUS/CT/VA DRL/No-Le-DRL` | Branch `classification_experiments`, Commit `3c8335c84fe9c0652538b3d1312bad4062bcf37c` |
| **Active Rubric v3.2 (Authoritative)** | `experiments\rubric_v3_2_owner_refined\rubric_v3_2.yaml` | `khtn-drl-rubric-v3.2-owner-refined` / `2372bf676b1411aba6c2d6b40f71ac110feeea2a1afe92b4672aa39e86d2dac8` (`218,558` B; generated `2026-12-13T15:07:56+00:00`) |
| **Rubric v3.2 Anchor Bank** | `experiments/rubric_v3_2_owner_refined/anchor_bank_v3_2_train_only.csv` | `74afda5dbc034fb37212124140b0a91f6253d50311a48e6eef381382bcff9874` (`107` rows, `0` Locked Test families) |
| Normative Regulatory Basis | `res/drl2025.pdf` (`QĐ 1028/QĐ-KHTN-CTSV`, `04/09/2020`) | `official_legal_status: expired`, `mvp_source_status: accepted_for_mvp` (`SHA-256: 88eede78085663fc...`) |
| Reference Baseline Rubric v3.1 | `experiments/rubric_improvement_20261213/rubric_improved.yaml` + `anchor_bank_train_only.csv` | `khtn-drl-rubric-v3.1-improved-leakage-safe` / `2fc2bccaaac4bb3a...` (reference baseline only) |
| Embedding Model | `intfloat/multilingual-e5-small` (local HF offline snapshot) | Revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`, `384`-d `float32`, mean pooling, L2-normalized, CPU, `query: ` / `passage: ` prefixes |
| Python / Runtime Stack | `.venv` Python `3.13.9` | `torch 2.15.0+cpu`, `sentence-transformers 6.3.0`, `scikit-learn 1.9.1`, `numpy 2.5.5`, `pandas 3.1.1`, `pytest 9.2.0` (`ruff`/`mypy`: NOT INSTALLED) |
| Shadow Database (Read-Only WAL Snapshot) | `drl_database.db` (`442,368` B) + `-wal` (`0` B) + `-shm` (`32,768` B) | `db SHA-256: ae75b9bc92b4df0e2a7a56fe443f80e5b44bc84deb03fefde5f6e4359766c4ad` (untouched; copied to `%TEMP%` + `sqlite3.backup()`) |
| Sample Branch Usage | **NONE (`0` calls, `0` imports)** | Verified statically via AST check and at runtime via poisoned `SampleRetriever` test. |

## 3. Preflight & Rubric v3.2 Schema Audit

### 3.1 Candidate Rubric Inventory Checked in Preflight

| Path | Size (B) | SHA-256 (prefix) | Internal `meta.version` | Groups | Criteria | `event_matchable` (`T / F / Null`) | Role |
|---|---:|---|---|---:|---:|---|---|
| `experiments/rubric_v3_2_owner_refined/rubric_v3_2.yaml` | 218,558 | `2372bf676b1411ab` | `khtn-drl-rubric-v3.2-owner-refined` | 6 (4 eligible) | 51 | **12 / 39 / 0** | **Selected Authoritative v3.2** |
| `experiments/rubric_v3_2_owner_refined/rubric_v3_2.json` | 253,800 | `e7c2e761446b9edf` | `khtn-drl-rubric-v3.2-owner-refined` | 6 (4 eligible) | 51 | 12 / 39 / 0 | JSON mirror of YAML |
| `experiments/rubric_improvement_20261213/rubric_improved.yaml` | 214,019 | `2fc2bccaaac4bb3a` | `khtn-drl-rubric-v3.1-improved-leakage-safe` | 6 (4 eligible) | 51 | 18 / 30 / 3 | Reference Baseline Only |
| `outputs/rubric_rebuild_v2/rubric_v2.yaml` | 135,667 | `694d7a36efcc2ec6` | `rubric-v2` | 6 | 51 | 18 / 30 / 3 | Historical v2 (unused) |
| `data/raw/rubric.yaml` | 154,180 | `28683080df6fa6d2` | `khtn-2025-26-verified-v5-mvp` | 6 | 51 | 21 / 30 / 0 | Legacy production (untouched) |

### 3.2 Rubric v3.2 Internal Consistency & Prototype Inventory

- **Schema Integrity (`RubricV32Loader.load(..., strict=True)`):** **PASSED** (`0` duplicate criterion refs, `0` invalid `group_ref` mappings, `0` `null`/invalid `event_matchable` values, string IDs preserved so `"3.1"` and `"3.10"` remain distinct).
- **Dynamic Eligible Scope:** `4` groups (`C1, C2, C3, C4`; `C5` and `P` excluded dynamically because they contain `0` `event_matchable: true` criteria) and `12` criteria (`1.6, 1.9, 2.3, 3.1, 3.2, 3.3, 3.5, 3.8, 4.2, 4.3, 4.5, 4.6`, with `4.6` flagged `edge_case: true`, `operational_priority: low_frequency_edge_case`).
- **Policy Questions:** `12` resolved by Project Owner (`Q-001..Q-004, Q-006..Q-008, Q-010..Q-014`); **`5` remain open** (`Q-005` competition boundaries, `Q-009` `3.3` mobilization signals, `Q-015` PDF appendix layout anomalies, `Q-016` per-item repeat/dedup caps, `Q-017` academic vs hobby club recruitment).
- **Anchor Bank v3.2 Audit (`107` rows, `0` exact duplicates, `0` near-duplicates):** `anchor_type` = `81` `typical_example`, `17` `core_semantic`, `6` `boundary_example`, `3` `exclusion_example`; `identity_verification_status` = `39` `STRONG_IDENTITY`, `38` `OFFICIAL_SAMPLE_VERIFIED`, `26` `POLICY_PDF`, `4` `POTENTIALLY_STRONG_REVIEWED`. Every row maps to one of the `12` active criteria (`0` non-matchable leakage).

**Frozen Multi-Prototype Bank (`N = 174` prototypes total; `0` exact duplicates, `0` near-duplicates removed):**

| Prototype Family | Polarity | Count (`n / 174`) | Quality Weight (`DEFAULT_FAMILY_WEIGHTS`) | Provenance Basis |
|---|---|---:|---:|---|
| `group_profile` | positive (stage=group) | 4 | N/A (Stage 1) | Rubric `groups[*].group_semantic_summary` |
| `official_definition` | positive (stage=criterion) | 12 | 1.00 | Rubric `official_name` + `official_text` + `plain_language_summary` |
| `semantic_profile` | positive (stage=criterion) | 12 | 0.95 | Rubric `semantic_description` + `positive_scope` + `inclusion_rules` |
| `archetype` | positive (stage=criterion) | 14 | 0.90 | Rubric structured `archetypes[*]` (0–3 per criterion) |
| `verified_anchor` | positive (stage=criterion) | 94 | 1.00 | `POLICY_PDF`, `STRONG_IDENTITY`, `OFFICIAL_SAMPLE_VERIFIED` train anchors |
| `partial_anchor` | positive (stage=criterion) | 10 | 0.80 | `POTENTIALLY_STRONG_REVIEWED` & `boundary_example` anchors |
| `exclusion_contrastive` | negative (anti-confusion) | 28 | penalty `w=0.25` | Anchor `exclusion_example` + Rubric `contrastive_examples` + `exclusion_rules` |

| Active Criterion | Group | Positive Prototypes | Negative/Contrastive Prototypes | Archetypes | Edge Case / Open Q |
|---|---|---:|---:|---:|---|
| `1.6` | `C1` | 15 | 3 | 2 | Q-005 |
| `1.9` | `C1` | 16 | 4 | 3 | — |
| `2.3` | `C2` | 10 | 2 | 1 | — |
| `3.1` | `C3` | 15 | 4 | 2 | Q-005 |
| `3.2` | `C3` | 12 | 1 | 1 | — |
| `3.3` | `C3` | 12 | 1 | 1 | Q-009 (mobilization guard) |
| `3.5` | `C3` | 15 | 4 | 2 | Q-005 |
| `3.8` | `C3` | 10 | 2 | 0 | — |
| `4.2` | `C4` | 6 | 1 | 0 | — |
| `4.3` | `C4` | 14 | 3 | 1 | — |
| `4.5` | `C4` | 13 | 2 | 1 | — |
| `4.6` | `C4` | 4 | 1 | 0 | `edge_case=true` (Q-012), Q-005 |

## 4. Data Audit & Leakage Control

### 4.1 Evaluation Cohorts & Leakage Audit

| Track / Dataset | Source File | Rows Used (`N`) | Excluded Rows & Reason | Families | Criteria Covered | Text Fields | Label Provenance & Leakage Control |
|---|---|---:|---|---:|---|---|---|
| **Track A — C1 Dev CV** | `train_manifest.csv` (`68`) + `dev_manifest.csv` (`17`) | **85** | `0` (all 85 in v3.2 12 active criteria) | 81 | 9/12 (`3.8, 4.2, 4.6` absent) | `title_sanitized`, `description_sanitized`, `format` (`Q1/Q2/Q3`) | Verified Facebook posts joined to CTSV `Ma_Muc`; DRL codes stripped (`F3`). **Preflight caught `34` train + `9` dev family overlaps in `anchor_bank_v3_2_train_only.csv`** -> enforced per-fold `exclude_family_ids + exclude_splits + exclude_normalized_texts` (**`8.6` anchors filtered/fold**, `0%` fold leakage). |
| **Track B — C2 Dev CV** | `artifacts/cohort2_dev_cv_manifest.csv` (`746`) | **728** | `18` reclassified `event_matchable: false` in v3.2 (`1.5:2, 2.2:1, 3.12:14, 3.13:1`) | 670 | **12/12** (all active criteria, incl. `3.8:7, 4.2:7, 4.6:1`) | `title` only (`Q1_TITLE`) | Official CTSV `activities_sample.csv` `Ma_Muc`. **Preflight caught `38` exact normalized title overlaps with anchor bank** -> enforced per-fold family + split + normalized-title filtering (`0%` fold leakage). |
| **Track C — C1 Locked Test** | `locked_test_manifest.csv` | **19** | `0` | 19 | 6/12 (`1.6:2, 1.9:8, 3.1:2, 3.5:5, 4.3:1, 4.5:1`) | `title_sanitized`, `description_sanitized`, `format` (`Q1/Q2/Q3`) | **`0` family overlap & `0` text overlap** with `anchor_bank_v3_2_train_only.csv`. Evaluated once after freezing ranker. *Disclosure:* previously evaluated once for Rubric v3.1 in an earlier research cycle, never inspected/used to tune v3.2 or Only-Rubric config. |
| **Track D — C2 Historical Holdout** | `artifacts/cohort2_historical_holdout_manifest.csv` (`134`) | **131** | `3` reclassified `false` (`1.5:1, 3.12:2`) | 123 | 11/12 (`4.6` absent) | `title` only (`Q1_TITLE`) | Explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** (historical exposure prior to v3.1); reported as secondary reference only. |
| **Track E — Shadow DB (Real)** | `drl_database.db` WAL-safe snapshot (`event_id` 1..116) | **116** | `0` cancelled; `3` `[Demo]` split out separately | 116 titles (`0` exact dup) | Unlabeled | `title` (116/116), `description` (116/116), `raw_format` (116/116), `semantic_format` (111/116) | `events.category` (`62/116` populated) is **untrusted old output** -> stripped before inference and **NEVER used as ground truth**. **`7` real events had substring overlap with positive anchors** -> evaluated via explicit sensitivity analysis. |
| **Track E — Shadow DB (Demo)** | `drl_database.db` (`event_id` 117..119) | **3** | Separated from real events | 3 | Unlabeled | Full (`title`, `description`, `format`) | Synthetic `[Demo]` rows reported strictly in a separate subsection. |

### 4.2 Baseline Leakage Audit Finding (v3.1 Reference)

During initial execution, our preflight verification detected that `BASE_V31_Q2_MULTI` initially fell back to embedded YAML anchors when `anchor_bank_v3_1_train_only.csv` was not found, filtering `0.0` anchors/fold and artificially inflating v3.1 C1 Dev CV to `0.7529` Macro-F1. We immediately corrected the baseline path to the actual `experiments/rubric_improvement_20261213/anchor_bank_train_only.csv` (`8.6` anchors filtered/fold on C1, `15.4`/fold on C2), restoring a strictly paired, leakage-free v3.1 baseline (`0.4996` Macro-F1 on Q2, `0.5291` on Q3).

## 5. Final Only-Rubric v3.2 Architecture

Implemented as a clean, standalone package under `src/classification/only_rubric/` and registered in `AlgorithmRegistry` as `only_rubric_v3_2` without touching `SampleRetriever`, `sample_embeddings.npy`, or `configs/classification_config.yaml`.

```mermaid
flowchart TD
    IN["Event Input (title, description, format) — db category stripped"] --> Q["Query Text Builder (Q1 / Q2 / Q3; strips online/offline)"]
    RUB["Rubric v3.2 YAML + Train-Only Anchor Bank"] --> LDR["RubricV32Loader (dynamic true/false/null, string IDs, SHA-256)"]
    LDR --> PB["RubricPrototypeBuilder (family separation, dedup, fold-safe filter)"]
    PB --> EC["RubricEmbeddingCache (SHA-keyed invalidation, E5-small)"]
    Q --> EC
    EC --> CR["CriterionRetriever (within-family pooling -> family_weighted -> contrastive penalty)"]
    EC --> GS["GroupScorer (DIRECT_GROUP / CHILD_AGGREGATION / HYBRID_GROUP)"]
    CR --> GS
    GS --> SC["Candidate Scoping (GLOBAL_CRITERION or SOFT_HIERARCHICAL)"]
    CR --> SC
    SC --> RV["RubricRuleValidator (eligibility, boundary pairs, 3.3 cue, edge-case, non-event, contrastive conflict)"]
    RV --> DH["OnlyRubricDecisionHandler (native 7-axis policy: PREDICTED / NEEDS_REVIEW / NO_MATCH)"]
    DH --> SER["Output Serializer (provenance, SHA-256, scores, evidence, guards)"]
```

| Module | Responsibility |
|---|---|
| `rubric_loader.py` | Dynamically loads Rubric v3.2 YAML + provenance CSV, preserves string IDs (`3.1 != 3.10`), tracks `true/false/null/invalid`, computes SHA-256, and enforces leakage-safe fold/family/text filtering. |
| `prototype_builder.py` | Builds structured prototypes across 7 explicit families (`group_profile`, `official_definition`, `semantic_profile`, `archetype`, `verified_anchor`, `partial_anchor`, `exclusion_contrastive`), deduplicating exact & near-duplicate anchors (`Jaccard >= 0.88`). |
| `embedding_cache.py` | Deterministic cache keyed by `rubric_sha256 + anchor_bank_sha256 + model_name + model_revision + schema_version + composition + filter_fingerprint + preprocessing_version`. Auto-invalidates on Rubric SHA change. |
| `group_scorer.py` | Supports `DIRECT_GROUP`, `CHILD_AGGREGATION` (`max`/`top2_mean`/`mean`), and `HYBRID_GROUP` (`w_direct`), plus margin-safe soft group expansion. |
| `criterion_retriever.py` | Prevents prototype-count bias by pooling *within* each family first, then combining across families (`max` / `top_k_mean` / `family_weighted`), with bounded contrastive penalty and `GLOBAL_CRITERION` / `SOFT_HIERARCHICAL` scoping. |
| `rule_validator.py` | Checks observable announcement cues only: `GUARD_ELIGIBILITY`, `GUARD_NON_EVENT_SIGNAL` (`6.4, 2.2, 3.14/1.8`), `GUARD_3_3_MOBILIZATION` (`Q-009`), `GUARD_EDGE_CASE` (`4.6`), `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_INSUFFICIENT_EVIDENCE`, and 5 Rubric boundary guards (`1.9↔3.5`, `1.6↔3.5`, `3.1↔3.5`, `4.3↔4.5`, `3.8↔1.9`). |
| `decision_handler.py` | Native standalone Only-Rubric policy (`PREDICTED` / `NEEDS_REVIEW` / `NO_MATCH` / `SKIPPED_NOT_EVENT`) evaluating top-1 score, criterion margin, group margin, multi-family support, positive-vs-negative gap, blocking guards, and optional validated calibrator (never treats cosine as probability). |
| `serializer.py` & `classifier.py` | Full JSON-serializable output contract + standalone `OnlyRubricClassifier` + `AlgorithmRegistry` adapter `OnlyRubricAlgorithmAdapter` (`only_rubric_v3_2`). |

## 6. Controlled Experiment Matrix

All paired experiments used the exact same E5-small revision (`614241f622f53c4eeff9890bdc4f31cfecc418b3`), NFC whitespace normalization, `query: ` / `passage: ` prefixes, and identical 5-fold grouped splits (`seed=42`).

| Axis | Variants Tested | Fixed Controls / Omission Rationale |
|---|---|---|
| **Baselines** | `BASE_V31_Q2_MULTI_LEAKSAFE`, `BASE_V31_Q3_MULTI_LEAKSAFE`, `C2_V31_REF_LEAKSAFE`, `A1_OFFICIAL_ONLY`, `A1_OFFICIAL_SEMANTIC` | Same fold-safe anchor filtering (`anchor_bank_train_only.csv` for v3.1). |
| **Query Profile** | `Q1_TITLE` (`query: {title}`), `Q2_TITLE_DESC` (`query: {title} {description}`), `Q3_TITLE_DESC_FORMAT` (`query: {title}. Hình thức: {semantic_format}. {description}`, stripping `online/offline/trực tiếp/trực tuyến`) | Evaluated paired on C1 Dev CV (`N=85`, plus cross-checked under `AGG_MAX`). Track B (`N=728`) has title-only inputs (`Q1`). |
| **Prototype Composition** | `official_only`, `official_semantic`, `multi_prototype` (no contrastive), `multi_prototype_contrastive` (`w ∈ {0.15, 0.25, 0.40}`) | Full Cartesian product (`3 × 6 × 7 × 7 × 6`) omitted to prevent multiple-testing overfitting on `N=85`; staged ablation used instead. |
| **Prototype Aggregation** | `max`, `top_k_mean` (`k=2`), `family_weighted` (`within ∈ {max, top2_mean, mean}`), empirical-boost weights, definition-boost weights | Prevents anchor-count bias (`4` vs `16` prototypes across criteria). |
| **Group Scoring** | `DIRECT_GROUP`, `CHILD_AGGREGATION` (`max`, `top2_mean`), `HYBRID_GROUP` (`w_direct ∈ {0.15, 0.25, 0.35, 0.50}`) | Evaluated directly on Group Accuracy, Group Macro-F1, and Group Top-2 Recall. |
| **Candidate Strategy** | `GLOBAL_CRITERION`, `SOFT_HIERARCHICAL` (`K ∈ {1, 2, 3}`, `expand_margin ∈ {0.0, 0.02, 0.03}`) | Tracks `pruned_global_top1` count to quantify recall loss from group pruning. |
| **Decision Policy** | Legacy Two-Branch baseline (`0.78 / 0.08 / 0.05`); Validation grid (`min_predict_score ∈ [0.76..0.88] × min_criterion_margin ∈ [0.005..0.045]`); initial `contrastive_conflict_gap=0.015` vs E5-calibrated `0.0`; Nested OOF Logistic Calibration | Selected strictly on Validation CV after freezing the ranker. |

## 7. Validation Results (Leakage-Safe 5-Fold Grouped CV)

### 7.1 Track A — Primary Full-Post Benchmark (Cohort 1 Dev CV, `N = 85`, `81` Families, `9` Observed Criteria)

*All metrics below are **supervised** out-of-fold predictions (`N = 85` denominator). Primary selection metric: **Criterion Macro-F1 (Observed 9)**.*

| Experiment ID | Axis | Crit Top-1 Acc | **Crit Macro-F1 (Obs 9)** | Crit Weighted-F1 | Crit Top-3 Acc | MRR | Group Acc (S1) | Group Macro-F1 (S1) | Pruned Global Top-1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BASE_V31_Q2_MULTI_LEAKSAFE` | baseline_v31_leaksafe | 61.18% | 0.4996 | 0.6190 | 92.94% | 0.7590 | 76.47% | 0.7456 | 0 |
| `BASE_V31_Q3_MULTI_LEAKSAFE` | baseline_v31_leaksafe | 60.00% | 0.5291 | 0.6242 | 89.41% | 0.7451 | 77.65% | 0.7596 | 0 |
| `A1_OFFICIAL_ONLY` | prototype_composition | 41.18% | 0.3626 | 0.3939 | 78.82% | 0.6151 | 64.71% | 0.5892 | 0 |
| `A1_OFFICIAL_SEMANTIC` | prototype_composition | 63.53% | 0.4957 | 0.6048 | 89.41% | 0.7731 | 74.12% | 0.7267 | 0 |
| `A1_MULTI_NO_CONTRAST` | prototype_composition | 64.71% | 0.5509 | 0.6250 | 94.12% | 0.7955 | 76.47% | 0.6943 | 0 |
| `A1_MULTI_CONTRAST_W15` | prototype_composition | 67.06% | 0.5550 | 0.6561 | 94.12% | 0.8057 | 77.65% | 0.6890 | 0 |
| `A1_MULTI_CONTRAST_W25` | prototype_composition | 67.06% | 0.5585 | 0.6598 | 92.94% | 0.7984 | 78.82% | 0.6981 | 0 |
| `A1_MULTI_CONTRAST_W40` | prototype_composition | 64.71% | 0.5261 | 0.6328 | 92.94% | 0.7735 | 76.47% | 0.6646 | 0 |
| `A2_AGG_MAX` | aggregation | 50.59% | 0.3666 | 0.4827 | 78.82% | 0.6543 | 65.88% | 0.5915 | 0 |
| `A2_AGG_TOP2_FAMILY_MEAN` | aggregation | 57.65% | 0.4043 | 0.5167 | 83.53% | 0.7182 | 76.47% | 0.7492 | 0 |
| `A2_AGG_FAM_WEIGHTED_MAX` | aggregation | 67.06% | 0.5637 | 0.6543 | 92.94% | 0.7959 | 78.82% | 0.7101 | 0 |
| `A2_AGG_FAM_WEIGHTED_TOP2` | aggregation | 67.06% | 0.5585 | 0.6598 | 92.94% | 0.7984 | 78.82% | 0.6981 | 0 |
| `A2_AGG_FAM_WEIGHTED_MEAN` | aggregation | 68.24% | 0.5773 | 0.6759 | 94.12% | 0.8020 | 80.00% | 0.7153 | 0 |
| `A2_AGG_FAM_WEIGHTED_EMP_BOOST` | aggregation | 68.24% | 0.5615 | 0.6669 | 89.41% | 0.7976 | 77.65% | 0.6863 | 0 |
| `A2_AGG_FAM_WEIGHTED_DEF_BOOST` | aggregation | 64.71% | 0.5411 | 0.6304 | 92.94% | 0.7890 | 76.47% | 0.6824 | 0 |
| `A3_QUERY_Q1_TITLE` | query_representation | 54.12% | 0.4758 | 0.5727 | 76.47% | 0.6622 | 72.94% | 0.6613 | 0 |
| `A3_QUERY_Q2_TITLE_DESC` | query_representation | 68.24% | 0.5773 | 0.6759 | 94.12% | 0.8020 | 80.00% | 0.7153 | 0 |
| `A3_QUERY_Q3_TITLE_DESC_FORMAT` | query_representation | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |
| `A3_CROSSCHECK_MAX_Q1_TITLE` | query_crosscheck | 31.76% | 0.3227 | 0.3688 | 60.00% | 0.4780 | 51.76% | 0.5442 | 0 |
| `A3_CROSSCHECK_MAX_Q2_TITLE_DESC` | query_crosscheck | 49.41% | 0.3543 | 0.4625 | 77.65% | 0.6498 | 65.88% | 0.5915 | 0 |
| `A3_CROSSCHECK_MAX_Q3_TITLE_DESC_FORMAT` | query_crosscheck | 50.59% | 0.3615 | 0.4578 | 77.65% | 0.6573 | 64.71% | 0.5670 | 0 |
| `A4_GRP_DIRECT` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 56.47% | 0.4343 | 0 |
| `A4_GRP_CHILD_MAX` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |
| `A4_GRP_CHILD_TOP2` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 72.94% | 0.6486 | 0 |
| `A4_GRP_HYBRID_W15` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 76.47% | 0.6772 | 0 |
| `A4_GRP_HYBRID_W25` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 71.76% | 0.6241 | 0 |
| `A4_GRP_HYBRID_W35` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 68.24% | 0.5825 | 0 |
| `A4_GRP_HYBRID_W50` | group_scoring | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 65.88% | 0.5486 | 0 |
| **`A5_GLOBAL`** | candidate_strategy | 68.24% | **0.6130** | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |
| `A5_SOFT_K1_HARD` | candidate_strategy | 68.24% | 0.6130 | 0.6849 | 82.35% | 0.7529 | 82.35% | 0.7268 | 0 |
| `A5_SOFT_K1_EXP02` | candidate_strategy | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |
| `A5_SOFT_K2_HARD` | candidate_strategy | 68.24% | 0.6130 | 0.6849 | 89.41% | 0.7853 | 82.35% | 0.7268 | 0 |
| `A5_SOFT_K2_EXP03` | candidate_strategy | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |
| `A5_SOFT_K3_EXP02` | candidate_strategy | 68.24% | 0.6130 | 0.6849 | 88.24% | 0.7990 | 82.35% | 0.7268 | 0 |

- **Family-Clustered Bootstrap 95% CIs (`B = 1000`, `seed = 42`, `81` families) for `A5_GLOBAL` (`N = 85`):**
  - Criterion Top-1 Accuracy: `68.24%` (`95% CI [58.33%, 77.28%]`)
  - Criterion Macro-F1 (Obs 9): `0.6130` (`95% CI [0.4420, 0.7379]`); Macro-F1 over all 12 active criteria = `0.4598` (3 criteria have `0` support in C1).
  - Stage-1 Group Accuracy: `82.35%` (`95% CI [74.12%, 90.12%]`), Group Macro-F1: `0.7268` (`95% CI [0.6246, 0.8695]`).
- **Group Pruning Impact (`A5`):** Because `CHILD_AGGREGATION (max)` scores each group by its strongest eligible child criterion, Top-1 group always contains the global Top-1 criterion (`pruned_global_top1 = 0`), while `SOFT_HIERARCHICAL K=1` without expansion lowers Criterion Top-3 Recall from `88.24%` to `82.35%` by discarding runner-up criteria in competing groups. `GLOBAL_CRITERION` preserves full cross-group runner-up recall and accurate `criterion_margin` computation with zero extra latency.

#### Track A Per-Group & Per-Criterion Breakdown (`A5_GLOBAL`, `N = 85`)

| Group | Support (`n / 85`) | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `C1` | 41 (48.2%) | 88.64% | 95.12% | 0.9176 |
| `C2` | 2 (2.4%) | 28.57% | 100.00% | 0.4444 |
| `C3` | 31 (36.5%) | 95.00% | 61.29% | 0.7451 |
| `C4` | 11 (12.9%) | 71.43% | 90.91% | 0.8000 |

**Track A Group Confusion Matrix (`N = 85`):**

| True \\ Pred | `C1` | `C2` | `C3` | `C4` | Total |
|---|---:|---:|---:|---:|---:|
| **`C1`** | 39 | 1 | 1 | 0 | **41** |
| **`C2`** | 0 | 2 | 0 | 0 | **2** |
| **`C3`** | 5 | 3 | 19 | 4 | **31** |
| **`C4`** | 0 | 1 | 0 | 10 | **11** |

| Criterion | Support (`n / 85`) | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `1.6` | 10 (11.8%) | 64.29% | 90.00% | 0.7500 |
| `1.9` | 31 (36.5%) | 90.00% | 87.10% | 0.8852 |
| `2.3` | 2 (2.4%) | 28.57% | 100.00% | 0.4444 |
| `3.1` | 6 (7.1%) | 50.00% | 50.00% | 0.5000 |
| `3.2` | 1 (1.2%) | 50.00% | 100.00% | 0.6667 |
| `3.3` | 2 (2.4%) | 100.00% | 50.00% | 0.6667 |
| `3.5` | 22 (25.9%) | 88.89% | 36.36% | 0.5161 |
| `4.3` | 6 (7.1%) | 45.45% | 83.33% | 0.5882 |
| `4.5` | 5 (5.9%) | 66.67% | 40.00% | 0.5000 |

**Track A Criterion Confusion Matrix (`N = 85`):**

| True \\ Pred | `1.6` | `1.9` | `2.3` | `3.1` | `3.2` | `3.3` | `3.5` | `3.8` | `4.3` | `4.5` | Total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`1.6`** | 9 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | **10** |
| **`1.9`** | 3 | 27 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | **31** |
| **`2.3`** | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | **2** |
| **`3.1`** | 1 | 0 | 1 | 3 | 0 | 0 | 0 | 1 | 0 | 0 | **6** |
| **`3.2`** | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | **1** |
| **`3.3`** | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | **2** |
| **`3.5`** | 1 | 3 | 1 | 3 | 1 | 0 | 8 | 1 | 3 | 1 | **22** |
| **`3.8`** | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | **0** |
| **`4.3`** | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 5 | 0 | **6** |
| **`4.5`** | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 2 | **5** |

### 7.2 Track B — 12-Class Title-Only Coverage Benchmark (Cohort 2 Dev CV, `N = 728`, `670` Families, `Q1_TITLE`)

*All metrics below are **supervised** out-of-fold predictions (`N = 728` denominator, all `12/12` active v3.2 criteria covered).*

| Experiment ID | Crit Top-1 Acc | Crit Macro-F1 (12) | Crit Weighted-F1 | Crit Top-3 Acc | MRR | Group Acc (S1) | Group Macro-F1 (S1) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `C2_V31_REF_LEAKSAFE` | 36.81% | 0.4614 | 0.4268 | 62.23% | 0.5106 | 67.03% | 0.6265 |
| `C2_V32_OFFICIAL_ONLY` | 36.13% | 0.3407 | 0.3873 | 64.01% | 0.5204 | 63.60% | 0.5339 |
| `C2_V32_OFFICIAL_SEMANTIC` | 43.54% | 0.4011 | 0.4445 | 70.74% | 0.5869 | 69.09% | 0.5990 |
| `C2_V32_MULTI_NO_CONTRAST` | 48.08% | 0.4141 | 0.4969 | 74.04% | 0.6218 | 70.05% | 0.6130 |
| `C2_V32_BEST_RANKER_Q1` | 40.11% | 0.3473 | 0.4460 | 62.36% | 0.5307 | 63.60% | 0.5473 |
| `C2_V32_AGG_MAX` | 36.26% | 0.3368 | 0.3935 | 61.54% | 0.5113 | 60.99% | 0.5282 |
| `C2_V32_DIRECT_GROUP` | 40.11% | 0.3473 | 0.4460 | 62.36% | 0.5307 | 60.03% | 0.4999 |
| `C2_V32_HYBRID_W25` | 40.11% | 0.3473 | 0.4460 | 62.36% | 0.5307 | 68.27% | 0.5764 |

**Key Cross-Regime Insight:** On short title-only inputs (`N = 728`, no description/format), `C2_V32_MULTI_NO_CONTRAST` (`family_weighted`, `top2_mean`, no contrastive penalty) achieves **`48.08%` Crit Acc / `0.4141` Macro-F1 / `74.04%` Top-3 / `70.05%` Group Acc (`0.6130` Group Macro-F1)**, outperforming `C2_V32_BEST_RANKER_Q1` (`within=mean` + contrastive penalty: `40.11%` / `0.3473`, `95% CI [0.3053, 0.4062]`). When only a short title is available, averaging across all anchors (`within=mean`) dilutes exact title matches and contrastive penalties over-penalize sparse titles. Conversely, on full Facebook posts (`Q2/Q3`), `within=mean` + contrastive reranking (`w=0.25`) stabilizes noisy multi-paragraph descriptions and yields the highest Macro-F1 (`0.6130`).

#### Track B Per-Criterion Breakdown (`C2_V32_MULTI_NO_CONTRAST`, `N = 728`, All 12 Active Criteria)

| Criterion | Support (`n / 728`) | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `1.6` | 37 (5.1%) | 58.33% | 75.68% | 0.6588 |
| `1.9` | 199 (27.3%) | 81.37% | 65.83% | 0.7278 |
| `2.3` | 6 (0.8%) | 18.75% | 100.00% | 0.3158 |
| `3.1` | 23 (3.2%) | 14.63% | 78.26% | 0.2466 |
| `3.2` | 9 (1.2%) | 20.00% | 77.78% | 0.3182 |
| `3.3` | 39 (5.4%) | 46.15% | 15.38% | 0.2308 |
| `3.5` | 247 (33.9%) | 75.00% | 20.65% | 0.3238 |
| `3.8` | 7 (1.0%) | 13.73% | 100.00% | 0.2414 |
| `4.2` | 7 (1.0%) | 46.67% | 100.00% | 0.6364 |
| `4.3` | 87 (12.0%) | 42.62% | 59.77% | 0.4976 |
| `4.5` | 66 (9.1%) | 83.72% | 54.55% | 0.6606 |
| `4.6` | 1 (0.1%) | 5.88% | 100.00% | 0.1111 |

## 8. Frozen Locked-Test Results (`N = 19`) & Secondary Historical Holdout (`N = 131`)

> **Strict Anti-Leakage Declaration:** `locked_test_manifest.csv` (`N = 19`, `19` families) had **`0` overlapping families and `0` overlapping texts** with `anchor_bank_v3_2_train_only.csv` and was **NEVER** used for Rubric v3.2 editing, anchor construction, prototype selection, or hyperparameter/threshold tuning. The frozen ranker (`A5_GLOBAL`) was evaluated **once** on Locked Test. *(Historical disclosure: this same manifest was previously evaluated once for Rubric v3.1 in an earlier research phase.)* The post-fix decision-guard readout (`contrastive_conflict_gap = 0.0`) uses identical ranking outputs and is explicitly disclosed below as a post-fix diagnostic.

| Evaluation Set | `N` | Crit Top-1 Acc | Crit Macro-F1 (Obs) | Crit Weighted-F1 | Crit Top-3 Acc | MRR | Group Acc (S1) | Group Macro-F1 (S1) | `PREDICTED` / `NEEDS_REVIEW` / `NO_MATCH` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Track C: C1 Locked Test (Frozen `A5_GLOBAL`, `gap=0.015`)** | 19 | **68.42%** (`13/19`) | **0.6248** | 0.6567 | 84.21% | 0.7868 | **78.95%** (`15/19`) | 0.7926 | `0 / 19 / 0` (Cov `0.00%`) |
| **Track C: C1 Locked Test (Post-fix Diagnostic `gap=0.0`, identical ranker)** | 19 | 68.42% (`13/19`) | 0.6248 | 0.6567 | 84.21% | 0.7868 | 78.95% (`15/19`) | 0.7926 | `0 / 19 / 0` (Cov `0.00%`) |
| **Track D: C2 Historical Holdout (`Q1`, `HISTORICALLY_OBSERVED_NOT_INDEPENDENT`)** | 131 | 44.27% | 0.4376 | 0.4677 | 64.12% | 0.5564 | 69.47% | 0.5856 | `10 / 121 / 0` (Cov `7.63%`, Sel Prec `90.00%`) |

- **Locked Test Bootstrap 95% CIs (`B = 1000`, `19` families):** Criterion Acc `[47.37%, 89.47%]`, Criterion Macro-F1 `[0.3473, 0.8438]`, Group Acc `[57.89%, 94.74%]`. Wide CIs reflect small `N = 19` (`6` criteria present; `2.3, 3.2, 3.3, 3.8, 4.2, 4.6` absent from Locked Test).

**Locked Test Per-Criterion Breakdown (`N = 19`):**

| Criterion | Support (`n / 19`) | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `1.6` | 2 (10.5%) | 100.00% | 50.00% | 0.6667 |
| `1.9` | 8 (42.1%) | 85.71% | 75.00% | 0.8000 |
| `3.1` | 2 (10.5%) | 0.00% | 0.00% | 0.0000 |
| `3.5` | 5 (26.3%) | 50.00% | 80.00% | 0.6154 |
| `4.3` | 1 (5.3%) | 50.00% | 100.00% | 0.6667 |
| `4.5` | 1 (5.3%) | 100.00% | 100.00% | 1.0000 |

## 9. Best Configuration Selection & Complete Snapshot

- **Selected Best Full-Post Ranking Configuration:** `A5_GLOBAL` (`config_hash: e57b34958ef6394d` with E5-calibrated guard; initial hash `1ac9bbdb6c93bc24`).
- **Selection Criterion Won On:** Highest **Criterion Macro-F1 (`0.6130`)**, highest **Group Accuracy (`82.35%`)**, and highest **Group Macro-F1 (`0.7268`)** on leakage-safe Track A Validation CV (`N = 85`), while generalizing cleanly to Locked Test (`0.6248` Macro-F1 / `68.42%` Crit Acc / `78.95%` Group Acc).
- **Key Trade-offs:**
  1. `Q3_TITLE_DESC_FORMAT` beats `Q2_TITLE_DESC` on Criterion Macro-F1 (`0.6130` vs `0.5773`) and Group Acc (`82.35%` vs `80.00%`), though `Q2` has slightly higher Top-3 Recall (`94.12%` vs `88.24%`). Format tokens (`Hội thảo`, `Cuộc thi`, `Tình nguyện`) add genuine disambiguating signal when present.
  2. `GLOBAL_CRITERION` tied `SOFT_HIERARCHICAL` on Top-1 Macro-F1 (`0.6130`) while avoiding `K=1` Top-3 recall degradation (`88.24%` vs `82.35%`) and staying simpler (Rule 5.4 simplicity tie-breaker).
  3. For **title-only** feeds lacking descriptions, disable contrastive penalty and use `within_family_pooling = top2_mean` (`48.08%` vs `40.11%` on `N = 728`).

```json
{
  "query_profile": "Q3_TITLE_DESC_FORMAT",
  "prototype_composition": "multi_prototype_contrastive",
  "aggregation": "family_weighted",
  "within_family_pooling": "mean",
  "top_k_families": 2,
  "family_weights": {
    "official_definition": 1.0,
    "semantic_profile": 0.95,
    "archetype": 0.9,
    "verified_anchor": 1.0,
    "partial_anchor": 0.8,
    "draft_anchor": 0.65
  },
  "use_contrastive_reranking": true,
  "contrastive_penalty_weight": 0.25,
  "contrastive_margin_offset": 0.02,
  "include_exclusion_rules_as_contrastive": true,
  "max_anchors_per_criterion": 12,
  "near_dup_jaccard_threshold": 0.88,
  "group_scoring_mode": "CHILD_AGGREGATION",
  "hybrid_direct_weight": 0.35,
  "group_child_pooling": "max",
  "candidate_strategy": "GLOBAL_CRITERION",
  "top_k_groups": 2,
  "group_expand_margin": 0.03,
  "family_support_floor": 0.72,
  "decision_policy": {
    "policy_name": "only_rubric_native_v3_2_e5_calibrated_experimental",
    "threshold_status": "experimental_validation_selected_not_ctsv_approved",
    "no_match_score_threshold": 0.72,
    "min_predict_score": 0.76,
    "min_criterion_margin": 0.015,
    "min_group_margin": 0.005,
    "min_supporting_families": 2,
    "min_positive_vs_negative_gap": 0.0,
    "require_group_criterion_alignment": true,
    "min_calibrated_probability": null
  },
  "boundary_margin_19_35": 0.02,
  "boundary_margin_16_35": 0.02,
  "boundary_margin_31_35": 0.025,
  "boundary_margin_43_45": 0.02,
  "boundary_margin_38_19": 0.02,
  "edge_case_min_margin": 0.035,
  "contrastive_conflict_gap": 0.0,
  "require_3_3_mobilization_cue": true,
  "min_text_tokens_for_auto_predict": 3,
  "enforce_non_event_guard": true
}
```

## 10. Selective Classification, Threshold Frontier, and Calibration

> **Non-Approval Disclaimer:** No precision target has been approved by CTSV. The operating points below (`90%`, `95%`, `98%` precision targets) are **experimental sensitivity analyses** derived from Validation CV, NOT CTSV-approved production thresholds.

### 10.1 Validation Selective Risk–Coverage Frontier (Track A C1 Dev CV, `N = 85`, E5-Calibrated `gap = 0.0`)

| Operating Point / Policy | `min_predict_score` | `min_criterion_margin` | `PREDICTED` (`n / 85`) | Coverage | Review Rate | No-Match Rate | Selective Crit Precision | Selective Crit Error (Risk) | Selective Group Precision |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Legacy Two-Branch Baseline (Reference)** | `0.78` (raw) | `0.080` (`g>=0.05`) | `0/85` | 0.00% | 100.00% | 0.00% | N/A | N/A | N/A |
| Native Only-Rubric | `0.76` | `0.005` | `23/85` | 27.06% | 72.94% | 0.00% | 82.61% | 17.39% | 91.30% |
| Native Only-Rubric | `0.80` | `0.005` | `23/85` | 27.06% | 72.94% | 0.00% | 82.61% | 17.39% | 91.30% |
| Native Only-Rubric | `0.84` | `0.005` | `19/85` | 22.35% | 77.65% | 0.00% | 78.95% | 21.05% | 89.47% |
| Native Only-Rubric *(Exp. 95%/98% Target)* | `0.86` | `0.005` | `7/85` | 8.24% | 91.76% | 0.00% | 100.00% | 0.00% | 100.00% |
| Native Only-Rubric | `0.76` | `0.010` | `18/85` | 21.18% | 78.82% | 0.00% | 83.33% | 16.67% | 88.89% |
| Native Only-Rubric | `0.80` | `0.010` | `18/85` | 21.18% | 78.82% | 0.00% | 83.33% | 16.67% | 88.89% |
| Native Only-Rubric *(Exp. 90% Target)* | `0.76` | `0.015` | `11/85` | 12.94% | 87.06% | 0.00% | 90.91% | 9.09% | 100.00% |
| Native Only-Rubric | `0.80` | `0.015` | `11/85` | 12.94% | 87.06% | 0.00% | 90.91% | 9.09% | 100.00% |
| Native Only-Rubric | `0.76` | `0.020` | `4/85` | 4.71% | 95.29% | 0.00% | 100.00% | 0.00% | 100.00% |
| Native Only-Rubric | `0.76` | `0.030` | `1/85` | 1.18% | 98.82% | 0.00% | 100.00% | 0.00% | 100.00% |

**Key Finding on Legacy Thresholds:** Copying Two-Branch thresholds (`margin >= 0.08`, `group_margin >= 0.05`) produces **`0.00%` coverage (`0/85` on C1, `0/728` on C2)** because raw E5-small cosine margins are an order of magnitude smaller (`median ~0.009`) than min-max normalized fused Two-Branch scores.

### 10.2 Out-of-Fold Probability Calibration Audit (Nested 5-Fold Logistic Regression)

| Calibration Dataset | `N` | Base Top-1 Acc | OOF Brier Score | OOF ECE (10 bins) | Max Calibrated Prob Achieved | Safe to Auto-Accept via Calibrator? |
|---|---:|---:|---:|---:|---:|---|
| Track A — C1 Dev CV (Full-Post `Q3`) | 85 | 68.24% | `0.2093` | `0.1210` | `< 0.80` (`0` events `>= 0.80`) | **NO** (`N=85` too small; high ECE `0.1210`; miscalibrated bins) |
| Track B — C2 Dev CV (Title-Only `Q1`) | 728 | 40.11% | `0.1948` | `0.0250` | `~0.61` (`3` events `>= 0.60`, `0` `>= 0.70`) | **NO** (well-calibrated `ECE=0.025`, honestly confirming title-only E5 certainty never reaches `>= 0.70`) |

**Track B Reliability Table (`N = 728`, OOF Logistic Calibrator):**

| Predicted Prob Bin | Count (`n / 728`) | Mean Predicted Prob | Empirical Top-1 Accuracy | Calibration Gap |
|---|---:|---:|---:|---:|
| `[0.0, 0.1)` | 169 | 0.0788 | 6.51% | 0.0138 |
| `[0.1, 0.2)` | 8 | 0.1072 | 50.00% | 0.3928 |
| `[0.2, 0.3)` | 62 | 0.2465 | 19.35% | 0.0530 |
| `[0.3, 0.4)` | 1 | 0.3060 | 0.00% | 0.3060 |
| `[0.4, 0.5)` | 27 | 0.4855 | 37.04% | 0.1152 |
| `[0.5, 0.6)` | 458 | 0.5396 | 55.02% | 0.0106 |
| `[0.6, 0.7)` | 3 | 0.6080 | 100.00% | 0.3920 |

Because neither full-post `N = 85` (insufficient calibration sample size) nor title-only `N = 728` (max calibrated probability `~0.61`) supports a trustworthy high-precision calibrated auto-accept gate, **`OnlyRubricClassifier` keeps `calibrated: false` and `calibrated_probability: null` by default**, never misrepresenting cosine similarities as probabilities.

## 11. Unlabeled Shadow Evaluation (`drl_database.db` WAL-Safe Snapshot)

> **Strict Unlabeled Warning:** `drl_database.db` has **NO verified ground truth** (`events.category` was stripped prior to inference). **Zero** figures in Section 11 represent Accuracy, Precision, Recall, or F1; all metrics are purely operational/descriptive.

### 11.1 Shadow Population Completeness Audit

| Population Partition | Total Rows | Classifiable | Cancelled / Excluded | Non-Empty Title | Non-Empty Desc | Raw Format Populated | Semantic Format Tokens (Non-Delivery) | Exact Dup Titles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Primary: REAL Scraped Events (`event_id` 1..116)** | **116** | **116 (100.0%)** | 0 | 116 (100.0%) | 116 (100.0%) | 116 (100.0%) | 111 (95.7%) | 0 |
| **Separate: Synthetic `[Demo]` Events (`event_id` 117..119)** | **3** | **3 (100.0%)** | 0 | 3 (100.0%) | 3 (100.0%) | 3 (100.0%) | 3 (100.0%) | 0 |

### 11.2 Operational Status, Score/Margin Distributions, and Distributions on REAL Events (`N = 116`)

| Policy Variant (`Q3_TITLE_DESC_FORMAT`, `N = 116`) | `PREDICTED` | `NEEDS_REVIEW` | `NO_MATCH` | Top-1 Predicted Groups (among `PREDICTED`) | Top-1 Predicted Criteria (among `PREDICTED`) |
|---|---:|---:|---:|---|---|
| **E5-Calibrated Native Policy (`gap = 0.0`, recommended shadow)** | **22 (18.97%)** | **94 (81.03%)** | 0 (0.00%) | `{'C1': 17, 'C2': 1, 'C3': 1, 'C4': 3}` | `{'1.6': 5, '1.9': 12, '2.3': 1, '3.5': 1, '4.2': 1, '4.3': 2}` |
| Initial Strict Contrastive Policy (`gap = 0.015`, pre-fix) | 10 (8.62%) | 106 (91.38%) | 0 (0.00%) | `{'C1': 8, 'C2': 1, 'C4': 1}` | `{'1.6': 1, '1.9': 7, '2.3': 1, '4.3': 1}` |

**Top-1 Candidate Distribution Across All `116` Real Events (before abstention):**
- **Groups (`N = 116`):** `{'C1': 49, 'C2': 10, 'C3': 38, 'C4': 19}` (`C1` and `C3` dominate scraped fanpage traffic; `C2` has only `2` candidates — reflecting genuine sparsity of `2.3` surveys on Facebook fanpages).
- **Criteria (`N = 116`):** `{'1.6': 14, '1.9': 35, '2.3': 10, '3.1': 6, '3.2': 1, '3.3': 11, '3.5': 15, '3.8': 5, '4.2': 2, '4.3': 13, '4.5': 1, '4.6': 3}` (criteria with `<= 2` top-1 hits: `2.3`, `3.2`, `4.2`, `4.6` — sparse or edge-case criteria with limited prototype diversity).

**Score & Margin Quantiles on REAL Events (`N = 116`, `Q3_TITLE_DESC_FORMAT`):**

| Metric (`N = 116`) | Min | P25 | Median | Mean | P75 | Max |
|---|---:|---:|---:|---:|---:|---:|
| Top-1 Final Score | 0.8111 | 0.8347 | 0.8444 | 0.8443 | 0.8540 | 0.8780 |
| Top-2 Final Score | 0.8098 | 0.8283 | 0.8358 | 0.8350 | 0.8404 | 0.8603 |
| Criterion Margin (`top1 - top2`) | 0.0000 | 0.0032 | 0.0071 | 0.0093 | 0.0146 | 0.0366 |
| Group Margin (`g1 - g2`) | 0.0000 | 0.0045 | 0.0084 | 0.0109 | 0.0174 | 0.0374 |

### 11.3 Query Stability (`Q1` vs `Q2` vs `Q3`), Guard Triggers, Risk Cases, and Anchor-Overlap Sensitivity (`N = 116`)

| Query Pair (`N = 116` Real Events) | Group Top-1 Agreement | Criterion Top-1 Agreement | Status Agreement (`gap=0.015`) |
|---|---:|---:|---:|
| `Q1_TITLE` vs `Q2_TITLE_DESC` | 73.28% | 58.62% | 92.24% |
| `Q2_TITLE_DESC` vs `Q3_TITLE_DESC_FORMAT` | 89.66% | 86.21% | 96.55% |
| `Q1_TITLE` vs `Q3_TITLE_DESC_FORMAT` | 71.55% | 56.90% | 90.52% |
| **All 3 Queries Identical (`Q1 = Q2 = Q3`)** | **68.10%** | **53.45%** | — |

- **Status Counts by Query (`gap = 0.0`, `N = 116`):** `Q1_TITLE`: `{'NEEDS_REVIEW': 108, 'PREDICTED': 8}`; `Q2_TITLE_DESC`: `{'NEEDS_REVIEW': 101, 'PREDICTED': 15}`; `Q3_TITLE_DESC_FORMAT`: `{'NEEDS_REVIEW': 94, 'PREDICTED': 22}`.
- **Most Frequently Triggered Rules (`gap = 0.0`, `N = 116`):** `{'ADVISORY_OPEN_POLICY_QUESTION': 49, 'GUARD_CONTRASTIVE_CONFLICT': 27, 'GUARD_3_3_MOBILIZATION': 11, 'GUARD_BOUNDARY_1_9_VS_3_5': 6, 'GUARD_BOUNDARY_1_6_VS_3_5': 4, 'GUARD_BOUNDARY_3_8_VS_1_9': 4, 'GUARD_BOUNDARY_3_1_VS_3_5': 4, 'GUARD_EDGE_CASE': 3, 'GUARD_BOUNDARY_4_3_VS_4_5': 1}`.
- **Most Frequent Review Reason Prefixes (`gap = 0.0`, `N = 116`):** `{'NARROW_CRITERION_MARGIN': 88, 'NARROW_GROUP_MARGIN': 36, 'GUARD_CONTRASTIVE_CONFLICT': 27, 'GUARD_3_3_MOBILIZATION': 11, 'GUARD_BOUNDARY_1_9_VS_3_5': 6, 'GUARD_BOUNDARY_1_6_VS_3_5': 4, 'GUARD_BOUNDARY_3_8_VS_1_9': 4, 'GUARD_BOUNDARY_3_1_VS_3_5': 4, 'GUARD_EDGE_CASE': 3, 'GUARD_BOUNDARY_4_3_VS_4_5': 1}`.
- **Risk / Boundary Case Counts (`N = 116`):** High score (`>= 0.83`) with narrow margin (`< 0.015`): **`73`** events; Competing groups (`group_margin < 0.015`): **`81`** events; Contrastive conflicts (`neg_sim > pos_score`, `gap = 0.0`): **`27`** events (`75` under initial `gap = 0.015`).
- **Anchor-Overlap Sensitivity Analysis (`N = 116` Real Events):** Excluding all **`7`** anchors with substring overlap against real shadow events (`ANC_1_9_0034, ANC_3_1_0043, ANC_3_5_0054, ANC_4_2_0110, ANC_4_3_0056, ANC_4_3_0058, ANC_4_3_0061`) changes only **`4/116` (`3.45%`)** Top-1 groups, **`4/116` (`3.45%`)** Top-1 criteria, and **`4/116` (`3.45%`)** statuses (`PREDICTED`: `22 -> 18`, `NEEDS_REVIEW`: `94 -> 98`). Ranking is robust and does not rely on memorizing overlapping titles.

### 11.4 Separate Evaluation of Synthetic `[Demo]` Events (`N = 3`)

| `event_id` | Title | Status (`gap=0.0`) | Top-1 Group / Criterion | Top-1 Score | Crit Margin | Grp Margin | Review Reason |
|---:|---|---|---|---:|---:|---:|---|
| `117` | [Demo] Workshop Kỹ năng Viết CV & Phỏng vấn Thực tập IT | `NEEDS_REVIEW` | `C1` / `1.9` | 0.8690 | 0.0188 | 0.0188 | GUARD_BOUNDARY_3_8_VS_1_9: Narrow 3.8 vs 1.9 boundary (margin=0.0188 < 0.020): verify admissions counseling/Job Fair (3.8) vs career orientation workshop (1.9). |
| `118` | [Demo] Chiến dịch Chủ nhật Xanh — Khuôn viên Không Rác thải Nhựa | `NEEDS_REVIEW` | `C4` / `4.3` | 0.8558 | 0.0080 | 0.0235 | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8745) rivals positive score (0.8635, gap=-0.0109 < 0.000).; NARROW_CRITERION_MARGIN: criterion_margin=0.0080 < min_criterion_margin=0.0150 |
| `119` | [Demo] Talkshow Định hướng Nghiên cứu Khoa học & Học bổng Sau đại học | `NEEDS_REVIEW` | `C1` / `1.9` | 0.8711 | 0.0127 | 0.0127 | NARROW_CRITERION_MARGIN: criterion_margin=0.0127 < min_criterion_margin=0.0150 |

## 12. Error & Review Analysis

### 12.1 Top Supervised Confusion Pairs

| Cohort (`N`) | Top Confusion Pairs (`True -> Pred: count`) |
|---|---|
| Track A C1 Dev CV (`N = 85`, `A5_GLOBAL`) | `1.9->1.6` (3), `3.5->1.9` (3), `3.5->3.1` (3), `3.5->4.3` (3), `4.5->4.3` (3), `1.9->3.5` (1), `3.1->3.8` (1), `3.1->1.6` (1) |
| Track B C2 Dev CV (`N = 728`, `MULTI_NO_CONTRAST`) | `3.5->3.1` (65), `3.5->4.3` (36), `3.5->1.9` (27), `1.9->3.8` (21), `4.5->4.3` (20), `3.5->3.2` (17), `1.9->1.6` (12), `3.5->3.8` (12) |
| Track C C1 Locked Test (`N = 19`, `A5_GLOBAL`) | `3.1->3.5` (2), `1.6->3.5` (1), `1.9->3.5` (1), `1.9->4.3` (1), `3.5->1.9` (1) |

### 12.2 Representative Supervised Error Examples (Track A C1 Dev CV, `N = 85`)

| `record_id` | Title (truncated) | True (`Grp / Crit`) | Top-1 Pred (`Grp / Crit`) | Top-3 Criteria & Scores | Margin | Root-Cause Pattern |
|---|---|---|---|---|---:|---|
| `CRAWL_CSV_026_DB_026` | [𝗙𝗜𝗦-𝗛𝗖𝗠𝗨𝗦] HOẠT ĐỘNG ÔN THI HỌC KỲ “CÙNG LIÊN NGÀNH VƯỢT LIÊN HOÀN KIỂM TRA" | `C1/1.9` | `C3/3.5` | `3.5`:0.851, `2.3`:0.847, `4.3`:0.846 | 0.0041 | Academic/skill workshop vs class/club movement boundary (`Q-001`) |
| `CRAWL_CSV_031_DB_031` | Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `C1/1.9` | `C1/1.6` | `1.6`:0.861, `1.9`:0.860, `3.8`:0.849 | 0.0006 | Competition scope/level vs workshop/club activity (`Q-001/Q-005`) |
| `CRAWL_CSV_038_DB_038` | Trường hè "FIT@HCMUS Summer School on Intelligent Agents and Agentic AI" năm 2026 | `C1/1.9` | `C1/1.6` | `1.6`:0.854, `1.9`:0.848, `2.3`:0.847 | 0.0057 | Competition scope/level vs workshop/club activity (`Q-001/Q-005`) |
| `CRAWL_CSV_103_DB_106` | CUỘC THI TRỰC TUYẾN “HCMUS: UNLOCK THE RULES” 2026 | `C3/3.1` | `C3/3.8` | `3.8`:0.864, `1.6`:0.861, `2.3`:0.860 | 0.0031 | Cross-group semantic overlap in E5 embedding space |
| `CRAWL_CSV_104_DB_107` | Outr Space X: EPHEMERAL | `C3/3.1` | `C1/1.6` | `1.6`:0.832, `4.3`:0.830, `3.5`:0.824 | 0.0024 | Cross-group semantic overlap in E5 embedding space |
| `CRAWL_CSV_116_DB_119` | Investment Research Challenge 2026 | `C3/3.5` | `C1/1.6` | `1.6`:0.856, `1.9`:0.841, `2.3`:0.839 | 0.0146 | Competition scope/level vs workshop/club activity (`Q-001/Q-005`) |
| `CRAWL_CSV_133_DB_136` | [HOẠT ĐỘNG] - KHỞI ĐỘNG "ĐƯỜNG ĐUA TRI THỨC: HCMUS TRONG TÔI" | `C3/3.5` | `C2/2.3` | `2.3`:0.855, `3.5`:0.852, `3.8`:0.852 | 0.0024 | Cross-group semantic overlap in E5 embedding space |
| `CRAWL_CSV_137_DB_140` | WORKSHOP 3T: THẤU HIỂU – TÔN TRỌNG – TƯƠNG TRỢ | `C3/3.5` | `C1/1.9` | `1.9`:0.869, `3.5`:0.867, `3.8`:0.857 | 0.0017 | Academic/skill workshop vs class/club movement boundary (`Q-001`) |
| `CRAWL_CSV_145_DB_149` | WORKSHOP: “SPEAK UP: Nói Đúng - Nói Trúng” | `C3/3.5` | `C1/1.9` | `1.9`:0.868, `3.5`:0.859, `2.3`:0.857 | 0.0093 | Academic/skill workshop vs class/club movement boundary (`Q-001`) |
| `CRAWL_CSV_146_DB_150` | WORKSHOP “KỸ NĂNG SỐ – HÀNH TRANG TRONG KỶ NGUYÊN VƯƠN MÌNH” | `C3/3.5` | `C1/1.9` | `1.9`:0.867, `3.5`:0.855, `2.3`:0.852 | 0.0119 | Academic/skill workshop vs class/club movement boundary (`Q-001`) |

*(The complete Shadow REAL review-case table for all `94` `NEEDS_REVIEW` cases is provided in Section 19 Appendix.)*

## 13. Group-Level vs. Criterion-Level Capability Conclusion

| Evaluation Track (`N`) | Group Stage-1 Acc | Group Macro-F1 | Criterion Top-1 Acc | Criterion Macro-F1 | Gap (`Group Acc - Crit Acc`) | Operational Interpretation |
|---|---:|---:|---:|---:|---:|---|
| Track A — C1 Dev CV (`N = 85`, `Q3`) | **82.35%** | **0.7268** | 68.24% | 0.6130 | `+14.11 pp` | Broad group routing is substantially stronger than fine-grained criterion disambiguation. |
| Track C — C1 Locked Test (`N = 19`, `Q3`) | **78.95%** | **0.7926** | 68.42% | 0.6248 | `+10.53 pp` | Confirms consistent `+10–14 pp` group advantage on unseen full posts. |
| Track B — C2 Dev CV (`N = 728`, `Q1` Title-Only, `MULTI_NO_CONTRAST`) | **70.05%** | **0.6130** | 48.08% | 0.4141 | `+21.97 pp` | Without descriptions, fine-grained criterion accuracy drops sharply while broad group accuracy stays `~70%`. |
| Track E — Shadow Stability (`N = 116`, `Q1/Q2/Q3` All-3 Agree — *descriptive only*) | `68.10%` agree | — | `53.45%` agree | — | `+14.65 pp` stability | Agreement across queries does NOT prove correctness, but confirms criterion-level sensitivity to description context. |

**Conclusion:** Strong group-level performance (`79–82%` full-post) does **NOT** imply production-grade criterion-level accuracy (`~68%`). Most remaining errors occur *within* groups (`3.5↔3.1`, `4.3↔4.5`) or across the `1.9↔3.5` and `1.6↔3.5` organizational-scope boundaries where event announcements often omit explicit level/format markers.

## 14. Latency, Performance, Cache Behavior, and Determinism Checks

| Metric | Measured Value | Measurement Scope |
|---|---|---|
| Cold Single-Event Latency (mean / P95) | **`70.40 ms` / `89.24 ms`** | Full E5-small CPU query encode + Rubric retrieval + rule validation (`N = 116` real shadow events) |
| Warm Cached Scoring Latency (mean / P95) | **`1.433 ms` / `1.661 ms`** | Pure numpy retrieval + family aggregation + guards + serialization (`N = 116`) |
| Total 3-Query Shadow Batch Runtime (`3 × 116 = 348` inferences) | **`15.20 s`** | End-to-end on CPU |
| Peak Python Traced Memory (`tracemalloc`) | **`5.25 MB`** | Excluding base PyTorch/E5 model weights |
| Cache Hits / Misses | Prototypes: `159 hits / 52 misses`; Queries: `237 hits / 1479 misses` | Verified SHA-256 invalidation in `test_10_cache_invalidation_on_rubric_sha_change` |
| Deterministic Execution Check | **`PASSED` (`bit_identical = True`)** | Two full passes over `N = 116` real shadow events produced byte-identical canonical JSON |

## 15. Code Changes & Test Verification

### 15.1 Added & Modified Files

| File | Action | Purpose |
|---|---|---|
| `src/classification/only_rubric/__init__.py` | Added | Public package exports for standalone Only-Rubric v3.2 classifier. |
| `src/classification/only_rubric/rubric_loader.py` | Added | Dynamic Rubric v3.2 YAML loader, schema validator, string ID enforcement, leakage-safe anchor filtering. |
| `src/classification/only_rubric/prototype_builder.py` | Added | Multi-family prototype builder with dedup and negative/contrastive separation. |
| `src/classification/only_rubric/embedding_cache.py` | Added | SHA-256 keyed prototype & query embedding cache (auto-invalidates on Rubric SHA change). |
| `src/classification/only_rubric/group_scorer.py` | Added | `DIRECT_GROUP`, `CHILD_AGGREGATION`, and `HYBRID_GROUP` scorers with soft margin expansion. |
| `src/classification/only_rubric/criterion_retriever.py` | Added | Bias-controlled within-family + cross-family aggregation, contrastive reranking, `GLOBAL`/`SOFT_HIERARCHICAL`. |
| `src/classification/only_rubric/rule_validator.py` | Added | Observable Rubric v3.2 eligibility, boundary, mobilization (`3.3`), edge-case (`4.6`), non-event, and conflict guards. |
| `src/classification/only_rubric/decision_handler.py` | Added | Standalone 7-axis Only-Rubric decision handler (`PREDICTED`/`NEEDS_REVIEW`/`NO_MATCH`). |
| `src/classification/only_rubric/serializer.py` | Added | Full provenance & evidence output serializer. |
| `src/classification/only_rubric/classifier.py` | Added | Standalone `OnlyRubricClassifier` + `OnlyRubricAlgorithmAdapter` (`only_rubric_v3_2`). |
| `src/classification/algorithms/algorithm_registry.py` | Modified | Registered `only_rubric_v3_2` in `build_default_registry()`; made `sample_retriever` optional in `AlgorithmRegistry.create()`. Production default `configs/classification_config.yaml` untouched. |
| `tests/test_only_rubric_v3_2.py` | Added | 12 unit & integration tests covering all required safety, leakage, cache, and functional contracts. |

### 15.2 Test & Lint Command Results

| Check / Command | Status | Exact Result |
|---|---|---|
| `.venv\Scripts\python.exe -m pytest tests/test_only_rubric_v3_2.py -v` | **PASSED** | **`12 passed in 2.79s`** (all 12 Only-Rubric contracts incl. zero Sample access, zero DB category use, SHA cache invalidation, real v3.2 verification). |
| `.venv\Scripts\python.exe -m pytest tests/test_classification_system.py -v` | **PARTIAL (`5 passed / 4 failed` — pre-existing drift)** | All `5/5` unit tests (`TestQueryTextAndSkipping`, `TestFusionAndRubricGuards`) **PASSED**. The `4` failures are pre-existing artifact drift unrelated to our changes (missing gitignored `outputs/rubric_prototype_audit.md` & `outputs/sample_embedding_generation_report.md`; `events_query_embeddings.npy` had `116` rows vs `119` DB rows). Restored `data/generated/events_query_*` via `git checkout` so zero existing data files remain modified. |
| `ruff` / `mypy` static lint & type checks | **NOT RUN (Tool Not Installed)** | Neither `ruff` nor `mypy` is installed in `.venv` (`pyproject.toml` configures `pytest` only). |

## 16. Limitations & Threats to Validity

1. **Expired Statutory Basis & Open Policy Questions:** `QĐ 1028/QĐ-KHTN-CTSV` (`04/09/2020`) is expired and used only as MVP baseline. `5` policy questions (`Q-005, Q-009, Q-015, Q-016, Q-017`) remain open and require official CTSV resolution.
2. **Small Full-Post Labeled Sample & Missing Criteria in Track A/C:** Track A (`N = 85`) covers only `9/12` active criteria (`3.8, 4.2, 4.6` absent; `2.3, 3.2, 3.3` have `n = 1–2`), and Locked Test (`N = 19`) covers only `6/12` criteria — producing wide bootstrap CIs (`±10–15 pp`).
3. **Historical Exposure of Locked Test & C2 Holdout:** `locked_test_manifest.csv` was previously evaluated once during v3.1 benchmarking (though never used to tune v3.2), and `cohort2_historical_holdout_manifest.csv` is `HISTORICALLY_OBSERVED_NOT_INDEPENDENT`. A fresh CTSV-audited post-2026 holdout set is still required before production promotion.
4. **E5-Small Cosine Anisotropy & Narrow Margins:** `intfloat/multilingual-e5-small` maps most Vietnamese campus announcements into a narrow cosine band (`[0.78, 0.90]`), resulting in tight Top-1 vs Top-2 margins (`median 0.008–0.011`) and limiting safe auto-accept coverage (`~13–19%`).
5. **Unlabeled Shadow Ground Truth Absence:** Shadow metrics on `drl_database.db` (`N = 116`) cannot verify real-world precision or error rates until human reviewers adjudicate the review queue.
6. **Event Type vs. Personal Eligibility Separation:** The classifier cannot and must not infer individual student attendance, competition round completion (`1.6, 3.1`), labor hours (`4.3`), blood donation certificates (`4.2`), or officer/volunteer roles (`1.7, 3.14, 4.4`).

## 17. Deployment Recommendation

- **Verdict:** **`SHADOW-ONLY / HUMAN-IN-THE-LOOP TRIAGE`** (**NOT** approved for unattended production auto-accept).
- **Recommended Operational Mode Today:** Run `only_rubric_v3_2` (`A5_GLOBAL` with `contrastive_conflict_gap = 0.0`) in shadow/advisory mode alongside human moderators or as a transparent Rubric-grounded explanation branch: present **Top-1 Group + Top-3 Criteria + Supporting Rubric Evidence + Triggered Guards** to reviewers (capturing `88–94%` of true criteria in Top-3 on full posts).
- **Prerequisites Before Production Auto-Accept:**
  1. Obtain official CTSV confirmation of the current effective DRL regulation and close open questions `Q-005` (competition taxonomy) and `Q-009` (`3.3` mobilization criteria).
  2. Collect and double-annotate a fresh, independent CTSV-verified full-post test set (`>= 200` events covering all `12` active criteria, including `2.3, 3.2, 3.3, 3.8, 4.2, 4.6`, plus explicit non-event negatives).
  3. Define an official CTSV precision/risk tolerance and fit/validate a post-hoc probability calibrator on a sufficiently large full-post calibration split (`>= 200` families), or evaluate a stronger Vietnamese/multilingual cross-encoder reranker over the Top-3 Rubric candidates.

## 18. Reproduction Instructions

```powershell
# 1. Run Only-Rubric v3.2 unit & integration tests (12 tests, ~3s)
.venv\Scripts\python.exe -m pytest tests/test_only_rubric_v3_2.py -v

# 2. Direct Python invocation of standalone OnlyRubricClassifier (zero Sample branch)
.venv\Scripts\python.exe -c "from src.classification.only_rubric import OnlyRubricClassifier, OnlyRubricConfig, DecisionPolicyConfig; clf = OnlyRubricClassifier.from_rubric_path('experiments/rubric_v3_2_owner_refined/rubric_v3_2.yaml', config=OnlyRubricConfig(query_profile='Q3_TITLE_DESC_FORMAT', prototype_composition='multi_prototype_contrastive', aggregation='family_weighted', within_family_pooling='mean', contrastive_penalty_weight=0.25, group_scoring_mode='CHILD_AGGREGATION', group_child_pooling='max', candidate_strategy='GLOBAL_CRITERION', contrastive_conflict_gap=0.0, decision_policy=DecisionPolicyConfig(no_match_score_threshold=0.72, min_predict_score=0.76, min_criterion_margin=0.015, min_group_margin=0.005, min_supporting_families=2, min_positive_vs_negative_gap=0.0))); print(clf.classify_event({'event_id': 1, 'title': 'Hội thảo hướng nghiệp CNTT', 'description': 'Chia sẻ viết CV và phỏng vấn doanh nghiệp', 'format': 'Workshop'}))"
```

## 19. Appendix — Event-Level Outputs & Shadow Review Queue

### 19.1 Complete Frozen Locked-Test Event-Level Outputs (`N = 19`, `A5_GLOBAL`, `gap = 0.0` Diagnostic)

| `record_id` | Title (truncated) | True (`Grp/Crit`) | Top-1 (`Grp/Crit`) | Match? | Status | Score | Crit Margin | Grp Margin | Review Reason (top) |
|---|---|---|---|---|---|---:|---:|---:|---|
| `CRAWL_CSV_013_DB_012` | CUỘC THI KỸ NĂNG SỐ: CHINH PHỤC TRÍ TUỆ NHÂN TẠO | `C1/1.6` | `C3/3.5` | `NO` | `NEEDS_REVIEW` | 0.8562 | 0.0015 | 0.0015 | GUARD_BOUNDARY_1_6_VS_3_5: Narrow 1.6 vs 3.5 boundary (margin=0.0015 < 0.020): verify recurring faculty/school |
| `CRAWL_CSV_018_DB_017` | GreenStudy 2025 – Học thuật xanh, hành động thật! | `C1/1.6` | `C1/1.6` | `YES` | `NEEDS_REVIEW` | 0.8490 | 0.0029 | 0.0029 | NARROW_CRITERION_MARGIN: criterion_margin=0.0029 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_mar |
| `CRAWL_CSV_039_DB_039` | Chương trình Talkshow “Khách mời của Đại học Quốc gia Thành phố Hồ Chí Minh” số 05 | `C1/1.9` | `C3/3.5` | `NO` | `NEEDS_REVIEW` | 0.8491 | 0.0059 | 0.0059 | NARROW_CRITERION_MARGIN: criterion_margin=0.0059 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_041_DB_041` | Workshop “Từ kỹ năng số đến công dân toàn cầu” | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8710 | 0.0134 | 0.0134 | GUARD_BOUNDARY_3_8_VS_1_9: Narrow 3.8 vs 1.9 boundary (margin=0.0134 < 0.020): verify admissions counseling/Jo |
| `CRAWL_CSV_047_DB_048` | Chuyên đề 03: Phương pháp xác định đề tài và định hướng nghiên cứu | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8626 | 0.0107 | 0.0107 | NARROW_CRITERION_MARGIN: criterion_margin=0.0107 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_048_DB_049` | Kỹ năng định vị bản thân và xây dựng thương hiệu cá nhân trong kỷ nguyên số | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8522 | 0.0095 | 0.0095 | GUARD_BOUNDARY_1_9_VS_3_5: Narrow 1.9 vs 3.5 boundary (margin=0.0095 < 0.020): distinguish academic/career sem |
| `CRAWL_CSV_062_DB_063` | Hội nghị Ươm mầm Thế hệ Xanh 2026 | `C1/1.9` | `C4/4.3` | `NO` | `NEEDS_REVIEW` | 0.8529 | 0.0083 | 0.0083 | NARROW_CRITERION_MARGIN: criterion_margin=0.0083 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_063_DB_064` | Hội thảo “Tiềm năng giảm phát thải của các hệ sinh thái đất ngập nước khu vực Đồng bằng Sô | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8461 | 0.0014 | 0.0014 | NARROW_CRITERION_MARGIN: criterion_margin=0.0014 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_mar |
| `CRAWL_CSV_071_DB_072` | Hội thảo Toán học và Mật mã 2026 | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8563 | 0.0137 | 0.0182 | NARROW_CRITERION_MARGIN: criterion_margin=0.0137 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_076_DB_077` | Seminar Resonance Snapshots | `C1/1.9` | `C1/1.9` | `YES` | `NEEDS_REVIEW` | 0.8236 | 0.0073 | 0.0073 | NARROW_CRITERION_MARGIN: criterion_margin=0.0073 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_100_DB_103` | Cuộc thi Tuyên truyền Văn hóa đọc 2026 | `C3/3.1` | `C3/3.5` | `GRP_ONLY` | `NEEDS_REVIEW` | 0.8580 | 0.0009 | 0.0009 | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8642) rivals positive score (0.8632, gap=-0.001 |
| `CRAWL_CSV_106_DB_110` | Cuộc thi “Tìm hiểu về Ngày truyền thống học sinh - sinh viên và Hội sinh viên Việt Nam” 20 | `C3/3.1` | `C3/3.5` | `GRP_ONLY` | `NEEDS_REVIEW` | 0.8608 | 0.0005 | 0.0068 | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0005 < 0.025): verify political/history/arts/s |
| `CRAWL_CSV_118_DB_121` | BEE Club - Minigame Ô chữ: Uncle Ho in our hearts | `C3/3.5` | `C3/3.5` | `YES` | `NEEDS_REVIEW` | 0.8445 | 0.0081 | 0.0133 | NARROW_CRITERION_MARGIN: criterion_margin=0.0081 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_122_DB_125` | CLB Thể thao điện tử Trường ĐH Khoa học tự nhiên - Giải đấu Liên Quân Mobile – Tứ Phương Đ | `C3/3.5` | `C3/3.5` | `YES` | `NEEDS_REVIEW` | 0.8383 | 0.0093 | 0.0153 | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0093 < 0.025): verify political/history/arts/s |
| `CRAWL_CSV_134_DB_137` | CUỘC THI TÌM HIỂU VĂN HÓA QUỐC TẾ "CULTURAL QUINTESSENCE 5 - HOLA SPANISH" | `C3/3.5` | `C3/3.5` | `YES` | `NEEDS_REVIEW` | 0.8567 | 0.0091 | 0.0133 | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0091 < 0.025): verify political/history/arts/s |
| `CRAWL_CSV_141_DB_145` | CUỘC THI TÌM HIỂU NHỮNG BÔNG HỒNG THÉP TRONG THỜI HOA LỬA | `C3/3.5` | `C3/3.5` | `YES` | `NEEDS_REVIEW` | 0.8347 | 0.0019 | 0.0039 | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0019 < 0.025): verify political/history/arts/s |
| `CRAWL_CSV_156_DB_158` | TALKSHOW: TRÍ TUỆ NHÂN TẠO HƯỚNG ĐẾN TƯƠNG LAI | `C3/3.5` | `C1/1.9` | `NO` | `NEEDS_REVIEW` | 0.8515 | 0.0081 | 0.0081 | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8643) rivals positive score (0.8581, gap=-0.006 |
| `CRAWL_CSV_189_DB_190` | Chi Đoàn 25DTV1 - Hành trình đến với địa chỉ đỏ “Dấu chân tuổi trẻ - Hướng về cội nguồn” | `C4/4.3` | `C4/4.3` | `YES` | `NEEDS_REVIEW` | 0.8667 | 0.0106 | 0.0106 | NARROW_CRITERION_MARGIN: criterion_margin=0.0106 < min_criterion_margin=0.0150 |
| `CRAWL_CSV_197_DB_196` | CLB Thư viện Trẻ - Chiến dịch gây quỹ 30k - Gieo ánh nắng tới miền sương | `C4/4.5` | `C4/4.5` | `YES` | `NEEDS_REVIEW` | 0.8481 | 0.0083 | 0.0137 | NARROW_CRITERION_MARGIN: criterion_margin=0.0083 < min_criterion_margin=0.0150 |

### 19.2 Complete Shadow REAL Review-Case Table (`94` of `116` Real Events Routed to `NEEDS_REVIEW` under E5-Calibrated Policy `gap = 0.0`)

*Unlabeled operational review queue — no correctness claim is asserted for any row without human review.*

| `event_id` | Title (truncated) | Status | Top-3 Groups | Top-3 Criteria | Score / GrpM / CritM | Top Rubric Evidence | Guards | Primary Review Reason |
|---:|---|---|---|---|---|---|---|---|
| `1` | THI THỬ TOEIC - 2 KỸ NĂNG NGHE VÀ ĐỌC | `NEEDS_REVIEW` | `C1`:0.858, `C2`:0.846, `C3`:0.837 | `1.6`:0.858, `2.3`:0.846, `3.5`:0.837 | 0.858 / 0.012 / 0.012 | `archetype:CRIT_1_6_ARCH_01` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0117 < min_criterion_margin=0.0150 |
| `2` | TRAO YÊU THƯƠNG - ĐỔI HẠNH PHÚC | `NEEDS_REVIEW` | `C4`:0.846, `C2`:0.840, `C3`:0.836 | `4.3`:0.846, `2.3`:0.840, `3.3`:0.836 | 0.846 / 0.006 / 0.006 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_9008` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8635) rivals positive score (0.8535, gap=-0.0101 < 0 |
| `4` | NGÀY HỘI TRI ÂN VÀ KẾT NỐI NĂM 2026 | `NEEDS_REVIEW` | `C3`:0.851, `C1`:0.839, `C2`:0.837 | `3.8`:0.851, `3.3`:0.847, `3.2`:0.843 | 0.851 / 0.011 / 0.004 | `verified_anchor:CRIT_3_8_ANC_ANC_3_8_0102` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0038 < min_criterion_margin=0.0150 |
| `5` | Workshop NÉT SON | `NEEDS_REVIEW` | `C1`:0.838, `C2`:0.831, `C3`:0.830 | `1.9`:0.838, `2.3`:0.831, `3.5`:0.830 | 0.838 / 0.008 / 0.008 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8645) rivals positive score (0.8475, gap=-0.0169 < 0 |
| `6` | [GREEN DAY LẦN THỨ IX NĂM 2026] – VÌ MỘT TƯƠNG LAI LUÔN XANH | `NEEDS_REVIEW` | `C4`:0.845, `C1`:0.840, `C3`:0.838 | `4.3`:0.845, `1.9`:0.840, `4.6`:0.840 | 0.845 / 0.005 / 0.005 | `partial_anchor:CRIT_4_3_ANC_ANC_4_3_0061` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0047 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `7` | Trường hè FIT@HCMUS Summer School on Intelligent Agents and Agentic AI | `NEEDS_REVIEW` | `C1`:0.842, `C2`:0.838, `C4`:0.833 | `1.9`:0.842, `2.3`:0.838, `4.6`:0.833 | 0.842 / 0.004 / 0.004 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0034` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8531) rivals positive score (0.8480, gap=-0.0051 < 0 |
| `8` | Seminar on Legal AI Beyond the Demo: Building systems that work in practice | `NEEDS_REVIEW` | `C1`:0.831, `C4`:0.820, `C3`:0.810 | `1.9`:0.831, `1.6`:0.820, `4.6`:0.820 | 0.831 / 0.011 / 0.011 | `partial_anchor:CRIT_1_9_ANC_ANC_1_9_0117` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8376) rivals positive score (0.8363, gap=-0.0013 < 0 |
| `9` | [BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ | `NEEDS_REVIEW` | `C1`:0.859, `C3`:0.849, `C2`:0.843 | `1.6`:0.859, `3.5`:0.849, `3.1`:0.845 | 0.859 / 0.010 / 0.010 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0031` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_6_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8662) rivals positive score (0.8642, gap=-0.0021 < 0 |
| `10` | [ITogether] - MỞ LINK ĐĂNG KÝ | `NEEDS_REVIEW` | `C3`:0.852, `C4`:0.849, `C2`:0.847 | `3.8`:0.852, `3.3`:0.851, `4.3`:0.849 | 0.852 / 0.004 / 0.002 | `verified_anchor:CRIT_3_8_ANC_ANC_3_8_9007` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0015 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `11` | Build On Stellar — From Zero To Your First Web3 App | `NEEDS_REVIEW` | `C1`:0.827, `C3`:0.817, `C2`:0.817 | `1.9`:0.827, `1.6`:0.824, `3.8`:0.817 | 0.827 / 0.009 / 0.003 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0032` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0026 < min_criterion_margin=0.0150 |
| `12` | Gala Chung Kết Schallenge 2026 | `NEEDS_REVIEW` | `C1`:0.822, `C4`:0.813, `C3`:0.811 | `1.6`:0.822, `4.6`:0.813, `3.5`:0.811 | 0.822 / 0.009 / 0.009 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0025` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0095 < min_criterion_margin=0.0150 |
| `15` | Vòng Online 1 - Hành Trình Hồi Sinh Tàn Tích (Coding Challenge 2026) | `NEEDS_REVIEW` | `C1`:0.855, `C3`:0.840, `C4`:0.839 | `1.6`:0.855, `3.1`:0.840, `4.6`:0.839 | 0.855 / 0.015 / 0.015 | `official_definition:CRIT_1_6_OFFICIAL_DEF` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0150 < min_criterion_margin=0.0150 |
| `17` | USCC / Teacher Appreciation Tournament 2026 | `NEEDS_REVIEW` | `C3`:0.827, `C4`:0.824, `C1`:0.817 | `3.3`:0.827, `4.6`:0.824, `3.5`:0.822 | 0.827 / 0.003 / 0.003 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `19` | Chương trình trang bị kỹ năng thời đại số "Ứng dụng công nghệ - Làm chủ tương lai" năm 202 | `NEEDS_REVIEW` | `C3`:0.846, `C1`:0.838, `C2`:0.837 | `3.5`:0.846, `1.6`:0.838, `2.3`:0.837 | 0.846 / 0.008 / 0.008 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_9005` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_6_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8519) rivals positive score (0.8511, gap=-0.0008 < 0 |
| `21` | Cuộc thi ảnh tri ân thầy cô nhân ngày 20/11 [Chạm khung ký ức] | `NEEDS_REVIEW` | `C3`:0.831, `C4`:0.824, `C1`:0.823 | `3.8`:0.831, `3.1`:0.828, `3.3`:0.826 | 0.831 / 0.006 / 0.003 | `verified_anchor:CRIT_3_8_ANC_ANC_3_8_0102` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0025 < min_criterion_margin=0.0150 |
| `22` | Workshop trải nghiệm nghệ thuật làm hoa lá dừa – Lan tỏa nét đẹp văn hóa Việt Nam | `NEEDS_REVIEW` | `C3`:0.811, `C1`:0.810, `C4`:0.807 | `3.5`:0.811, `1.9`:0.810, `4.3`:0.807 | 0.811 / 0.001 / 0.001 | `partial_anchor:CRIT_3_5_ANC_ANC_3_5_0119` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_9_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8322) rivals positive score (0.8193, gap=-0.0129 < 0 |
| `23` | Seminar Facility Location Games, from Origin to Recent Development | `NEEDS_REVIEW` | `C1`:0.842, `C3`:0.822, `C4`:0.811 | `1.9`:0.842, `3.8`:0.822, `1.6`:0.818 | 0.842 / 0.020 / 0.020 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | `GUARD_BOUNDARY_3_8_VS_1_9` | GUARD_BOUNDARY_3_8_VS_1_9: Narrow 3.8 vs 1.9 boundary (margin=0.0199 < 0.020): verify admissions counseling/Job Fai |
| `24` | Buổi giới thiệu về các chương trình học bổng trường Đại học Quốc gia Seoul (Hàn Quốc) dành | `NEEDS_REVIEW` | `C1`:0.837, `C3`:0.828, `C2`:0.824 | `1.9`:0.837, `3.3`:0.828, `3.8`:0.824 | 0.837 / 0.009 / 0.009 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_9003` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0085 < min_criterion_margin=0.0150 |
| `26` | WORKSHOP “GẤP HOA SẮC THẮM, GỬI GẮM TRI ÂN” | `NEEDS_REVIEW` | `C1`:0.835, `C3`:0.830, `C4`:0.829 | `1.9`:0.835, `3.3`:0.830, `4.3`:0.829 | 0.835 / 0.005 / 0.005 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0038` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8621) rivals positive score (0.8445, gap=-0.0176 < 0 |
| `28` | SẮC MÀU QUÂN NGŨ - NƠI NHỊP ĐẬP THANH XUÂN HÒA QUYỆN | `NEEDS_REVIEW` | `C3`:0.848, `C4`:0.840, `C2`:0.831 | `3.3`:0.848, `4.3`:0.840, `4.5`:0.831 | 0.847 / 0.008 / 0.008 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0011` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `29` | Chương trình Hành trang tân sinh viên khóa tuyển 2026 | `NEEDS_REVIEW` | `C2`:0.854, `C3`:0.853, `C1`:0.848 | `2.3`:0.854, `3.8`:0.853, `3.3`:0.849 | 0.854 / 0.001 / 0.001 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0073` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0012 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `30` | Seminar The Composer’s Dilemma: Between Familiarity and Novelty | `NEEDS_REVIEW` | `C1`:0.830, `C3`:0.815, `C2`:0.808 | `1.9`:0.830, `3.3`:0.815, `3.5`:0.808 | 0.830 / 0.014 / 0.014 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0144 < min_criterion_margin=0.0150 |
| `32` | Workshop Kỹ năng “Định vị Thương hiệu cá nhân trên không gian mạng” | `NEEDS_REVIEW` | `C1`:0.853, `C3`:0.838, `C2`:0.833 | `1.9`:0.853, `3.5`:0.838, `2.3`:0.833 | 0.853 / 0.014 / 0.014 | `official_definition:CRIT_1_9_OFFICIAL_DEF` | `GUARD_BOUNDARY_1_9_VS_3_5` | GUARD_BOUNDARY_1_9_VS_3_5: Narrow 1.9 vs 3.5 boundary (margin=0.0143 < 0.020): distinguish academic/career seminar  |
| `33` | Nghiên cứu Khoa học trong Kỷ nguyên AI: Đạo đức, Bản quyền, Dữ liệu và Sở hữu trí tuệ | `NEEDS_REVIEW` | `C1`:0.842, `C3`:0.823, `C4`:0.818 | `1.9`:0.842, `3.8`:0.823, `4.6`:0.818 | 0.842 / 0.019 / 0.019 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0036` | `GUARD_BOUNDARY_3_8_VS_1_9` | GUARD_BOUNDARY_3_8_VS_1_9: Narrow 3.8 vs 1.9 boundary (margin=0.0194 < 0.020): verify admissions counseling/Job Fai |
| `34` | Lễ khai mạc & Vòng loại bảng đội tuyển Hội thi Olympic các môn khoa học Mác - Lênin, Tư tư | `NEEDS_REVIEW` | `C3`:0.862, `C1`:0.835, `C4`:0.834 | `3.1`:0.862, `3.3`:0.841, `3.8`:0.836 | 0.862 / 0.027 / 0.021 | `verified_anchor:CRIT_3_1_ANC_ANC_3_1_0008` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8696) rivals positive score (0.8674, gap=-0.0022 < 0 |
| `35` | Lớp Lý luận chính trị năm 2026 | `NEEDS_REVIEW` | `C4`:0.840, `C3`:0.838, `C2`:0.833 | `4.6`:0.840, `3.1`:0.838, `2.3`:0.833 | 0.840 / 0.002 / 0.002 | `official_definition:CRIT_4_6_OFFICIAL_DEF` | `GUARD_EDGE_CASE`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_EDGE_CASE: Criterion 4.6 is marked edge_case=true (Q-012) and margin=0.0020 < 0.035.; NARROW_CRITERION_MARGIN |
| `37` | Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `NEEDS_REVIEW` | `C1`:0.846, `C3`:0.828, `C2`:0.822 | `1.9`:0.846, `1.6`:0.832, `3.8`:0.828 | 0.846 / 0.018 / 0.014 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0034` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0142 < min_criterion_margin=0.0150 |
| `38` | SEE THE BIGGER PICTURE – SYSTEMS THINKING & STAKEHOLDER MANAGEMENT | `NEEDS_REVIEW` | `C1`:0.835, `C3`:0.835, `C2`:0.830 | `1.9`:0.835, `3.8`:0.835, `2.3`:0.830 | 0.835 / 0.000 / 0.000 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_3_8_VS_1_9` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8526) rivals positive score (0.8425, gap=-0.0101 < 0 |
| `39` | BIO-AMBASSADORS CLUB / HÒA VỊ - KHÁM PHÁ NGHỆ THUẬT NƯỚC CHẤM VIỆT NAM | `NEEDS_REVIEW` | `C3`:0.833, `C4`:0.829, `C1`:0.823 | `3.5`:0.833, `3.3`:0.833, `3.2`:0.832 | 0.833 / 0.005 / 0.001 | `partial_anchor:CRIT_3_5_ANC_ANC_3_5_0119` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8568) rivals positive score (0.8419, gap=-0.0149 < 0 |
| `40` | Cuộc thi trực tuyến: CÔNG DÂN SỐ THÔNG THÁI – Nhận diện và đẩy lùi lừa đảo mạng | `NEEDS_REVIEW` | `C3`:0.857, `C1`:0.852, `C2`:0.847 | `3.1`:0.857, `1.6`:0.852, `3.5`:0.848 | 0.857 / 0.005 / 0.005 | `semantic_profile:CRIT_3_1_SEMANTIC_PROFILE` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0048 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `41` | HOẠT ĐỘNG TÌNH NGUYỆN “GẮN KẾT YÊU THƯƠNG” MÙA 6 | `NEEDS_REVIEW` | `C4`:0.853, `C3`:0.827, `C2`:0.826 | `4.3`:0.853, `4.5`:0.845, `3.3`:0.827 | 0.853 / 0.025 / 0.007 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_9008` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0072 < min_criterion_margin=0.0150 |
| `44` | Workshop Quản lý cuộc sống hiệu quả cùng OPPO AI | `NEEDS_REVIEW` | `C1`:0.836, `C3`:0.823, `C2`:0.818 | `1.9`:0.836, `3.5`:0.823, `2.3`:0.818 | 0.835 / 0.013 / 0.013 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_9004` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_9_VS_3_5` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8616) rivals positive score (0.8447, gap=-0.0169 < 0 |
| `45` | [WORKSHOP: VIẾT VÀ CHẤM ĐIỂM CV - BỨC PHÁ HỒ SƠ, CHINH PHỤC NHÀ TUYỂN DỤNG] | `NEEDS_REVIEW` | `C1`:0.856, `C2`:0.851, `C3`:0.840 | `1.9`:0.856, `2.3`:0.851, `3.5`:0.840 | 0.855 / 0.004 / 0.004 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0044 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `49` | Mini-course “Introduction to Multiagent Learning” | `NEEDS_REVIEW` | `C3`:0.833, `C1`:0.830, `C2`:0.813 | `3.5`:0.833, `1.9`:0.830, `1.6`:0.823 | 0.833 / 0.003 / 0.003 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_9005` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_9_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8466) rivals positive score (0.8394, gap=-0.0072 < 0 |
| `50` | Cuộc thi Ý tưởng Khởi nghiệp Sinh viên - InnoStar 2026 | `NEEDS_REVIEW` | `C1`:0.846, `C4`:0.825, `C3`:0.823 | `1.6`:0.846, `1.9`:0.838, `4.6`:0.825 | 0.846 / 0.021 / 0.008 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0031` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0075 < min_criterion_margin=0.0150 |
| `51` | Ngày hội Văn hóa 2026 / Khám phá Trà Việt – Thưởng trà, cảm nhận nét đẹp văn hóa Việt | `NEEDS_REVIEW` | `C3`:0.825, `C2`:0.825, `C4`:0.823 | `3.5`:0.825, `2.3`:0.825, `3.1`:0.824 | 0.825 / 0.001 / 0.001 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_9006` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8471) rivals positive score (0.8336, gap=-0.0135 < 0 |
| `52` | Ngày hội Truyền thống Khoa Môi trường 2026 | `NEEDS_REVIEW` | `C3`:0.843, `C4`:0.839, `C1`:0.825 | `3.3`:0.843, `4.3`:0.839, `3.8`:0.836 | 0.843 / 0.005 / 0.005 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `53` | Chương trình Họp mặt kỷ niệm Ngày Nhà giáo Việt Nam 20/11 | `NEEDS_REVIEW` | `C3`:0.831, `C4`:0.827, `C1`:0.819 | `3.3`:0.831, `4.6`:0.827, `3.8`:0.824 | 0.831 / 0.004 / 0.004 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0011` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `54` | [CHUỖI HOẠT ĐỘNG HƯỞNG ỨNG NGÀY HỘI VĂN HÓA VIỆT NAM] SERIES “BẢN ĐỒ VĂN HÓA” - SỐ 4: CAO  | `NEEDS_REVIEW` | `C3`:0.846, `C4`:0.844, `C2`:0.835 | `3.1`:0.846, `3.2`:0.845, `4.6`:0.844 | 0.846 / 0.001 / 0.001 | `verified_anchor:CRIT_3_1_ANC_ANC_3_1_0008` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0009 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `56` | Không gian trưng bày và trải nghiệm làm Gốm Lái Thiêu – Sông Bé - Ngày hội Văn hóa 2026 | `NEEDS_REVIEW` | `C4`:0.818, `C3`:0.817, `C1`:0.812 | `4.3`:0.818, `3.8`:0.817, `3.5`:0.815 | 0.818 / 0.002 / 0.002 | `partial_anchor:CRIT_4_3_ANC_ANC_4_3_0061` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0015 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `57` | Ứng Tuyển Thành Viên Thường Trực Câu Lạc Bộ Sách Năm Học 2026 - 2027 | `NEEDS_REVIEW` | `C3`:0.845, `C2`:0.839, `C4`:0.838 | `3.8`:0.845, `3.5`:0.840, `2.3`:0.839 | 0.845 / 0.006 / 0.004 | `semantic_profile:CRIT_3_8_SEMANTIC_PROFILE` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8500) rivals positive score (0.8497, gap=-0.0002 < 0 |
| `58` | [🕹️ HOẠT ĐỘNG THỂ THAO ĐIỆN TỬ “LUNIX 2026” 🕹️] | `NEEDS_REVIEW` | `C3`:0.842, `C1`:0.829, `C4`:0.828 | `3.5`:0.842, `3.1`:0.839, `3.3`:0.831 | 0.842 / 0.014 / 0.003 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_9005` | `GUARD_BOUNDARY_3_1_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0033 < 0.025): verify political/history/arts/sports |
| `59` | Hành Trình Tự Nhiên 2026 - Chặng 2: Colors Of ASEAN | `NEEDS_REVIEW` | `C2`:0.838, `C3`:0.836, `C1`:0.833 | `2.3`:0.838, `3.2`:0.836, `1.6`:0.833 | 0.838 / 0.001 / 0.001 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0073` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0012 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `60` | Cuộc Thi Trắc Nghiệm Trực Tuyến “Theo Dấu Chân Người” | `NEEDS_REVIEW` | `C3`:0.849, `C1`:0.835, `C4`:0.831 | `3.1`:0.849, `1.6`:0.835, `3.2`:0.832 | 0.849 / 0.013 / 0.013 | `archetype:CRIT_3_1_ARCH_00` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0132 < min_criterion_margin=0.0150 |
| `61` | Đêm Nhạc Chào Đón Tân Sinh Viên: 'Đón Gió' | `NEEDS_REVIEW` | `C3`:0.833, `C2`:0.815, `C4`:0.811 | `3.3`:0.833, `3.8`:0.826, `3.2`:0.822 | 0.833 / 0.018 / 0.007 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0011` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `62` | CUỘC THI SÁNG TẠO TRẺ QUỐC GIA TRONG LĨNH VỰC TRÍ TUỆ NHÂN TẠO NĂM 2026 | `NEEDS_REVIEW` | `C1`:0.845, `C3`:0.831, `C4`:0.828 | `1.6`:0.845, `3.1`:0.831, `4.3`:0.828 | 0.845 / 0.013 / 0.013 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0027` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0133 < min_criterion_margin=0.0150 |
| `63` | GIẢI CỜ VUA HỌC SINH, SINH VIÊN THÀNH PHỐ HỒ CHÍ MINH MỞ RỘNG NĂM 2026 | `NEEDS_REVIEW` | `C3`:0.837, `C2`:0.821, `C1`:0.820 | `3.5`:0.837, `3.1`:0.829, `2.3`:0.821 | 0.837 / 0.016 / 0.008 | `partial_anchor:CRIT_3_5_ANC_ANC_3_5_0119` | `GUARD_BOUNDARY_3_1_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0076 < 0.025): verify political/history/arts/sports |
| `65` | WORKSHOP GEN Z CÙNG VĂN HÓA – TỪ THANH ÂM ĐẾN SÂN KHẤU | `NEEDS_REVIEW` | `C3`:0.832, `C2`:0.826, `C1`:0.824 | `3.5`:0.832, `2.3`:0.826, `1.9`:0.824 | 0.832 / 0.006 / 0.006 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_0050` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8399) rivals positive score (0.8374, gap=-0.0026 < 0 |
| `66` | TINH VÂN DIỄN CA | `NEEDS_REVIEW` | `C3`:0.832, `C2`:0.826, `C4`:0.821 | `3.3`:0.832, `3.5`:0.829, `3.1`:0.829 | 0.832 / 0.006 / 0.003 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `67` | [UITSPORTS2026] TẬP HỢP ĐỒNG ĐỘI - SẴN SÀNG KÉO CO! | `NEEDS_REVIEW` | `C3`:0.860, `C1`:0.858, `C2`:0.846 | `3.3`:0.860, `1.6`:0.858, `3.8`:0.850 | 0.860 / 0.003 / 0.003 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `68` | [Hội trại Truyền thống khoa Khoa học Máy tính - CS2 - Connecting Our Hearts] - VÙNG LỘNG G | `NEEDS_REVIEW` | `C3`:0.854, `C1`:0.843, `C2`:0.836 | `3.8`:0.854, `3.3`:0.849, `3.5`:0.846 | 0.854 / 0.011 / 0.005 | `verified_anchor:CRIT_3_8_ANC_ANC_3_8_9007` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0046 < min_criterion_margin=0.0150 |
| `69` | [GIỌT HỒNG UIT LẦN V NĂM 2026] CHÍNH THỨC MỞ ĐƠN ĐĂNG KÝ | `NEEDS_REVIEW` | `C4`:0.872, `C3`:0.835, `C2`:0.833 | `4.2`:0.872, `4.6`:0.847, `3.3`:0.835 | 0.872 / 0.037 / 0.026 | `verified_anchor:CRIT_4_2_ANC_ANC_4_2_0019` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8795) rivals positive score (0.8777, gap=-0.0018 < 0 |
| `70` | VNU Tour 2026 / Chính thức mở cổng đăng ký tham gia chương trình | `NEEDS_REVIEW` | `C2`:0.848, `C1`:0.838, `C3`:0.837 | `2.3`:0.848, `1.6`:0.838, `3.2`:0.837 | 0.848 / 0.010 / 0.010 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0073` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0098 < min_criterion_margin=0.0150 |
| `72` | Cuộc thi “Nét chữ Tri ân” 2026 | `NEEDS_REVIEW` | `C2`:0.834, `C3`:0.833, `C1`:0.829 | `2.3`:0.834, `3.1`:0.833, `3.5`:0.829 | 0.834 / 0.001 / 0.001 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0073` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0009 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `73` | Chương trình Talk show - “Trò chuyện cùng sinh viên” Học kì 1 năm học 2026 - 2027: Kỹ năng | `NEEDS_REVIEW` | `C1`:0.849, `C3`:0.843, `C2`:0.833 | `1.9`:0.849, `3.3`:0.843, `3.5`:0.839 | 0.849 / 0.007 / 0.007 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0069 < min_criterion_margin=0.0150 |
| `74` | Cuộc thi tìm hiểu pháp luật trực tuyến “Hiểu luật - Sống xanh” | `NEEDS_REVIEW` | `C4`:0.856, `C3`:0.855, `C2`:0.834 | `4.6`:0.856, `3.1`:0.855, `4.3`:0.844 | 0.856 / 0.001 / 0.001 | `verified_anchor:CRIT_4_6_ANC_ANC_4_6_0023` | `GUARD_EDGE_CASE`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_EDGE_CASE: Criterion 4.6 is marked edge_case=true (Q-012) and margin=0.0007 < 0.035.; NARROW_CRITERION_MARGIN |
| `75` | Hành trình Bản lĩnh – Hạt giống Xanh lần thứ II, năm 2026 | `NEEDS_REVIEW` | `C2`:0.839, `C3`:0.832, `C1`:0.828 | `2.3`:0.839, `3.2`:0.832, `1.6`:0.828 | 0.839 / 0.007 / 0.007 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0007` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0070 < min_criterion_margin=0.0150 |
| `76` | Hoạt động kỹ năng số “Công dân số thông thái – Lướt mạng an toàn” | `NEEDS_REVIEW` | `C3`:0.846, `C1`:0.840, `C2`:0.838 | `3.5`:0.846, `1.6`:0.840, `2.3`:0.838 | 0.846 / 0.006 / 0.006 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_0053` | `GUARD_BOUNDARY_1_6_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_BOUNDARY_1_6_VS_3_5: Narrow 1.6 vs 3.5 boundary (margin=0.0061 < 0.020): verify recurring faculty/school acad |
| `77` | Triển lãm Khoa học Đa giác quan: THE SENSUS | `NEEDS_REVIEW` | `C1`:0.837, `C2`:0.829, `C3`:0.827 | `1.9`:0.837, `2.3`:0.829, `1.6`:0.827 | 0.836 / 0.007 / 0.007 | `partial_anchor:CRIT_1_9_ANC_ANC_1_9_0117` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8495) rivals positive score (0.8431, gap=-0.0064 < 0 |
| `78` | Chiến dịch Mùa hè xanh Trường Đại học Khoa học tự nhiên, ĐHQG-HCM lần thứ 33 | `NEEDS_REVIEW` | `C4`:0.865, `C2`:0.853, `C3`:0.847 | `4.3`:0.865, `2.3`:0.853, `3.3`:0.847 | 0.865 / 0.012 / 0.012 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_9009` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0122 < min_criterion_margin=0.0150 |
| `80` | Cuộc thi nghệ thuật Outr Space X: EPHEMERAL | `NEEDS_REVIEW` | `C3`:0.838, `C1`:0.829, `C4`:0.826 | `3.3`:0.838, `1.6`:0.829, `3.1`:0.827 | 0.837 / 0.008 / 0.008 | `archetype:CRIT_3_3_ARCH_00` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `81` | [The Stage 2026: “FRAME YOUR SOUL”] | `NEEDS_REVIEW` | `C3`:0.828, `C1`:0.828, `C2`:0.824 | `3.3`:0.828, `1.6`:0.828, `2.3`:0.824 | 0.828 / 0.001 / 0.001 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `82` | HOẠT ĐỘNG TÌNH NGUYỆN “VƯỢT NẮNG” | `NEEDS_REVIEW` | `C4`:0.867, `C3`:0.855, `C2`:0.844 | `4.3`:0.867, `3.3`:0.855, `4.5`:0.846 | 0.867 / 0.012 / 0.012 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_0056` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0122 < min_criterion_margin=0.0150 |
| `84` | LẬP ĐỘI CHƠI TEAMBUILDING CÙNG NHÀ HỘI HÓA | `NEEDS_REVIEW` | `C3`:0.843, `C4`:0.838, `C1`:0.835 | `3.3`:0.843, `3.8`:0.839, `3.5`:0.839 | 0.843 / 0.005 / 0.004 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0011` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `85` | Seminar khoa học tháng 5: Optical Characterization of Materials using UV-Vis-NIR Spectrosc | `NEEDS_REVIEW` | `C1`:0.832, `C3`:0.815, `C4`:0.800 | `1.9`:0.832, `3.8`:0.815, `3.3`:0.811 | 0.832 / 0.017 / 0.017 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0035` | `GUARD_BOUNDARY_3_8_VS_1_9` | GUARD_BOUNDARY_3_8_VS_1_9: Narrow 3.8 vs 1.9 boundary (margin=0.0172 < 0.020): verify admissions counseling/Job Fai |
| `86` | Talkshow “Văn hóa Việt trong kỷ nguyên AI” | `NEEDS_REVIEW` | `C1`:0.825, `C3`:0.816, `C4`:0.811 | `1.9`:0.825, `3.1`:0.816, `3.5`:0.816 | 0.825 / 0.009 / 0.009 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_9004` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8501) rivals positive score (0.8342, gap=-0.0159 < 0 |
| `87` | LỐC XANH LẦN THỨ XVIII CHÍNH THỨC KHỞI ĐỘNG – BỨT PHÁ CÙNG NHỮNG Ý TƯỞNG XANH! | `NEEDS_REVIEW` | `C4`:0.835, `C1`:0.830, `C3`:0.827 | `4.3`:0.835, `1.6`:0.830, `3.3`:0.827 | 0.835 / 0.005 / 0.005 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_0056` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0052 < min_criterion_margin=0.0150 |
| `88` | Workshop “3T: THẤU HIỂU – TÔN TRỌNG – TƯƠNG TRỢ” | `NEEDS_REVIEW` | `C1`:0.853, `C3`:0.851, `C2`:0.839 | `1.9`:0.853, `3.5`:0.851, `3.2`:0.844 | 0.853 / 0.002 / 0.002 | `semantic_profile:CRIT_1_9_SEMANTIC_PROFILE` | `GUARD_BOUNDARY_1_9_VS_3_5` | GUARD_BOUNDARY_1_9_VS_3_5: Narrow 1.9 vs 3.5 boundary (margin=0.0024 < 0.020): distinguish academic/career seminar  |
| `89` | Challenge “Unveiling the Secrets of the Americas” | `NEEDS_REVIEW` | `C1`:0.843, `C2`:0.837, `C3`:0.837 | `1.6`:0.843, `2.3`:0.837, `3.1`:0.837 | 0.843 / 0.006 / 0.006 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0025` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0055 < min_criterion_margin=0.0150 |
| `90` | Cuộc thi trắc nghiệm trực tuyến kiến thức Phòng cháy, chữa cháy và Cứu nạn, cứu hộ - GIẶC  | `NEEDS_REVIEW` | `C3`:0.846, `C4`:0.846, `C2`:0.836 | `3.1`:0.846, `4.3`:0.846, `4.6`:0.846 | 0.846 / 0.000 / 0.000 | `verified_anchor:CRIT_3_1_ANC_ANC_3_1_0042` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8612) rivals positive score (0.8534, gap=-0.0079 < 0 |
| `91` | [36H KHÁC BIỆT MÙA 5 - NĂM 2026] | `NEEDS_REVIEW` | `C4`:0.860, `C3`:0.852, `C2`:0.843 | `4.3`:0.860, `3.3`:0.852, `3.2`:0.847 | 0.860 / 0.008 / 0.008 | `partial_anchor:CRIT_4_3_ANC_ANC_4_3_0061` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0083 < min_criterion_margin=0.0150 |
| `92` | MICROBIOLOGY NOVA 2026 | `NEEDS_REVIEW` | `C1`:0.843, `C3`:0.839, `C4`:0.839 | `1.6`:0.843, `3.5`:0.839, `4.6`:0.839 | 0.843 / 0.004 / 0.004 | `verified_anchor:CRIT_1_6_ANC_ANC_1_6_0031` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_6_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8538) rivals positive score (0.8492, gap=-0.0047 < 0 |
| `94` | WEBINAR: INSIDE THE IQC - INTERNATIONAL QUANT CHAMPIONSHIP 2026 | `NEEDS_REVIEW` | `C1`:0.842, `C2`:0.831, `C4`:0.820 | `1.9`:0.842, `1.6`:0.840, `2.3`:0.831 | 0.842 / 0.011 / 0.002 | `verified_anchor:CRIT_1_9_ANC_ANC_1_9_0034` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0020 < min_criterion_margin=0.0150 |
| `95` | ẤM ÁP MÙA ĐÔNG - GIỚI THIỆU ĐỊA ĐIỂM THIỆN NGUYỆN | `NEEDS_REVIEW` | `C4`:0.845, `C2`:0.814, `C3`:0.810 | `4.3`:0.845, `4.5`:0.828, `4.6`:0.817 | 0.845 / 0.030 / 0.017 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_0056` | `GUARD_BOUNDARY_4_3_VS_4_5` | GUARD_BOUNDARY_4_3_VS_4_5: Narrow 4.3 vs 4.5 boundary (margin=0.0168 < 0.020): verify direct volunteering (4.3) vs  |
| `97` | [CiEMC - GIAO LƯU ÂM NHẠC] TRỐN KHỎI DEADLINE, VỀ "DƯỚI HIÊN NHÀ" CÙNG CiEMC! | `NEEDS_REVIEW` | `C2`:0.836, `C3`:0.831, `C1`:0.830 | `2.3`:0.836, `3.3`:0.831, `1.9`:0.830 | 0.836 / 0.005 / 0.005 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0071` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0052 < min_criterion_margin=0.0150 |
| `98` | DU KIỀU MỘNG NGUYỆT – KHÁM PHÁ TIẾNG LÒNG TRĂM NĂM | `NEEDS_REVIEW` | `C4`:0.822, `C3`:0.817, `C2`:0.807 | `4.3`:0.822, `3.5`:0.817, `3.2`:0.814 | 0.822 / 0.005 / 0.005 | `verified_anchor:CRIT_4_3_ANC_ANC_4_3_0059` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0051 < min_criterion_margin=0.0150 |
| `99` | MATHSPACE #2 - WORKSHOP GIẢI MÃ MỘT NGHIÊN CỨU | `NEEDS_REVIEW` | `C1`:0.861, `C2`:0.852, `C3`:0.844 | `1.9`:0.861, `2.3`:0.852, `3.8`:0.844 | 0.861 / 0.010 / 0.010 | `partial_anchor:CRIT_1_9_ANC_ANC_1_9_0117` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0097 < min_criterion_margin=0.0150 |
| `100` | GIAN HÀNG VĂN HÓA – KHÁM PHÁ NÉT ĐẸP TRUYỀN THỐNG, THỬ THÁCH TÀI NĂNG! | `NEEDS_REVIEW` | `C3`:0.826, `C4`:0.821, `C2`:0.811 | `3.5`:0.826, `3.1`:0.824, `4.3`:0.821 | 0.826 / 0.005 / 0.002 | `partial_anchor:CRIT_3_5_ANC_ANC_3_5_0119` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_3_1_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8408) rivals positive score (0.8328, gap=-0.0080 < 0 |
| `101` | [THAM QUAN THƯ VIỆN] MỞ ĐĂNG KÝ THAM QUAN THƯ VIỆN CHUYẾN SỐ 2: THƯ VIỆN TRƯỜNG ĐẠI HỌC KI | `NEEDS_REVIEW` | `C2`:0.849, `C3`:0.840, `C1`:0.839 | `2.3`:0.849, `3.3`:0.840, `1.9`:0.839 | 0.849 / 0.009 / 0.009 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0007` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0090 < min_criterion_margin=0.0150 |
| `102` | Phiên họp giả định Hội đồng Thanh niên năm 2026 | `NEEDS_REVIEW` | `C1`:0.850, `C2`:0.847, `C3`:0.841 | `1.9`:0.850, `2.3`:0.847, `3.3`:0.841 | 0.850 / 0.002 / 0.002 | `partial_anchor:CRIT_1_9_ANC_ANC_1_9_0117` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0021 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `103` | THI THỬ TOEIC 2 KỸ NĂNG – LISTENING & READING | `NEEDS_REVIEW` | `C1`:0.846, `C3`:0.836, `C4`:0.829 | `1.6`:0.846, `3.2`:0.836, `3.5`:0.833 | 0.846 / 0.011 / 0.011 | `archetype:CRIT_1_6_ARCH_01` | `ADVISORY_OPEN_POLICY_QUESTION` | NARROW_CRITERION_MARGIN: criterion_margin=0.0107 < min_criterion_margin=0.0150 |
| `104` | WORKSHOP “NGƯỜI TRẺ CÓ VĂN HÓA – TỪ CÁCH NGHĨ ĐẾN CÁCH SỐNG” | `NEEDS_REVIEW` | `C3`:0.835, `C2`:0.829, `C4`:0.828 | `3.5`:0.835, `2.3`:0.829, `4.3`:0.828 | 0.835 / 0.005 / 0.005 | `partial_anchor:CRIT_3_5_ANC_ANC_3_5_0119` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8453) rivals positive score (0.8408, gap=-0.0046 < 0 |
| `105` | PHÁT THUỐC TẨY GIUN ĐỢT 2 NĂM 2026 | `NEEDS_REVIEW` | `C2`:0.840, `C4`:0.832, `C3`:0.823 | `2.3`:0.840, `4.6`:0.832, `4.3`:0.825 | 0.840 / 0.008 / 0.008 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0073` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0080 < min_criterion_margin=0.0150 |
| `106` | CHÍNH THỨC CÔNG BỐ THỜI GIAN VÀ ĐỊA ĐIỂM VÒNG CHUNG KẾT LIÊN HOAN VỌNG CỔ VÀ CÁC CA KHÚC M | `NEEDS_REVIEW` | `C3`:0.824, `C1`:0.808, `C4`:0.807 | `3.1`:0.824, `3.3`:0.818, `3.5`:0.810 | 0.824 / 0.016 / 0.006 | `verified_anchor:CRIT_3_1_ANC_ANC_3_1_0074` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8416) rivals positive score (0.8316, gap=-0.0100 < 0 |
| `107` | ĐẠI NHẠC HỘI BCONS BESTIVAL 2026 - NHẠC ĐA TẦNG, SỐNG ĐA BEST! | `NEEDS_REVIEW` | `C4`:0.816, `C3`:0.815, `C2`:0.812 | `4.3`:0.816, `3.5`:0.815, `2.3`:0.812 | 0.816 / 0.000 / 0.000 | `partial_anchor:CRIT_4_3_ANC_ANC_4_3_0061` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0002 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `108` | Không gian trưng bày, giới thiệu và trải nghiệm trang phục dân tộc và trang phục truyền th | `NEEDS_REVIEW` | `C2`:0.831, `C3`:0.830, `C4`:0.825 | `2.3`:0.831, `3.1`:0.830, `3.2`:0.829 | 0.831 / 0.001 / 0.001 | `verified_anchor:CRIT_2_3_ANC_ANC_2_3_0007` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0007 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `109` | Không gian VR Art “Di sản số” và Workshop “Từ di sản truyền thống đến nghệ thuật số” | `NEEDS_REVIEW` | `C3`:0.822, `C1`:0.822, `C2`:0.816 | `3.5`:0.822, `1.9`:0.822, `2.3`:0.816 | 0.822 / 0.000 / 0.000 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_0050` | `GUARD_CONTRASTIVE_CONFLICT`, `GUARD_BOUNDARY_1_9_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8419) rivals positive score (0.8301, gap=-0.0118 < 0 |
| `110` | SERIES “BẢN ĐỒ VĂN HÓA” - SỐ [12]: CÀ MAU | `NEEDS_REVIEW` | `C3`:0.841, `C1`:0.840, `C2`:0.840 | `3.2`:0.841, `1.9`:0.840, `2.3`:0.840 | 0.841 / 0.001 / 0.001 | `partial_anchor:CRIT_3_2_ANC_ANC_3_2_0046` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0010 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `111` | Workshop “Kinh tế tuần hoàn – Khi rác thải trở thành tài nguyên” | `NEEDS_REVIEW` | `C4`:0.832, `C3`:0.827, `C1`:0.827 | `4.5`:0.832, `3.2`:0.827, `1.9`:0.827 | 0.832 / 0.005 / 0.005 | `semantic_profile:CRIT_4_5_SEMANTIC_PROFILE` | — | NARROW_CRITERION_MARGIN: criterion_margin=0.0050 < min_criterion_margin=0.0150; NARROW_GROUP_MARGIN: group_margin=0 |
| `112` | Series “Bản đồ Văn hóa” - Số [10]: Quảng Ninh | `NEEDS_REVIEW` | `C4`:0.832, `C1`:0.832, `C3`:0.832 | `4.6`:0.832, `1.9`:0.832, `3.2`:0.832 | 0.832 / 0.001 / 0.001 | `verified_anchor:CRIT_4_6_ANC_ANC_4_6_0116` | `GUARD_EDGE_CASE`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_EDGE_CASE: Criterion 4.6 is marked edge_case=true (Q-012) and margin=0.0006 < 0.035.; NARROW_CRITERION_MARGIN |
| `113` | LET IT SHINE 2026 - Đêm Chung kết | `NEEDS_REVIEW` | `C3`:0.827, `C1`:0.823, `C4`:0.817 | `3.3`:0.827, `1.6`:0.823, `3.8`:0.819 | 0.827 / 0.004 / 0.004 | `verified_anchor:CRIT_3_3_ANC_ANC_3_3_0096` | `GUARD_3_3_MOBILIZATION`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_3_3_MOBILIZATION: Criterion 3.3 predicted without observable mobilization cue ('huy động lực lượng / huy động |
| `114` | MINIGAME 20/11 / GIỮ MÙA PHẤN - GÓI TRỌN YÊU THƯƠNG, GỬI NGÀN TRI ÂN | `NEEDS_REVIEW` | `C3`:0.844, `C4`:0.824, `C1`:0.815 | `3.5`:0.844, `3.1`:0.832, `3.2`:0.831 | 0.844 / 0.019 / 0.012 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_9005` | `GUARD_BOUNDARY_3_1_VS_3_5`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_BOUNDARY_3_1_VS_3_5: Narrow 3.1 vs 3.5 boundary (margin=0.0122 < 0.025): verify political/history/arts/sports |
| `115` | TALKSHOW “TỪ BẢN LÀNG ĐẾN GIẢNG ĐƯỜNG” | `NEEDS_REVIEW` | `C1`:0.840, `C2`:0.836, `C3`:0.836 | `1.9`:0.840, `2.3`:0.836, `3.3`:0.836 | 0.840 / 0.004 / 0.004 | `archetype:CRIT_1_9_ARCH_01` | `GUARD_CONTRASTIVE_CONFLICT` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8526) rivals positive score (0.8462, gap=-0.0063 < 0 |
| `116` | WORKSHOP “VĂN HÓA CỦA NGƯỜI TRẺ TRONG BỐI CẢNH SỐ – TỪ CÁCH NGHĨ ĐẾN CÁCH SỐNG” | `NEEDS_REVIEW` | `C3`:0.840, `C4`:0.835, `C1`:0.832 | `3.5`:0.840, `4.5`:0.835, `4.3`:0.832 | 0.840 / 0.005 / 0.005 | `verified_anchor:CRIT_3_5_ANC_ANC_3_5_0050` | `GUARD_CONTRASTIVE_CONFLICT`, `ADVISORY_OPEN_POLICY_QUESTION` | GUARD_CONTRASTIVE_CONFLICT: Negative/contrastive similarity (0.8627) rivals positive score (0.8488, gap=-0.0139 < 0 |
