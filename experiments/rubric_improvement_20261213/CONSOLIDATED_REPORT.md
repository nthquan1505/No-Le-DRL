# BÁO CÁO TỔNG HỢP: CẢI TIẾN RUBRIC, ĐÁNH GIÁ CHẤT LƯỢNG VÀ THỰC NGHIỆM MÔ HÌNH CHỐNG RÒ RỈ (HCMUS ĐRL)

- **Mã thí nghiệm:** `rubric_improvement_20261213`
- **Ngày tổng hợp:** `2026-12-13`
- **Phiên bản Rubric đóng băng:** `khtn-drl-rubric-v3.1-improved-leakage-safe` (`125` anchor train-only có truy vết nguồn gốc)
- **Git Commit gốc:** `3c8335c84fe9c0652538b3d1312bad4062bcf37c` | **Random Seed:** `42`
- **Quyết định nghiệm thu cuối cùng:** **`D. Insufficient evidence — Chưa đủ bằng chứng để kết luận`**

---

## Tóm tắt Điều hành & Đề xuất Phương án

### 1. Kết luận cốt lõi (tách bạch Chất lượng Rubric vs. Hiệu quả Mô hình)
- **Chất lượng bản thân Rubric (`v3.1` vs `rubric_v2`):** Cải thiện rõ rệt về mặt ngữ nghĩa, ranh giới tiêu chí và khả năng khớp độc lập (`B3` Rubric-only tăng trên cả 4 tập đánh giá: `+24.71 pp` trên C1 Dev `11.76% -> 36.47%`; `+26.32 pp` trên C1 Locked Test `0.00% -> 26.32%`; `+12.06 pp` trên C2 Dev `16.35% -> 28.42%`; `+13.43 pp` trên C2 Holdout `14.18% -> 27.61%`).
- **Hiệu quả khi ghép vào `2-branch-kNN`:** Kết hợp `v3.1` với chính sách `zero_fill` cải thiện mạnh trên Dev CV và C2 Holdout (`+9.12` đến `+15.29 pp` so với `B0`, xóa sổ `63–76` lỗi dương tính giả `3.9/3.10` về `0`). Tuy nhiên, trên **Locked Test thực tế độc lập (`N = 19`)**, `E13_B1_HierZF_V3` (`52.63%`, Top-3 `84.21%`, selective precision `100% [4/4]`) và `E13_B4_FlatZF_V3_a65` (`42.11%`, `ECE = 0.3073`) **chưa vượt được** `E13_A0_flat_knn_V1` (`57.89%`) và `E13_B0_Hier_V2` (`57.89%`).
- **Thang điểm chất lượng (0–4):** Policy fidelity **`2/4`** *(Hard Gate chưa hoàn tất do `QĐ 1028/2020` hết hạn & `Q-001..Q-017` chờ CTSV)* | Semantic clarity **`3/4`** | Coverage **`2/4`** | Anchor reliability **`3/4`** *(Hard Gate đạt)* | Empirical validity **`2/4`**.

### 2. Đề xuất phương án phù hợp
1. **Ngắn hạn (an toàn ngay cho MVP):**
   - Không triển khai ghép phẳng `min_max` (`B4_FlatZF`) và không chốt nhãn tự động 100%.
   - Nếu giữ `2-branch-kNN (Hierarchical)`: bật ngay **`zero_fill`** thay `reweight_available_branch`, dùng cấu hình bất đối xứng **`E13`** (Sample dùng `title V1`, Rubric dùng `V3_san`), và chỉ `PREDICTED` khi hai nhánh đồng thuận (`85–100%` precision), còn lại đẩy sang `NEEDS_REVIEW`.
   - Nếu ưu tiên Top-1 đơn giản nhất hiện tại: giữ **`flat-kNN (A0)` dùng `V1 title`** làm dự đoán chính và dùng Rubric `v3.1` để gợi ý Top-3 / cảnh báo mâu thuẫn.
2. **Vòng phát triển tiếp theo (để đạt mức chấp nhận `A` hoặc `B`):**
   - Bổ sung quy chế ĐRL hiện hành thay `QĐ 1028/2020` và xin CTSV chốt `Q-001..Q-017` + tình trạng `3.6/3.11/6.4`.
   - Thu thập thêm `>= 100` bài đăng đầy đủ mô tả có kiểm chứng chéo (`>= 2` người duyệt) cho các tiêu chí thưa để Locked Test đạt `>= 5` family/tiêu chí.
   - Xây dựng chỉ mục Sample đa góc nhìn (`V1 + V3_san`) và thay chuẩn hóa `min_max` phẳng bằng chuẩn hóa có hiệu chỉnh xác suất (temperature/softmax scaling hoặc gating theo độ tin cậy nhánh Sample).

---

## Mục lục Báo cáo Chi tiết

- [Phần 1. Tóm tắt Nghiên cứu Tổng quan (Final Research Summary)](#phan-1-tom-tat-nghien-cuu) *(nguồn: `final_research_summary.md`)*
- [Phần 2. Kiểm toán Nguồn Dữ liệu & Kiến trúc Hiện tại (Data Inventory)](#phan-2-kiem-toan-du-lieu) *(nguồn: `data_inventory.md`)*
- [Phần 3. Kiểm toán Chia tập & Chống Rò rỉ Dữ liệu (Leakage Audit)](#phan-3-kiem-toan-chong-ro-ri) *(nguồn: `leakage_audit.md`)*
- [Phần 4. Báo cáo Cải tiến Rubric v2 -> v3.1 (Rubric Improvement Report)](#phan-4-bao-cao-cai-tien-rubric) *(nguồn: `rubric_improvement_report.md`)*
- [Phần 5. Nhật ký Thay đổi Chi tiết CHG-01..CHG-08 (Rubric Change Log)](#phan-5-nhat-ky-thay-doi) *(nguồn: `rubric_change_log.md`)*
- [Phần 6. Báo cáo Kiểm định Cấu trúc, Nguồn gốc & Đóng băng (Rubric Validation)](#phan-6-kiem-dinh-va-dong-bang) *(nguồn: `rubric_validation_report.md`)*
- [Phần 7. Báo cáo So sánh Mô hình flat-kNN, 2-branch-kNN & Ma trận 3x3 (Model Comparison)](#phan-7-so-sanh-mo-hinh) *(nguồn: `model_comparison_report.md`)*
- [Phần 8. Đánh giá Chất lượng Rubric & Scorecard 0–4 (Rubric Quality Assessment)](#phan-8-danh-gia-chat-luong-rubric) *(nguồn: `rubric_quality_assessment.md`)*
- [Phần 9. Quyết định Nghiệm thu Cuối cùng (Final Rubric Acceptance Decision)](#phan-9-quyet-dinh-nghiem-thu) *(nguồn: `rubric_acceptance_decision.md`)*

---

<a id="phan-1-tom-tat-nghien-cuu"></a>

## Phần 1. Tóm tắt Nghiên cứu Tổng quan (Final Research Summary)

> *Tài liệu nguồn: `final_research_summary.md`*

### Final Research Summary

- **Experiment Directory:** `experiments/rubric_improvement_20261213/`
- **Frozen Rubric:** `khtn-drl-rubric-v3.1-improved-leakage-safe` ([`rubric_improved.yaml`](rubric_improved.yaml))
- **Mandatory Acceptance Decision:** **`D. Insufficient evidence — Cannot conclude yet`** ([`rubric_acceptance_decision.md`](rubric_acceptance_decision.md))

---

#### Executive Answers to the 9 Research Questions

##### 1. Did the Rubric itself become better?
**Yes — semantically and structurally.** Compared with source-first `rubric_v2` (`0` anchors, `11.76%` C1 Dev / `0.00%` Locked Test Rubric-only accuracy), `v3.1` adds crisp operational descriptions, two-sided confusion boundaries (`1.9↔3.5`, `4.3↔4.5`, `1.6↔3.1`), `3.9/3.10` boilerplate exclusions, cleaned `3.3` mobilization cues (`CHG-08`), and `125` balanced train-only provenance-tracked prototypes. This raised standalone Rubric-only Top-1 accuracy (`B3-V3` vs `B3-V2`) in **all four evaluations**: `+24.71 pp` on C1 Dev (`36.47%`), `+26.32 pp` on untouched C1 Locked Test (`26.32%`, `5/19` vs `0/19`), `+12.06 pp` on C2 Dev (`28.42%`), and `+13.43 pp` on C2 Holdout (`27.61%`).

##### 2. Is the improvement sufficiently supported by evidence?
**Partially — yes for semantic alignment, no for full deployment.** Paired family-clustered bootstrap tests confirm statistically significant standalone Rubric gains on Dev (`p = 0.00032` C1 Dev, `p < 0.0005` C2 Dev). However, statutory policy evidence is incomplete (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` is expired; `Q-001..Q-017` lack CTSV rulings), semantic review used a single evaluator, `7` criteria remain sparse (`<= 3` Dev families or `0` samples), and untouched real-event Locked Test evidence is underpowered (`N = 19`, `p = 0.0625`).

##### 3. Did the improved Rubric improve `2-branch-kNN`?
**On Dev CV and Cohort 2 Historical Holdout: Yes (strongly, when combined with `zero_fill`). On untouched `N=19` Locked Test: No.**
- Eliminating `reweight_available_branch` in favor of `zero_fill` plus `v3.1` boosted `B1_HierZF_V3` over `B0_Hier_V2` by **`+9.12 pp`** (`53.49% -> 62.60%`, C2 Dev), **`+12.69 pp`** (`52.99% -> 65.67%`, `p = 0.0095`, C2 Holdout), and **`+9.41 pp`** (`58.82% -> 68.24%`, C1 Dev `E13`), while reducing `3.9/3.10` false positives from `63–76` down to **`0`**.
- Conversely, on the untouched `N=19` C1 Locked Test, `E13_B1_HierZF_V3` scored **`52.63%`** (`10/19`), trailing `E13_B0_Hier_V2` (`57.89%`, `11/19`), though achieving higher Top-3 (`84.21%`) and `100.0%` selective precision (`4/4` auto-predicted). Uncalibrated flat `min_max` fusion (`B4_FlatZF_V3_a65`) dropped sharply to `42.11%` (`8/19`) on Locked Test `E13`.

##### 4. Does `2-branch-kNN` outperform `flat-kNN` (`A0`)?
**No on overall Top-1 accuracy outside C1 Dev `E13`.**
- C2 Dev (`N=746`): `A0` achieves `64.61%` vs `B4_a65` `63.40%` (`-1.21 pp`, `p = 0.391`) and `B1_HierZF_V3` `62.60%`, though `B1/B4` improve Macro-F1 (`0.42–0.43` vs `0.354`).
- C1 Dev (`N=85`, `E13`): `E13_B1_FlatZF_V3` (`70.59%`) and `E13_B1_HierZF_V3` (`68.24%`) beat `E13_A0` (`63.53%`), **but only in Dev CV**.
- C1 Untouched Locked Test (`N=19`, `E13`): `A0` scores **`57.89%` (`11/19`)**, beating `B1_HierZF_V3` (`52.63%`) and `B4_FlatZF_V3_a65` (`42.11%`). *(Under symmetric `E33`, full post descriptions hurt `A0` down to `47.37%` because the Sample index stores title-only vectors.)*

##### 5. Does the Rubric branch provide complementary value?
**Yes — selectively when gated (`HierZF`), whereas ungated flat fusion (`min_max`) can break strong Sample predictions.**
- On C2 Dev (`N=746`), `B1_HierZF_V3` rescued **`41`** Sample errors while breaking `28` (**net `+13`**, reversing `B0_V2` net harm).
- On C1 Locked Test, `B1_HierZF_V3` rescued `1` Sample error (`CRAWL_CSV_141_DB_145`) and reached `84.21%` Top-3 & `100%` precision when `Sample+Rubric` agreed, while `B3_V3` uniquely recovered `4.3` on `CRAWL_CSV_189_DB_190`. However, uncalibrated flat `min_max` scaling amplified weak Rubric logits to override correct Sample predictions (`0` rescued vs `3–4` broken).

##### 6. Which criteria remain unreliable?
- **Statutorily blocked (`null`):** `3.6, 3.11, 6.4`.
- **Zero empirical positives (`0` Sample / Dev rows):** `3.9, 3.10`.
- **Severely sparse (`<= 3` Dev families):** `1.5, 2.2, 3.13, 4.2, 4.6`.
- **High boundary/convention instability:** `3.1`, `3.2`, `3.3` (mobilization vs regular participation), and the `1.9 ↔ 3.5` talkshow/workshop frontier.

##### 7. Is the test genuinely leakage-free?
**Yes for Cohort 1 Untouched Locked Test (`N=19`) and nested CV folds; No for Cohort 2 Historical Holdout (`N=134`).**
- `locked_test_manifest.csv` (`19` families) was quarantined prior to Rubric drafting, with programmatic verification confirming **zero overlap** across `event_family_id`, `record_id`, canonical URLs, Sample STTs, normalized titles, and stems against both `anchor_bank_train_only.csv` and Cohort 1/2 Dev indices.
- `C2 Historical Holdout` (`N=134`) is explicitly flagged `HISTORICALLY_OBSERVED_NOT_INDEPENDENT` and excluded from unbiased generalization claims.

##### 8. What is the final Rubric acceptance decision?
**`D. Insufficient evidence — Cannot conclude yet`** ([`rubric_acceptance_decision.md`](rubric_acceptance_decision.md)). Score summary (`0–4`): Policy fidelity `2` *(Hard Gate Incomplete)*, Semantic clarity `3`, Coverage `2`, Anchor reliability `3` *(Hard Gate Passed)*, Empirical validity `2`.

##### 9. Recommended Next Development Iteration
1. **Regulatory & CTSV Alignment:** Secure current active HCMUS DRL regulation (replacing expired `QĐ 1028/2020`) and obtain CTSV rulings on `Q-001..Q-017` (`3.5` scope, `3.6/3.11/6.4`, `1.9↔3.5`, `4.3↔4.5`, `3.3`).
2. **Real-Event Corpus & Coverage Expansion:** Collect and double-verify (`>= 2` annotators) `>= 100` additional full-post crawled events targeting underrepresented criteria (`1.5, 2.2, 2.3, 3.1, 3.2, 3.3, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.6`) for a statistically powered untouched Locked Test.
3. **Architecture & Representation Fix:** Build a multi-view (`V1` + `V3_san`) Sample index so full posts do not suffer `-11.76 pp` embedding shift against title-only Sample vectors, keep `zero_fill` in production config, and replace raw `min_max` flat fusion with softmax/temperature-scaled fusion guarded by branch confidence.

---

<a id="phan-2-kiem-toan-du-lieu"></a>

## Phần 2. Kiểm toán Nguồn Dữ liệu & Kiến trúc Hiện tại (Data Inventory)

> *Tài liệu nguồn: `data_inventory.md`*

### Repository, Data & Existing System Inventory

- **Generated (UTC):** `2026-12-12 17:45:48 UTC`
- **Workspace Root:** `c:/Users/Dell/Desktop/HOCTAP/HCMUS/CT/VA DRL/No-Le-DRL`
- **Read-Only Guarantee:** All original datasets, indexes, Rubric files, source modules, and previous outputs remain untouched.

#### 1. Input Resource Inventory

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

#### 2. Verified Architecture of Existing System (From Direct Code Inspection)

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

#### 3. Summary of Source Reconciliation & Identity Audit Findings

- **Union of crawled records (`source_reconciliation.csv`):** **210** records (`BOTH_URL_EXACT = 199`, `CSV_ONLY = 7`, `DB_ONLY = 4`).
- **SQLite vs CSV Key Instability:** `166/199` URL-matched pairs have shifted `event_id` between `sample_events.db` (203 rows) and `events(with original title).csv` (206 rows), and `2` URL-matched pairs disagree in `category` (`CSV 11 [1.6]` vs `DB 109 [3.1]`; `CSV 108 [3.2]` vs `DB 91 [1.9]`). Canonical `post_url` is the primary reconciliation key.
- **Identity Audit Breakdown (`identity_matching_audit.csv`):** `{'CONFLICTING_EVIDENCE': 38, 'STRONG_IDENTITY': 97, 'UNVERIFIED_MATCH': 61, 'POTENTIALLY_STRONG_REVIEWED': 10, 'WEAK_FUZZY_MATCH': 4}`
- **Strict Verified 18-Class `event_matchable=true` Crawled Corpus:** **104** records across **100** unified event families and **9** criteria: `{'1.6': 12, '1.9': 39, '2.3': 2, '3.1': 8, '3.2': 1, '3.3': 2, '3.5': 27, '4.3': 7, '4.5': 6}`.
- **Special Audit Counts:** `3` verified `event_matchable=false/null` records quarantined in `artifacts/non_event_matchable_evidence.csv`; `15` posts containing explicit DRL clues audited in `artifacts/sanitization_audit.csv`; `61` unverified records (`50 Not accepted` + `8 No Match` + `4 DB_ONLY`) separated in `unverified_records.csv`; `42` conflicting/weak-fuzzy matches documented in `suspicious_matches.csv`.

---

<a id="phan-3-kiem-toan-chong-ro-ri"></a>

## Phần 3. Kiểm toán Chia tập & Chống Rò rỉ Dữ liệu (Leakage Audit)

> *Tài liệu nguồn: `leakage_audit.md`*

### Historical Exposure & Leakage Audit

- **Generated (UTC):** `2026-12-12 17:47:04 UTC`
- **Random Seed:** `42`

#### 1. Historical Data Usage & Contaminated Artifacts Disclosure

1. **Legacy `data/raw/rubric.yaml` (`khtn-2025-26-verified-v5-mvp`):** Cross-referenced in `outputs/rubric_quality_overlap_audit/rubric_anchor_provenance.csv` — contains school titles overlapping directly with `activities_sample.csv` (`212` matched anchor rows). **Excluded as clean baseline**; `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`0` event-derived anchors) is used as baseline `B0`.
2. **Historical `benchmark_3x3_v2` Locked Test (`136` records / `128` families in `split_manifest.csv`):** Already evaluated in Benchmark 3×3 (`benchmark_3x3_v2`) and Experiments A, B, and C. Therefore, that historical `136`-record split is explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** and is NEVER treated as an untouched test set.
3. **Prior `sample_events.db` Inspection (`outputs/rubric_evidence_analysis_203_events.md`):** The `203` crawled rows were previously read in an earlier repository audit. We disclose this prior corpus familiarity transparently as a limitation in the final verdict. Programmatically, however, `locked_test_manifest.csv` is **strictly blinded and isolated** during all Rubric construction, archetype extraction, anchor selection, hyperparameter tuning, and Dev CV error analysis (Phases 3–7).
4. **Cross-Split Overlap Between Cohort 1 Verified Posts and Historical 900-Row Split:**
   - Total Cohort 1 (`N = 104`): `{'train': 83, 'test': 10, 'dev': 11}`
   - New Cohort 1 Dev Pool (`N = 85`): `{'train': 66, 'test': 8, 'dev': 11}`
   - New Cohort 1 Untouched Locked Test (`N = 19`): `{'train': 17, 'test': 2}`
   - Notice that because Cohort 1 crawled posts correspond to official `activities_sample.csv` events, **any Sample retrieval index or Rubric anchor bank used when evaluating Cohort 1 Locked Test MUST exclude ALL Cohort 1 Locked Test `event_family_id`s, `source_stt`s, normalized titles, and canonical stems**.

#### 2. Explicit DRL Code Leakage Within Post Texts

- Among all `210` reconciled crawled posts, **`15`** contain explicit DRL/criterion/point clues (`Mục 6.4`, `+X điểm rèn luyện`, etc.); within Cohort 1 verified corpus (`N = 104`), **`9`** (`6` in Dev Pool, `3` in Locked Test) contain explicit DRL mentions.
- Primary model evaluation uses **`F3` (leakage-controlled sanitized title + description + reliable format)** where explicit criterion codes and DRL point promises are deterministically stripped (`scripts/text_sanitizer.py`), while `F2` (unsanitized) is reported separately to quantify explicit-clue inflation.

#### 3. Partition Summary (Family-Grouped, Stratified by `verified_category`)

| Cohort / Partition | Records | Families | Criteria Covered | Independence / Role |
|---|---:|---:|---:|---|
| Cohort 1 — `train_manifest.csv` | 68 | 64 | 9 | Primary Development Train |
| Cohort 1 — `dev_manifest.csv` | 17 | 17 | 8 | Primary Development Validation |
| **Cohort 1 — Dev Pool (`5`-fold `StratifiedGroupKFold`)** | **85** | **81** | **9** | **Primary Grouped CV Tuning & Model Comparison** |
| **Cohort 1 — `locked_test_manifest.csv`** | **19** | **19** | **6** | **Untouched Frozen Test (Blinded in Phases 3–7)** |
| Cohort 2 — `cohort2_dev_cv_manifest.csv` | 746 | 685 | 16 | Title-Only Official Sample Dev CV (excludes all C1 Test families) |
| Cohort 2 — Historical Holdout | 134 | 126 | 13 | `HISTORICALLY_OBSERVED_NOT_INDEPENDENT` Reference Only |

##### Cohort 1 Per-Criterion Support & Statistical Sufficiency Warning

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

#### 4. Programmatic Zero-Leakage Verification Results

- Cohort 1 Dev Pool vs Locked Test `event_family_id` overlap: **0** (asserted)
- Cohort 1 Dev Pool vs Locked Test `record_id` overlap: **0** (asserted)
- Cohort 1 Dev Pool vs Locked Test `canonical_url` overlap: **0** (asserted)
- Cohort 2 Dev Pool vs Cohort 1 Locked Test `event_family_id` / `source_stt` / `normalized_title` / `canonical_stem` overlap: **0** (asserted)
- Fold-level `event_family_id` overlap across all 5 outer folds in Cohort 1 & Cohort 2: **0** (asserted)
- Fold-specific Rubric anchors in Phases 4–5 will filter out ALL validation-fold families dynamically before embedding.

---

<a id="phan-4-bao-cao-cai-tien-rubric"></a>

## Phần 4. Báo cáo Cải tiến Rubric v2 -> v3.1 (Rubric Improvement Report)

> *Tài liệu nguồn: `rubric_improvement_report.md`*

### Rubric Improvement Report (`rubric_v2` → `khtn-drl-rubric-v3.1-improved-leakage-safe`)

- **Experiment ID:** `rubric_improvement_20261213`
- **Baseline Rubric:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`, 22 `official_definition` prototypes, 0 anchors)
- **Improved Rubric:** [`rubric_improved.yaml`](rubric_improved.yaml) / [`rubric_improved.json`](rubric_improved.json) (`khtn-drl-rubric-v3.1-improved-leakage-safe`, 125 balanced provenance-tracked anchors)

---

#### 1. Initial Weaknesses in Baseline `rubric_v2`
Based on direct code/data inspection and Dev baselines (`B3_rubric_only_V2`, `B0_2branch_hier_V2`):

1. **Zero Real-Event Lexicon Coverage (`0` anchors):** `rubric_v2` relies exclusively on short administrative wording from `res/drl2025.pdf`. As a result, `B3_rubric_only_V2` scored only **`11.76%` Top-1** on Cohort 1 Dev CV (`N=85`), **`0.00%` (`0/19`)** on Cohort 1 Locked Test, and **`16.35%`** on Cohort 2 Dev CV (`N=746`). Everyday terms (`workshop`, `talkshow`, `seminar`, `hackathon`, `VSTEP`, `TOEIC`, `gây quỹ`, `bữa cơm yêu thương`, `minigame`) had weak embedding alignment with legal prose.
2. **Generic Boilerplate Substring Trap (`3.9` and `3.10` Hub Magnets):** Because `3.9` and `3.10` definitions mention university-level institutional bodies (`Trường ĐH KHTN`, `ĐHQG-HCM`) while having 0 historical Sample positives, Stage-2 `reweight_available_branch` routed ambiguous queries toward `3.9/3.10`, causing **`63` false positives** on Cohort 2 Dev (`N=746`) and **`6` FPs** on Cohort 1 Dev (`N=85`).
3. **Lack of Group-Level Operational Phrasing (`C1–C4`):** Stage-1 missed `39/764` gold groups in historical benchmarks when post titles lacked explicit regulatory nouns.
4. **Implicit Confusion Boundaries & Over-broad `3.3` / `format` Noise (uncovered in Dev Error Analysis `v3.0 -> v3.1`):**
   - `1.9` vs `3.5`: Career/skill workshops (`talkshow`, `kỹ năng số`, `AI`) overlap heavily.
   - `4.3` vs `4.5`: Direct volunteer service vs fundraising workshops/book drives overlap.
   - `3.3` Student Mobilization vs general contests/shows (`Sing with FETEL`, scholarships erroneously matched `3.3` via underlying role conventions in Dev).
   - Unfiltered raw `format` strings injected noisy nouns (e.g., `cắm trại` hurting `3.1` precision).

---

#### 2. Authoritative Sources & Traceable Provenance Hierarchy
Every Rubric change adheres strictly to:
1. **Level 1 (Normative Policy Reference — Expired MVP Basis):** `res/drl2025.pdf` / `res/drl2025.md` (`QĐ 1028/QĐ-KHTN-CTSV`, `04/09/2020`). Used solely to preserve statutory intent (`POLICY_PDF`, 32 core/boundary/exclusion prototypes). **No rule, point value, or eligibility condition was invented.**
2. **Level 2 (Unresolved Policy Registry):** `outputs/rubric_rebuild_v2/rubric_open_questions_v2.md` (`Q-001` through `Q-017`).
3. **Level 3 (Official Sample GT — Train-Only):** Verified `activities_sample.csv` rows strictly inside the Cohort 2 Dev fold (`OFFICIAL_SAMPLE_VERIFIED`, 50 anchors).
4. **Level 4 (Verified Crawled Full Posts — Train-Only):** Cohort 1 `train_manifest.csv` records that passed canonical URL + identity verification (`STRONG_IDENTITY = 39`, `POTENTIALLY_STRONG_REVIEWED = 4`). Rejected/unverified/conflicting matches (`103` union rows in `suspicious_matches.csv` + `unverified_records.csv`) were **excluded**, and all Cohort 1 Locked Test families were **hard-blocked**.

---

#### 3. Summary of Changes (`CHG-01` through `CHG-08`)
Detailed item edits are logged in [`rubric_change_log.md`](rubric_change_log.md):

| Change ID | Target Criteria / Groups | Change Type | Key Modification & Expected Impact | CTSV Confirmation? |
|---|---|---|---|---|
| **CHG-01** | `groups.C1..C4` | `OPERATIONAL_CLARIFICATION` | Added activity-grounded `group_semantic_summary` capturing real post terminology (`seminar, workshop, hackathon, tình nguyện, quyên góp`). | No |
| **CHG-02** | `3.9`, `3.10` | `EXCLUSION_RULE_CANDIDATE` + Anchor Clean | Stripped institutional footer boilerplate (`Trường ĐH KHTN`, `ĐHQG-HCM`) from primary semantic prototypes; added explicit exclusions preventing general announcements from defaulting to `3.9/3.10`. | Recommended (`Q-012`) |
| **CHG-03** | `1.9`, `3.5` | `BOUNDARY` + `INCLUSION` + `EXCLUSION` | Distinguished academic/scientific/career workshops (`1.9`: research methods, thesis/seminar, STEM tools, company visits) from extracurricular soft-skill/club-life/e-sports/minigames (`3.5`). | **Yes (`Q-001, Q-007`)** |
| **CHG-04** | `4.3`, `4.5` | `BOUNDARY` + `EXCLUSION` | Separated hands-on community volunteer service (`4.3`: thăm hỏi, nấu ăn, lao động tình nguyện) from donation/fundraising/charity sales (`4.5`: quyên góp, gây quỹ, bán hàng gây quỹ). | **Yes (`Q-011`)** |
| **CHG-05** | `1.6`, `3.1`, `4.6` | `INCLUSION` + `BOUNDARY` | Added Hackathon/CTF/mock TOEIC-VSTEP operational archetypes to `1.6`; separated civic/historical/cultural/arts quizzes & competitions (`3.1`) from social-policy/BHYT/BHXH law quizzes (`4.6`). | **Yes (`Q-005`)** |
| **CHG-06** | `1.5, 2.2, 2.3, 3.2, 3.3, 3.8, 3.12, 3.13, 4.2, 4.6` | `OPERATIONAL_CLARIFICATION` + Train Anchors | Added policy-grounded descriptions, insufficient-evidence guidance, and train-only empirical exemplars capped at `<= 8` per criterion (`Thanh niên khỏe`, `Chủ nhật đỏ`, `AUN Summer Camp`, `My Jobs`). | Partial (`Q-008, Q-009, Q-012, Q-014`) |
| **CHG-07** | `3.6`, `3.11`, `6.4` | `POLICY_CONFIRMATION_REQUIRED` | Preserved `event_matchable: null` unchanged; explicitly documented unresolved statutory status (`Q-002, Q-003, Q-004`). | **Yes (Hard Gate)** |
| **CHG-08** *(v3.0 → v3.1)* | `3.3` + Anchor Normalization | `DATA_QUALITY` + `ANCHOR_UPDATE` | Triggered after Dev OOF error analysis on `v3.0`: required explicit mobilization/cheering/ceremony cues (`cổ động`, `lễ phát động`, `khai mạc`, `lễ phục`) for `3.3` empirical anchors and removed raw `format` tag substrings from anchor strings. | Reinforces `Q-009` |

---

#### 4. Two-Sided Boundary Examples (Verified Dev Records Only)

1. **`1.9` (Academic/Career Seminar) vs `3.5` (Extracurricular Club/Skill/Cultural):**
   - *Belongs to `1.9`:* `CRAWL_CSV_031_DB_031` (`UFAM_0062` — *Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026*) and `CRAWL_CSV_027_DB_027` (`UFAM_0051` — *[WESET x HCMUS] Sinh viên ứng dụng tiếng Anh trong học tập - từ công cụ ngôn ngữ đến lợi thế học thuật*). Reason: direct faculty/academic unit research or academic study-method training.
   - *Belongs to `3.5`:* `CRAWL_CSV_120_DB_123` (`UFAM_0390` — *Workshop “Decode the Silence - Giải mã thế giới không lời”*) and `CRAWL_CSV_142_DB_146` (`UFAM_0476` — *ONLINE QUIZ “SOUTHEAST ASIAN CULTURE”*). Reason: general cultural/life-skill/student-week club activity rather than specialized academic curriculum/research training.
   - *Unresolved edge needing CTSV (`Q-001/Q-007`):* Generic soft-skill or digital-citizenship AI talkshows (`CRAWL_CSV_156_DB_158` in Locked Test stayed genuinely ambiguous between `1.9` and `3.5`).
2. **`4.3` (Direct Volunteer Labor/Action) vs `4.5` (Donation/Fundraising):**
   - *Belongs to `4.3`:* `CRAWL_CSV_177_DB_179` (`UFAM_0678` — *Hoạt động tình nguyện “Vượt nắng”*) and `CRAWL_CSV_185_DB_186` (`UFAM_0729` — *Bữa cơm yêu thương*). Reason: participants contribute direct time and on-site volunteer labor.
   - *Belongs to `4.5`:* `CRAWL_CSV_203_DB_201` (`UFAM_0817` — *Workshop Gây Quỹ - Clay Your Dreams*) and `CRAWL_CSV_204_DB_202` (`UFAM_0824` — *Chương trình quyên góp Tủ sách yêu thương*). Reason: core qualifying mechanism is fundraising proceeds or donating books/items, even when structured like a workshop.
3. **`1.6` (Academic/Professional/Foreign-Language Contest) vs `3.1` (Ideology/Civic/Cultural/Law Contest):**
   - *Belongs to `1.6`:* `CRAWL_CSV_004_DB_004` (`UFAM_0011` — *Asian Hackathon for Green Future 2026*) and `CRAWL_CSV_006_DB_006` (`UFAM_0018` — *Thi thử TOEIC “To TOEIC and Beyond”*).
   - *Belongs to `3.1`:* `CRAWL_CSV_097_DB_100` (`UFAM_0283` — *Cuộc thi trực tuyến Tìm hiểu về cuộc đời và sự nghiệp cách mạng của đồng chí Hồ Tùng Mậu*) and `CRAWL_CSV_103_DB_106` (`UFAM_0294` — *HCMUS: Unlock the Rules 2026*).

---

#### 5. Anchor Coverage, Balance & Remaining Gaps
Across the `125` frozen prototypes in [`anchor_bank_train_only.csv`](anchor_bank_train_only.csv):
- **Well-covered (`6` criteria):** `1.6` (11 anchors, 8 families), `1.9` (12, 8), `3.1` (11, 8), `3.5` (12, 8), `4.3` (12, 8), `4.5` (10, 8).
- **Moderately covered (`5` criteria, mostly Sample title-only):** `2.3` (7), `3.2` (9), `3.3` (9), `3.8` (8), `3.12` (9).
- **Sparse (`5` criteria, `<= 3` Dev families):** `1.5` (3), `2.2` (2), `3.13` (2), `4.2` (4), `4.6` (2).
- **Zero empirical positive samples (`2` criteria):** `3.9` (1 core), `3.10` (1 core).
- **Unresolved statutory null (`3` criteria):** `3.6`, `3.11`, `6.4`.

**Empirical Effect of Rubric Improvement (Rubric-Only Branch `B3`, V2 → V3.1):**
- Cohort 1 Dev (`N=85`, `F3`): `11.76%` → **`36.47%`** (`+24.71 pp`, `p = 0.00032`)
- Cohort 1 Locked Test (`N=19`, `F3`): `0.00%` → **`26.32%`** (`+26.32 pp`, `5` rescued / `0` broken, `p = 0.0625`)
- Cohort 2 Dev (`N=746`): `16.35%` → **`28.42%`** (`+12.06 pp`, `p < 0.0005`)
- Cohort 2 Hist Holdout (`N=134`): `14.18%` → **`27.61%`** (`+13.43 pp`, `p = 0.0079`)

---

<a id="phan-5-nhat-ky-thay-doi"></a>

## Phần 5. Nhật ký Thay đổi Chi tiết CHG-01..CHG-08 (Rubric Change Log)

> *Tài liệu nguồn: `rubric_change_log.md`*

### Rubric Improvement Change Log (`rubric_v2.yaml` -> `rubric_v3_improved`)

- **Generated (UTC):** `2026-12-12 18:16:56 UTC`
- **Previous Baseline:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`, 22 `official_definition` prototypes, `0` anchors).
- **New Candidate Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe` (`125` total provenance-tracked anchors, balanced cap `<= 8` empirical examples per criterion).

#### Summary of Design Changes

| Change ID | Affected Target | What Changed | Why (Evidence / Problem Fixed) | Supporting Dev Source IDs | CTSV Confirmation Needed? |
|---|---|---|---|---|---|
| CHG-01 | `groups.C1..C4` | Added crisp activity-grounded `group_semantic_summary` covering real Vietnamese post phrasing (seminar, workshop, hackathon, tình nguyện, quyên góp). | Rubric V2 Stage-1 missed 39/764 gold groups when titles omitted formal legal phrasing. | Cohort 1 & 2 Dev Pool | No (OPERATIONAL_CLARIFICATION) |
| CHG-02 | `criteria['3.9']`, `criteria['3.10']` | Removed institutional boilerplate substrings (`Trường ĐH KHTN`, `ĐHQG-HCM`) from primary semantic prototypes; added strict exclusion rules. | Experiment C showed `3.9` (43 FPs) & `3.10` (23 FPs) acted as E5 hub-magnets matching general university footers. | Experiment C + `res/drl2025.pdf` pp. 14-15 | Recommended for official examples (Q-012) |
| CHG-03 | `criteria['1.9']`, `criteria['3.5']` | Added explicit `semantic_description`, archetypes, and two-sided boundary/exclusion rules separating academic/career/company-visit events (`1.9`) from soft-skill/e-sports/club-life (`3.5`). | Largest confusion cluster in Cohort 1 & 2 Dev Pools; `rubric_v2` omitted terms `workshop/talkshow/seminar/tham quan công ty`. | Dev `1.9` (`UFAM_0047..0185`) & `3.5` (`UFAM_0364..0484`) | **Yes — Q-001 & Q-007 (POLICY_CONFIRMATION_REQUIRED)** |
| CHG-04 | `criteria['4.3']`, `criteria['4.5']` | Clarified boundary between direct volunteer labor (`4.3`) vs monetary/book/charity-workshop fundraising (`4.5`). | Fundraising workshops/campaigns overlap superficially in both descriptions and format tags. | Dev `4.3` (`UFAM_0673..0731`) & `4.5` (`UFAM_0758..0824`) | **Yes — Q-011** |
| CHG-05 | `criteria['1.6']`, `criteria['3.1']` | Added Hackathon/CTF/TOEIC-VSTEP operational archetypes to `1.6` and political/history/arts/sports boundary examples to `3.1`; flagged law quiz boundary with `4.6`. | Dev `1.6` includes mock TOEIC/VSTEP & Hackathons absent from PDF literal text; `3.1` includes legal quizzes (`Unlock the Rules`). | Dev `1.6` (`UFAM_0006..0038`) & `3.1` (`UFAM_0283..0298`) | **Yes — Q-005** |
| CHG-06 | `criteria['3.2']`, `criteria['3.3']`, `criteria['3.8']`, `criteria['3.12']`, `criteria['3.13']`, `criteria['1.5']`, `criteria['2.2']`, `criteria['2.3']`, `criteria['4.2']`, `criteria['4.6']` | Populated policy-grounded operational descriptions, insufficient-evidence guidance, and fold-safe Dev exemplars capped at `<= 8` per criterion. | Zero-sample/sparse criteria previously had minimal textual overlap with real announcements (`Thanh niên khỏe`, `Chủ nhật đỏ`, `AUN Summer Camp`). | `res/drl2025.pdf` + Dev Pool | Yes for `Q-008, Q-009, Q-012, Q-014` |
| CHG-07 | `criteria['3.6']`, `criteria['3.11']`, `criteria['6.4']` | Kept `event_matchable: null` (unchanged from V2); documented unresolved status explicitly without inventing inclusion rules. | Policy fidelity hard gate: PDF leaves matchability unresolved (`Q-002, Q-003, Q-004`). | `rubric_open_questions_v2.md` | **Yes — CTSV policy gate** |
| CHG-08 (v3.0->v3.1 Dev Error Refinement) | `criteria['3.3']`, anchor formatting | Filtered `3.3` empirical anchors to require explicit mobilization/cheering/ceremony cues (removing non-mobilization contest/scholarship titles) and removed noisy `format` tokens from anchor text. | Dev error analysis showed underlying `3.3` role rows (`Học bổng INTENSE`, `Sáng mãi tên người`, `Sing with FETEL`) caused `1.6 -> 3.3` and `3.1 -> 3.3` errors, while raw `format` injected unrelated words (`cắm trại`) into `3.1`. | Dev CV error analysis (`v3.0` OOF) | Reinforces Q-009 |

---

<a id="phan-6-kiem-dinh-va-dong-bang"></a>

## Phần 6. Báo cáo Kiểm định Cấu trúc, Nguồn gốc & Đóng băng (Rubric Validation)

> *Tài liệu nguồn: `rubric_validation_report.md`*

### Rubric Validation & Freeze Verification Report

- **Experiment ID:** `rubric_improvement_20261213`
- **Git Commit:** `3c8335c84fe9c0652538b3d1312bad4062bcf37c`
- **Random Seed:** `42`
- **Frozen Timestamp (UTC):** `2026-12-12T18:23:53.310257+00:00`
- **Frozen Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe`

---

#### 1. Purpose
This report documents the technical, schema, provenance, leakage-safety, and freeze-integrity validation of `rubric_improved.yaml`, `rubric_improved.json`, `anchor_bank_train_only.csv`, and all frozen configurations prior to the single untouched Locked Test evaluation.

---

#### 2. Structural & Policy-Schema Validation
Checked `rubric_improved.yaml` and `rubric_improved.json` against `outputs/rubric_rebuild_v2/rubric_v2.yaml`:

1. **Preserved 3×3 Query-Profile Matrix & Item Space:** All 51 rubric items remain in their exact canonical hierarchy across `C1–C6`.
2. **Event Matchability Invariance (`event_matchable`):**
   - `true`: `18` criteria (`1.5, 1.6, 1.9, 2.2, 2.3, 3.1, 3.2, 3.3, 3.5, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.3, 4.5, 4.6`).
   - `false`: `30` non-event items (grades, discipline, attendance, organizational offices, personal awards/prizes).
   - `null` (unresolved): `3` criteria (`3.6, 3.11, 6.4`), kept `null` rather than inventing matchability (`CHG-07`).
3. **Expired Normative Source Preservation:** `meta.source_validity` retains the warning that `QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` has **expired** (`accepted_for_mvp` only); zero point values, caps, or statutory eligibility conditions were fabricated or modified.
4. **Sanitization Validation:** Checked all `125` entries in `anchor_bank_train_only.csv` for explicit DRL criterion tags (`Mục 1.6`, `Điều 3.5`, `+5 ĐRL`, etc.) and raw noisy `format` tokens (`CHG-08`); count of leaked target codes in anchors = **`0`**.

---

#### 3. Anchor Provenance & Balance Validation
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

#### 4. Zero-Leakage Partition Validation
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

#### 5. Frozen Artifact Integrity Manifest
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

---

<a id="phan-7-so-sanh-mo-hinh"></a>

## Phần 7. Báo cáo So sánh Mô hình flat-kNN, 2-branch-kNN & Ma trận 3x3 (Model Comparison)

> *Tài liệu nguồn: `model_comparison_report.md`*

### Model Comparison & Evaluation Report (`flat-kNN` vs `2-branch-kNN`, `3×3` Matrix, and `F0–F3`)

- **Experiment ID:** `rubric_improvement_20261213`
- **Preserved Architecture:** `3×3` Query-Profile Matrix (`V1=title`, `V2=title_description`, `V3=title_description_format`), `flat-kNN (A0/A1)`, and `2-branch-kNN (E0 Hierarchical & E3A Flat Late Fusion)`.
- **Random Seed:** `42` | **Embedding Model:** `intfloat/multilingual-e5-small` (`384-d`)

---

#### 1. Experimental Design & Leakage Controls
We evaluate across **two cohorts** under strictly documented independence levels:
1. **Cohort 1 (Real Crawled Facebook Corpus with Full Descriptions & Sanitization):**
   - **Dev Pool (`N = 85`, `81` families, `9` observed criteria):** 5-fold `StratifiedGroupKFold` grouped by `event_family_id`. Primary comparison uses **F3_Sanitized** (`explicit_drl_leakage_flag` posts stripped of criterion codes & point strings: `6/85` in Dev, `3/19` in Locked Test).
   - **Untouched Locked Test (`N = 19`, `19` families, `6` criteria: `1.6:2, 1.9:8, 3.1:2, 3.5:5, 4.3:1, 4.5:1`):** Evaluated **once** after freeze. Zero family/URL/title overlap with Dev Pool or Anchor Bank.
2. **Cohort 2 (Official CTSV Title-Only Sample Corpus, 16 Observed Criteria):**
   - **Dev CV (`N = 746`, `685` families):** Eligible `event_matchable=true` rows after purging `20` Sample records overlapping Cohort 1 Locked Test families. Within each CV fold, Sample retrieval AND Rubric empirical anchors exclude the validation fold.
   - **Historical Holdout (`N = 134`, `126` families, `13` criteria):** Legacy test split from `2026-11-29`. Explicitly marked **`HISTORICALLY_OBSERVED_NOT_INDEPENDENT`** because it was inspected in historical Experiments A/B/C.

---

#### 2. Controlled Feature Ablation (`F0 -> F3`) & `3×3` Matrix Behavior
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

#### 3. Main Aggregate Model Comparisons

##### 3.1 Cohort 1 Dev CV (`N = 85`, `E13` Asymmetric + `F3` Rubric-Only)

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

##### 3.2 Cohort 2 Official Dev CV (`N = 746`, Title-Only) & Historical Holdout (`N = 134`)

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

##### 3.3 Cohort 1 Untouched Locked Test (`N = 19` Records / `19` Families — Evaluated Once)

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

#### 4. Paired Family-Clustered Statistical Comparisons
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

#### 5. Missing-Branch Policy, Calibration & Branch Contribution (Section 12)
1. **`reweight_available_branch` vs `zero_fill`:** Replacing `reweight_available_branch` with `zero_fill` is the **single highest-impact architectural fix** inside `2-branch-kNN`, reducing Cohort 2 Dev `3.9/3.10` FPs from `63–76` down to **`0–1`** and lifting `B1_Hier` from `56.17%` to `62.60%` (`C2 Dev`) and `52.99%` (`B0`) to `65.67%` (`C2 Holdout`).
2. **Branch Contribution Balance (`artifacts/dev_cv/branch_contribution_dev.csv` & `locked_test`):**
   - On Cohort 2 Dev (`N=746`), `B1_HierZF_V3` shows **`41` rescued by Rubric vs `28` broken by Rubric (`net +13`)**, reversing the historically harmful `-44` net destruction in `B0_V2`.
   - On Cohort 1 Locked Test (`N=19`), `E13_B1_HierZF_V3` rescued `1` Sample miss (`CRAWL_CSV_141_DB_145` `[3.5]`) while `B4_FlatZF_V3` broke `3` Sample wins without rescuing any (`0 vs 3`).
3. **Probability Calibration (`calibration_dev_results.csv` & `calibration_locked_test.csv`):** Raw cosine similarity is **uncalibrated** (`raw cosine ∈ [0.70, 0.90]` does not equal true probability). Nested logistic calibration trained on Dev Pool achieved low error in-domain (`C2 Dev B4`: **`ECE = 0.0407`**, **`Brier = 0.1839`**), **but deteriorated sharply on Cohort 1 Locked Test (`E13_B4`: `ECE = 0.3073`, `Brier = 0.2620` vs `A0 ECE = 0.1954`)**, showing overconfidence under distribution shift (`N=19`).
4. **Principal Error Modes:**
   - **`1.9` ↔ `3.5` mutual confusion:** Top Dev error across both cohorts (`36` mutual errors in `C2_B4`, `13` `3.5->1.9` errors in `C1_F3_B4`).
   - **Flat `min_max` amplification bug:** When `min_max` scales weak Rubric similarities `[0.76, 0.80]` to `1.0`, Flat Late Fusion (`B1_FlatZF` / `B4`) overrides strong `Sample` consensus (`0.89`) even when Rubric discrimination is weak (`E13` Locked Test `31.58–42.11%`).

---

<a id="phan-8-danh-gia-chat-luong-rubric"></a>

## Phần 8. Đánh giá Chất lượng Rubric & Scorecard 0–4 (Rubric Quality Assessment)

> *Tài liệu nguồn: `rubric_quality_assessment.md`*

### Rubric Quality Assessment (Mandatory Standalone Report)

- **Experiment ID:** `rubric_improvement_20261213`
- **Evaluated Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe` ([`rubric_improved.yaml`](rubric_improved.yaml))
- **Previous Baseline:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`)
- **Evaluator Disclosure:** Conducted by a **single technical evaluator**; no independent second human annotator or official CTSV reviewer was available during this run. All semantic judgments are therefore **provisional**.

---

#### 1. Quality Scorecard (0–4 Scale) & Hard-Gate Summary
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

#### 2. Dimension-by-Dimension Assessment

##### 2.1 Dimension A — Policy Fidelity & Semantic Correctness (Score: 2/4)
- Consistent with `res/drl2025.pdf` (`QĐ 1028/QĐ-KHTN-CTSV`), keeping its `expired` metadata status (`accepted_for_mvp`).
- Did **not** invent scoring units, caps, student-role eligibility, or statutory rules for unresolved items `3.6`, `3.11`, and `6.4` (all remain `event_matchable: null`).
- Properly separated **activity-to-criterion classification** (`event_matchable: true`) from **role/attendance/award verification** (`3` verified non-event crawled posts quarantined in `artifacts/non_event_matchable_evidence.csv`).
- **Hard-gate limitation:** Because current post-2020 HCMUS DRL regulations are not in the workspace and CTSV has not adjudicated `Q-001` (`3.5` scope expansion to club games/AI talkshows), full statutory compliance **cannot yet be verified**.

##### 2.2 Dimension B — Semantic Clarity & Discriminative Boundaries (Score: 3/4)
- **Concrete two-sided boundary clarification examples:**
  1. **`1.9` vs `3.5` (Top error pair):** `1.9` requires academic curriculum/research/faculty career focus (*Seminar Bộ môn Công nghệ Tri thức* `CRAWL_CSV_031_DB_031`; *Sinh viên ứng dụng tiếng Anh trong học tập* `CRAWL_CSV_027_DB_027`), whereas `3.5` covers extracurricular club life, cultural quizzes, and general e-sports/soft-skill events (*Workshop Decode the Silence* `CRAWL_CSV_120_DB_123`; *Southeast Asian Culture Quiz* `CRAWL_CSV_142_DB_146`). Yet generic tech/soft-skill talkshows (*Talkshow Trí tuệ nhân tạo hướng đến...* `CRAWL_CSV_156_DB_158` in Locked Test) remain genuinely ambiguous without CTSV policy clarification (`Q-001/Q-007`).
  2. **`4.3` vs `4.5`:** `4.3` captures direct voluntary labor/social care (*Vượt nắng* `CRAWL_CSV_177_DB_179`; *Bữa cơm yêu thương* `CRAWL_CSV_185_DB_186`), while `4.5` captures financial/in-kind fundraising even in workshop format (*Workshop Gây Quỹ Clay Your Dreams* `CRAWL_CSV_203_DB_201`; *Quyên góp Tủ sách yêu thương* `CRAWL_CSV_204_DB_202`).
  3. **`1.6` vs `3.1`:** `1.6` encompasses academic/STEM/foreign-language contests including mock TOEIC/VSTEP (`CRAWL_CSV_006_DB_006`) and Hackathons (`CRAWL_CSV_004_DB_004`), whereas `3.1` governs ideological, civic, historical, arts, and general-regulation quizzes (*Hồ Tùng Mậu* `CRAWL_CSV_097_DB_100`, *HCMUS Unlock the Rules* `CRAWL_CSV_103_DB_106`).
  4. **`3.9` / `3.10` Exclusion:** Stripping `Trường ĐH KHTN` / `ĐHQG-HCM` footer strings and adding exclusion rules completely eliminated false-positive magnetic attraction when `zero_fill` is enabled.

##### 2.3 Dimension C — Coverage Matrix (`criterion_coverage.csv`)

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

##### 2.4 Dimension D — Anchor Reliability & Provenance (Score: 3/4)
- Passed the **Anchor Provenance Hard Gate**: every single anchor has `anchor_id`, `source_record_id`, `source_event_family_id`, `identity_verification_status`, and `created_from_split`.
- Excluded `38 CONFLICTING_EVIDENCE`, `4 WEAK_FUZZY_MATCH`, and `61 UNVERIFIED_MATCH` rows prior to dataset splitting.
- Capped empirical anchors at `<= 8` per criterion and stripped explicit DRL point/code strings from all texts.

##### 2.5 Dimension E — Empirical Validity & Generalization (Score: 2/4)
- Passed the **Leakage-Free Hard Gate** (`0` overlap with Locked Test; nested Dev CV grouped by `event_family_id`).
- **Rubric Branch Standalone Improvement (`B3-V3 > B3-V2`):** Statistically significant in Cohort 1 Dev (`+24.71 pp`, `p = 0.000324`), Cohort 2 Dev (`+12.06 pp`, `p < 0.0005`), and Cohort 2 Holdout (`+13.43 pp`, `p = 0.0079`), and positive on untouched Cohort 1 Locked Test (`0%` → `26.32%`, `5/19` rescued vs `0` broken, `p = 0.0625`).
- **Complete `2-branch-kNN` Generalization Gap:** While `B1_HierZF_V3` and `B4_FlatZF_V3_a65` improved strongly on Dev CV and Cohort 2 Historical Holdout, on the untouched `N=19` Cohort 1 Locked Test `E13_B1_HierZF_V3` (`52.63%`, Top-3 `84.21%`, SelPrec `100% @ 21.05%`) and `E13_B4_FlatZF_V3` (`42.11%`) **did not outperform `E13_A0_flat_knn_V1` (`57.89%`) or `E13_B0_Hier_V2` (`57.89%`)**.

---

#### 3. Standalone Answer to Key Rubric Readiness Questions
- **Is the Rubric semantically better than `rubric_v2`?** **Yes.** Substantive semantic representation, boundary clarity, and zero-shot Rubric-only matching improved consistently across every cohort.
- **Which criteria are ready vs provisional vs unsupported?**
  - **Strongest operational support (limited research scope):** `1.6, 1.9, 3.5, 4.3, 4.5` (subject to CTSV confirmation of `Q-001` & `Q-011`).
  - **Provisional / High review dependency:** `2.3, 3.1, 3.2, 3.3, 3.8, 3.12`.
  - **Insufficient evidence (`<= 3` Dev families or `0` samples):** `1.5, 2.2, 3.9, 3.10, 3.13, 4.2, 4.6`.
  - **Statutorily blocked (`null` matchability):** `3.6, 3.11, 6.4`.
- **Mandatory Acceptance Decision:** **`D. Insufficient evidence — Cannot conclude yet`** (see [`rubric_acceptance_decision.md`](rubric_acceptance_decision.md)).

---

<a id="phan-9-quyet-dinh-nghiem-thu"></a>

## Phần 9. Quyết định Nghiệm thu Cuối cùng (Final Rubric Acceptance Decision)

> *Tài liệu nguồn: `rubric_acceptance_decision.md`*

### Final Rubric Acceptance Decision (Mandatory Section 11 Verdict)

- **Experiment ID:** `rubric_improvement_20261213`
- **Evaluated Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe`
- **Decision Date:** `2026-12-13`

---

#### 1. Overall Acceptance Decision
> **DECISION: `D. Insufficient evidence — Cannot conclude yet`**

This verdict is selected strictly per Section 11 decision rules because multiple decisive validation prerequisites remain unmet across statistical power, institutional policy currency, and real-event generalization:
1. The untouched real-event Locked Test contains only **`N = 19` records (`19` families)** across **`6/18` criteria** (`1` event = `5.26 pp`), leaving `12/18` event-matchable criteria completely unobserved and `14/18` below 2 independent families.
2. Current institutional DRL regulation is unavailable in the workspace (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` is expired), leaving the **Policy Fidelity Hard Gate incomplete** (`Q-001..Q-017` and `3.6/3.11/6.4` unresolved).
3. Paired differences on the untouched `N=19` Locked Test exhibit wide confidence intervals (e.g., `B3-V3 vs B3-V2`: `+26.32 pp`, 95% CI `[+10.53, +47.37]`, `p = 0.0625`; `E13_B4 vs E13_A0`: `-15.79 pp`, 95% CI `[-31.58, 0.00]`).
4. Strong development gains in `2-branch-kNN` (`+9.9` to `+15.3 pp`) did **not** transfer to Top-1 improvement over `A0 flat-kNN` (`57.89%`) or `B0_Hier_V2` (`57.89%`) on the untouched `N=19` real-event Locked Test.
5. Semantic evaluation was conducted by a single evaluator without dual human or CTSV review.

---

#### 2. Two Independent Judgments (Section 11.1)

##### Judgment 1 — Is the Rubric itself sufficiently good?
**Finding: Substantively improved over `rubric_v2`, conditionally informative for research, but NOT yet validated for autonomous policy use.**
- *What improved:* Adding 125 balanced provenance-tracked anchors, removing `3.9/3.10` boilerplate hubs, purging `3.3` noise (`CHG-08`), and codifying two-sided boundaries lifted standalone Rubric matching (`B3-V3` vs `B3-V2`) across every cohort (`+24.71 pp` C1 Dev, `+26.32 pp` C1 Locked Test, `+12.06 pp` C2 Dev, `+13.43 pp` C2 Holdout).
- *What blocks full validation:* Expired normative baseline (`QĐ 1028/2020`), unresolved policy scope questions (`Q-001..Q-017`), sparse empirical coverage for `7` criteria (`<= 3` Dev families or `0` samples), and single-evaluator assessment.

##### Judgment 2 — Does the improved Rubric make the complete model (`2-branch-kNN`) better?
**Finding: Improves `2-branch-kNN` significantly on large title-only cohorts and C1 Dev when paired with `zero_fill`, but fails to outperform `flat-kNN (A0)` or `B0_Hier_V2` on the untouched `N=19` full-post Locked Test.**
- On **Cohort 2 Dev (`N=746`)** and **Cohort 2 Historical Holdout (`N=134`)**: `B1_HierZF_V3` beats `B0_Hier_V2` (`53.49% -> 62.60%` Dev; `52.99% -> 65.67%` Holdout, `p = 0.0095`) with net positive Rubric rescue (`+13` on C2 Dev) and `0` `3.9/3.10` false positives; `B4_flatZF_V3_a65` reaches `63.40%` Dev / `67.91%` Holdout (nearly matching `A0` while boosting Macro-F1).
- On **Cohort 1 Dev (`N=85`, `E13`)**: `E13_B1_FlatZF_V3` reaches `70.59%` vs `E13_B0_FlatZF_V2` `55.29%` (`+15.29 pp`, `p = 0.00235`) and `E13_A0` `63.53%`.
- On **Cohort 1 Untouched Locked Test (`N=19`)**: `E13_B1_HierZF_V3` achieves higher Top-3 (`84.21%`) and `100%` selective precision (`4/4 @ 21.05%` cov), **but Top-1 (`52.63%`, `10/19`) trails `E13_A0` (`57.89%`, `11/19`) and `E13_B0_Hier_V2` (`57.89%`, `11/19`)**, while uncalibrated `min_max` flat fusion (`B1_FlatZF` `31.58%`, `B4` `42.11%`) hurts Sample accuracy (`ECE = 0.3073`).

---

#### 3. Summary of Required 10 Evidence Points (Section 11.2)
1. **Overall Decision:** `D. Insufficient evidence — Cannot conclude yet`.
2. **Dimension Quality Scores:** Policy fidelity `2/4` (Hard Gate incomplete), Semantic clarity `3/4`, Coverage `2/4`, Anchor reliability `3/4` (Hard Gate passed), Empirical validity `2/4`.
3. **Key Supporting Evidence:** [`rubric_quality_scorecard.csv`](rubric_quality_scorecard.csv), [`artifacts/dev_cv/aggregate_metrics_dev.csv`](artifacts/dev_cv/aggregate_metrics_dev.csv), [`artifacts/locked_test/aggregate_metrics_locked_test.csv`](artifacts/locked_test/aggregate_metrics_locked_test.csv).
4. **Best-Supported Criteria (Research Use Only w/ Review Guard):** `1.6, 1.9, 3.5, 4.3, 4.5`.
5. **Unreliable / Insufficiently Supported Criteria:** `1.5, 2.2, 2.3, 3.1, 3.2, 3.3, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.6`, plus `null` items `3.6, 3.11, 6.4`.
6. **Remaining Policy Uncertainties:** Current replacement regulation for `QĐ 1028/2020`, `3.6/3.11/6.4` matchability, `1.9 vs 3.5` talkshow boundary (`Q-001/Q-007`), `4.3 vs 4.5` (`Q-011`), `3.3` mobilization scope (`Q-009`), `1.6 vs 3.1` law/social quizzes (`Q-005`).
7. **Data-Quality Limitations:** `166/199` CSV-vs-DB `event_id` mismatches, `2` exact-URL category conflicts, `103` suspicious/unverified crawled rows excluded leaving only `104` eligible full-post rows (`19` in Locked Test), and title-only `sample_embeddings.npy` mismatch against full posts (`-11.76 pp` on `A0` when queried with `V3`).
8. **Model Performance Evidence:** Significant `B3` Rubric gains in all cohorts, architectural fix `zero_fill` removing `63–76` FPs, asymmetric `E13` outperforming symmetric `E33` on `Sample` retrieval, but `N=19` Locked Test Top-1 regression under `min_max` flat fusion.
9. **Generalization Verdict:** Standalone semantic improvements in Rubric descriptions/anchors generalize positively to unseen full-post activities (`0% -> 26.32%`), **whereas complete `2-branch-kNN` fusion gains over `flat-kNN` are NOT yet generalized on untouched real-event posts**.
10. **Conditions Required Before Full Acceptance (`Option A` or `B`):**
    - Replace `QĐ 1028/2020` with current HCMUS CTSV regulation and obtain dual CTSV sign-off on `Q-001..Q-017`.
    - Expand verified full-post Locked Test corpus to **`>= 5` independent families per criterion** (target `>= 100` untouched test families across `15–18` criteria).
    - Replace raw `min_max` flat branch normalization (`B4`) with confidence-gated fusion or preserve `zero_fill` hierarchical margin gating (`B1_HierZF`) alongside length-matched Sample indexing.

---
