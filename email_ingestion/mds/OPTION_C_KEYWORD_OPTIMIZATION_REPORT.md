# Option C Implementation Report: Empirical Keyword & Privacy Gate Optimization

This report documents the **Option C** upgrade implemented across `email_ingestion/` and `scrape_server/` to ground `filter_config.json` and the local privacy/relevance gate in empirical data while preserving strict client-side privacy boundaries.

---

## 1. What Has Been Done

### A. 4-Step Privacy & Empirical Relevance Gate ([`email_ingestion/privacy_filter.py`](../privacy_filter.py))
* **Separated Hard Privacy Exclusions vs. Non-Event Disqualifiers in [`passes_privacy_and_keyword_gate()`](../privacy_filter.py#L156-L199):**
  * **Stage 1 (`is_sender_allowed`):** Matches sender email/domain against `allowed_senders`.
  * **Stage 2a — Hard Privacy Exclusion (*Never Overridden*):** Checks `excluded_keywords`. Any hit (e.g., `otp`, `mật khẩu`, `đóng học phí`, `bảng điểm cá nhân`) immediately drops the email as `excluded_private_keyword:<word>`, even if registration links are present.
  * **Stage 2b — Empirical Non-Event Disqualifier (*With Active-Registration Override*):** Checks `non_event_keywords` (`BASELINE_NON_EVENT_KEYWORDS`: recaps, congratulations, honor rolls, internal committee congresses, dorm/graduation notices). Drops the email as `excluded_non_event_signal:<word>` **unless** an explicit active registration CTA from `active_registration_cues` (`BASELINE_ACTIVE_REGISTRATION_CUES`, e.g., `mở đơn`, `link đăng ký`, `forms.gle`) is also present.
  * **Stage 3 — Positive Event/ĐRL Match:** Requires at least one match from `keywords`.
* **Refined Tuition Exclusion (`BASELINE_EXCLUDED_KEYWORDS`, [L264-L281](../privacy_filter.py#L264-L281)):** Replaced bare `"học phí"` with tuition-billing phrases (`"đóng học phí"`, `"nợ học phí"`, `"thanh toán học phí"`, `"tiền học phí"`, `"thông báo học phí"`, `"học phí học kỳ"`, `"miễn giảm học phí"`) so personal tuition bills remain blocked while event announcements offering tuition scholarships/vouchers (such as Dataset Event #1) are not killed.
* **Order-Preserving Remote Sync (`_merge_ordered_unique()` in [`sync_filter_config_from_server()`](../privacy_filter.py#L314-L407)):**
  * Replaced `sorted(set(...))` with `_merge_ordered_unique()` so `keywords` keeps its priority ordering after remote config sync.
  * **Why this matters:** [`build_graph_search_query()`](../outlook/outlook.py#L61) sends only `keywords[:12]` to Microsoft Graph `$search`. Alphabetical sorting previously pushed low-frequency terms into the top 12; preserving order guarantees Outlook searches using the 12 highest-coverage, highest-purity empirical phrases.
  * Added safe merging for `non_event_keywords` (union with `user_excluded_non_event_keywords`) and `active_registration_cues`.

### B. Data-Backed Config (`version: 2`) & Admin Sync Parity
* **[`email_ingestion/filter_config.json`](../filter_config.json)** & **[`scrape_server/feeds/config/filter_config.json`](../../scrape_server/feeds/config/filter_config.json):**
  * Bumped `"version": 2`.
  * Replaced low-purity / noisy positive keywords (`rèn luyện` bare at `74.1%` purity, `học thuật` at `69.2%`, `cổ vũ` at `50.0%`) with **35 empirical high-purity phrases** (`89.5%–100%` event purity), placing the 12 highest-coverage phrases first for Outlook.
  * Added `non_event_keywords` (15 empirical `75%–100%` non-event phrases) and `active_registration_cues` (8 CTA override cues).
* **[`scrape_server/admin.py`](../../scrape_server/admin.py#L596-L640):** Updated `UpdateFilterConfigRequest` and `admin_update_filter_config()` (`PUT /api/admin/filter-config`) to accept optional `non_event_keywords` and `active_registration_cues` updates.

---

## 2. Why & Using What Data

1. **Empirical Corpus ([`email_ingestion/data/post_word_frequency_v4.csv`](../data/post_word_frequency_v4.csv)):**
   * Contains **37,061 n-grams** (1- to 4-grams) extracted from **150 labeled university posts** (**108 Events** and **42 Non-Events**), measuring exact `doc_count`, `event_pct`, and `non_event_pct` per phrase.
   * Baseline `filter_config.json` (v1, 15 hand-picked positive keywords) only caught `81 / 108` Events (`75.0%` Recall) while leaking `13 / 42` Non-Events (`86.2%` Precision) and accidentally killing Event #1 via bare `"học phí"`.
2. **Alignment with `scrape_server` (`events/extractor.py`):**
   * Replicated `scrape_server`'s empirical principle (`NON_EVENT_SIGNAL_RE` + `ACTIVE_REGISTRATION_OVERRIDE_RE`) locally inside `email_ingestion` while keeping **hard privacy rules strictly non-overridable**.
   * Note: `non_event_keywords` are evaluated **locally in Stage 2b** rather than injected as server-side `NOT` clauses into Gmail/Outlook queries, because provider search engines cannot express conditional active-CTA overrides.

---

## 3. What It Improves Overall (150-Post Corpus Benchmark)

Evaluated directly against [`email_ingestion/data/post_word_frequency_v4.csv`](../data/post_word_frequency_v4.csv) using the updated [`email_ingestion/filter_config.json`](../filter_config.json):

| Configuration Evaluated | True Positives (`Events / 108`) | Recall | False Positives (`Non-Events / 42`) | Precision | F1-Score |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Before: v1 `filter_config.json`** (15 pos, 10 neg) | `81 / 108` *(missed 27)* | `75.0%` | `13 / 42` | `86.2%` | `80.2%` |
| **After: Option C — Full List** (Gmail + Stage 3) | **`107 / 108`** *(missed 1)* | **`99.1%`** *(+24.1%)* | **`5 / 42`** *(blocked 88.1%)* | **`95.5%`** *(+9.3%)* | **`97.3%`** *(+17.1%)* |
| **After: Option C — Outlook Top-12 Slice** (`keywords[:12]`) | **`105 / 108`** | **`97.2%`** | **`4 / 42`** | **`96.3%`** | **`96.8%`** |

### Operational Impact
* **+24.1% Event Recall:** Recovers 26 real events previously dropped silently on the client before server submission (only Event `#140` lacks the listed phrases).
* **61.5% Reduction in Non-Event Leaks (`13 -> 5`):** Stops recaps, congratulation posts, and routine graduation/dorm notices locally on the client, avoiding unnecessary `POST /api/inbox/check`, `POST /api/inbox/batch`, and server-side Gemini LLM calls.
* **No Regression on Privacy Protection:** All 16 hard privacy terms (`otp`, `mật khẩu`, tuition bills, grades, academic warnings) remain un-overridable in Stage 2a and enforced via `BASELINE_EXCLUDED_KEYWORDS` during remote sync.

---

## 4. Verification Summary

Verified after all edits using `/Users/son/Documents/PythonAPI/.venv/bin/python3`:
* **Unit & Gate Tests:** Verified hard privacy non-override (`otp` with `forms.gle` still blocked), tuition bill blocking vs. tuition-voucher event passing, Stage 2b recap/congratulation blocking, Stage 2b active-registration CTA override passing, order-preserving `sync_filter_config_from_server()`, and Outlook top-12 KQL query slice (`ALL_OPTION_C_TESTS_PASSED`).
* **Compile Check:** `py_compile` passed on `email_ingestion/privacy_filter.py` and `scrape_server/admin.py` (`PY_COMPILE_OK`).
* **Corpus Benchmark:** Confirmed `TP=107/108, FP=5/42` (Full) and `TP=105/108, FP=4/42` (Outlook Top-12) directly against `email_ingestion/data/post_word_frequency_v4.csv`.
