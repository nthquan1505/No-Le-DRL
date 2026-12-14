# Repository, Data & Existing System Inventory

- **Generated (UTC):** `2026-12-12 17:45:48 UTC`
- **Workspace Root:** `c:/Users/Dell/Desktop/HOCTAP/HCMUS/CT/VA DRL/No-Le-DRL`
- **Read-Only Guarantee:** All original datasets, indexes, Rubric files, source modules, and previous outputs remain untouched.

## 1. Input Resource Inventory

| Resource | Actual Path | Size (B) | Rows | SHA-256 | Role | Reliability |
|---|---|---:|---:|---|---|---|
| `activities_sample.csv` | `data/raw/activities_sample.csv` | 284771 | 1330 | `1c4f55bcbc70b6f1...` | Official CTSV labeled activity list (title-only Ground Truth Ma_Muc) | Primary Official Sample Reference (no descriptions/formats; contains 421 non-event_matchable + 9 null + 8 legacy 3.6 rows) |
| `events(with original title).csv` | `data/raw/events(with original title).csv` | 930453 | 206 | `6e795dd3510ffe79...` | Crawled Facebook event posts + URL/title/keyword candidate matching & manual conclusion | Primary Crawled Real-Event Corpus (206 rows, full descriptions & formats; matching requires verification) |
| `sample_events.db` | `data/raw/sample_events.db` | 1175552 | 203 | `9fca3ece0a7264fe...` | SQLite snapshot of crawled Facebook events table | Reconciled Counterpart DB (203 rows; shifted event_id vs CSV on 166/199 URL matches; opened read-only) |
| `sample_embeddings.npy` | `data/processed/cls_index/sample_embeddings.npy` | 1394816 | — | `6b64b757861efb7c...` | Frozen E5-small 384-d embeddings for Production Sample Branch | Read-Only Reference Index (908 rows = 900 cohort + 8 legacy 3.6; sliced per fold, never modified) |
| `sample_metadata.parquet` | `data/processed/cls_index/sample_metadata.parquet` | 140398 | 908 | `5a8c72294f6edb1b...` | Metadata for sample_embeddings.npy | Read-Only Reference Metadata (exact filename sample_metadata.parquet) |
| `embedding_config.json` | `data/processed/cls_index/embedding_config.json` | 3588 | — | `2c40317cda7dece0...` | Frozen E5 model & prefix specification | Authoritative Embedding Spec (intfloat/multilingual-e5-small, rev 614241f622f53c4eeff9890bdc4f31cfecc418b3) |
| `rubric.yaml` | `data/raw/rubric.yaml` | 154180 | — | `28683080df6fa6d2...` | Legacy production Rubric v5-mvp | CONTAMINATED Legacy Baseline (contains school titles from activities_sample/events_full; NOT used as clean Rubric) |
| `rubric_v2.yaml` | `outputs/rubric_rebuild_v2/rubric_v2.yaml` | 135667 | — | `694d7a36efcc2ec6...` | Source-first clean Rubric V2 built from res/drl2025.pdf | Clean Previous Rubric Baseline (51 items: 18 event_matchable=true, 30 false, 3 null) |
| `rubric_prototypes_v2.jsonl` | `outputs/rubric_rebuild_v2/rubric_prototypes_v2.jsonl` | 32001 | 22 | `bf9d1c02a96f31f8...` | Rubric V2 official_definition prototypes (22 rows) | Baseline Rubric Prototypes (4 group + 18 criterion official definitions, 0 anchors) |
| `rubric_embeddings_v2.npy` | `outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy` | 33920 | — | `ad69d68c8d917932...` | Frozen Rubric V2 E5 embeddings (22 x 384) | Baseline Rubric Vectors (B0 reference) |
| `rubric_open_questions_v2.md` | `outputs/rubric_rebuild_v2/rubric_open_questions_v2.md` | 44034 | — | `3cb4d2f9401ef812...` | 17 unresolved substantive policy/taxonomy questions Q-001..Q-017 | Authoritative Uncertainty Registry |
| `drl2025.pdf` | `res/drl2025.pdf` | 343118 | — | `88eede78085663fc...` | QĐ 1028/QĐ-KHTN-CTSV dated 04/09/2020 official regulation PDF | Normative Reference (EXPIRED legally; accepted_for_mvp pending current regulation) |
| `drl2025.md` | `res/drl2025.md` | 33264 | — | `dd4fee7b900b52e3...` | Markdown extraction of QĐ 1028/QĐ-KHTN-CTSV | Readable Normative Text (EXPIRED legally; accepted_for_mvp) |
| `split_manifest.csv` | `outputs/benchmark_3x3_v2/runs/2026-11-29_rubricv2_samplecurrent_seed42/split_manifest.csv` | 232952 | 900 | `db881fe0e004767a...` | Historical 900-row Train/Dev/Test split manifest (seed 42) | HISTORICALLY OBSERVED (136-row Test already evaluated in 3x3 Benchmark & Experiments A/B/C) |
| `rubric_evidence_analysis_203_events.md` | `outputs/rubric_evidence_analysis_203_events.md` | 641444 | — | `3fd9f70eadd198cb...` | Prior 203-event read-only Rubric audit report | Prior Corpus Familiarity Source (disclosed in leakage_audit.md) |
| `classification_config.yaml` | `configs/classification_config.yaml` | 5358 | — | `ef656ab2915c312f...` | Production 2-branch hierarchical kNN & decision config | Read-Only Baseline Algorithm & Threshold Spec |

## 2. Verified Architecture of Existing System (From Direct Code Inspection)

- **Preserved 3×3 Query-Profile Matrix (`src/classification/embeddings/event_text_builder.py` & `evaluation/benchmark_3x3/`):**
  - `V1 = title` (`query: {title}`)
  - `V2 = title_description` (`query: {title} {description}`)
  - `V3 = title_description_format` (`query: {title}. Hình thức: {semantic_format_tokens}. {description}` — excluding pure delivery tokens `online/offline/trực tuyến/trực tiếp`)
  - 9 matrix cells `E11..E33` combine `sample_branch_vector ∈ {V1, V2, V3}` × `rubric_branch_vector ∈ {V1, V2, V3}`.
- **Preserved Classifier Families (`src/classification/` & `outputs/experiment_C_architecture_ablation/`):**
  - **`flat-kNN` (`E1`):** Global cosine retrieval over `K=10` eligible `event_matchable=true` Sample neighbors across all groups `C1–C4`, aggregated via `positive_clip` similarity-weighted voting (`w_i = max(sim_i, 0)`), normalized by sum of positive weights.
  - **`2-branch-kNN` (`E0` Hierarchical & `E3A/E3B` Flat Late Fusion):**
    - *Production `HierarchicalTwoStageKNN` (`E0`):* Stage-1 fuses global Sample kNN (`k1=10`) + Rubric group max cosine (`C1..C4`) via `min_max` normalization and `stage1_fusion_beta=0.50` → hard filter to Top-2 groups (`candidate_group_count=2`). Stage-2 restricts Sample kNN (`k2=10`) & Rubric criterion prototypes to those 2 groups, aggregates Rubric type-stratified max cosine (`official_definition=1.00, criterion_definition=1.00, verified_anchor=1.00, partial_anchor=0.85, keyword_context=0.75, draft_anchor=0.70`), applies `min_max` per branch, and fuses with `stage2_fusion_alpha=0.50` and `missing_branch_reference_policy=reweight_available_branch` (or `zero_fill`).
    - *Decision Handler (`ConfidenceAndDecisionHandler`):* `no_match_max_raw_similarity=0.70`, `min_top_raw_similarity_for_predict=0.78`, `min_group_margin=0.05`, `min_criterion_margin=0.08`, Guards A–H (`Q10` 3.1↔3.5 margin 0.18, `3.3` mobilization cue, `1.9` margin 0.12, `require_branch_agreement_when_both_available=true`, `route_draft_only_to_review=true`).
    - *Flat Late-Fusion (`E3A/E3B`):* Removes Stage-1 hard pruning and fuses global Sample + global Rubric criterion scores directly via weighted min-max (`E3A`) or Reciprocal Rank Fusion (`E3B`).

## 3. Summary of Source Reconciliation & Identity Audit Findings

- **Union of crawled records (`source_reconciliation.csv`):** **210** records (`BOTH_URL_EXACT = 199`, `CSV_ONLY = 7`, `DB_ONLY = 4`).
- **SQLite vs CSV Key Instability:** `166/199` URL-matched pairs have shifted `event_id` between `sample_events.db` (203 rows) and `events(with original title).csv` (206 rows), and `2` URL-matched pairs disagree in `category` (`CSV 11 [1.6]` vs `DB 109 [3.1]`; `CSV 108 [3.2]` vs `DB 91 [1.9]`). Canonical `post_url` is the primary reconciliation key.
- **Identity Audit Breakdown (`identity_matching_audit.csv`):** `{'CONFLICTING_EVIDENCE': 38, 'STRONG_IDENTITY': 97, 'UNVERIFIED_MATCH': 61, 'POTENTIALLY_STRONG_REVIEWED': 10, 'WEAK_FUZZY_MATCH': 4}`
- **Strict Verified 18-Class `event_matchable=true` Crawled Corpus:** **104** records across **100** unified event families and **9** criteria: `{'1.6': 12, '1.9': 39, '2.3': 2, '3.1': 8, '3.2': 1, '3.3': 2, '3.5': 27, '4.3': 7, '4.5': 6}`.
- **Special Audit Counts:** `3` verified `event_matchable=false/null` records quarantined in `artifacts/non_event_matchable_evidence.csv`; `15` posts containing explicit DRL clues audited in `artifacts/sanitization_audit.csv`; `61` unverified records (`50 Not accepted` + `8 No Match` + `4 DB_ONLY`) separated in `unverified_records.csv`; `42` conflicting/weak-fuzzy matches documented in `suspicious_matches.csv`.
