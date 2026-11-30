# `[EXT]` & `email_ingestion` Reliability Proof Pack

**Branch:** `temp_extractor` (merged with `origin/frontend_demo`, `b171c35`)  
**Scope:** End-to-end regex/rule proof, `email_ingestion` privacy & Gmail sync completion, `drl_database.db` hygiene cleanup, and LLM vs. offline baseline evaluation protocol.

---

## 1. Deterministic Verification Results (Executed & Passing)

| Suite / Benchmark | Runtime | Result | What It Proves |
| :--- | :---: | :---: | :--- |
| **`evaluation/regex_sanity/eval_regex_sanity.py`** | `5.2 ms` | **45 / 45 PASS** | `1_prefilter` (`13/13`), `2_geocoder` (`12/12`), `3_heuristics` (`10/10`), `4_deduplicator` (`3/3`), `5_db_audit` (`7/7` on all `116` rows of `drl_database.db`). |
| **`evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py`** | `~4 ms` | **41 / 41 PASS** | `1_sender_allowlist` (`7/7`), `2_privacy_and_keyword_gate` (`13/13` — OTP/tuition/grades never overridden, NFD Vietnamese, footer trap, honor-roll awards), `3_html_media_and_links` (`8/8`), `4_content_hash_and_date` (`5/5`), `5_provider_query_builders` (`4/4`), `6_filter_config_audit` (`4/4`). |
| **`evaluation/extraction_bench/eval_extraction_bench.py --smoke --mode prefilter_only`** | `3.0 ms` | **P=100%, R=100%, F1=100%, FPR=0.0%** (`87.5%` 4-class) | Stage-1 pre-filter alone rejects 100% of adversarial noise traps (`TP=5, FP=0, FN=0, TN=3`) with 0 LLM calls. |
| **`evaluation/extraction_bench/eval_extraction_bench.py --smoke --mode heuristic`** | `7.7 ms` | **P=100%, R=100%, F1=100%, FPR=0.0%, 4-Class=100.0% (8/8)** | Full `ExtractionPipeline` (`prefilter` $\rightarrow$ `heuristics` $\rightarrow$ `geocoder` $\rightarrow$ `deduplicator` $\rightarrow$ SQLite) hits 100% classification accuracy and 0 code anomalies (`cs1_misgeocoded_to_cs2=0`, `false_AI_topic=0`, `reg_start_datetime=100%`). |
| **`evaluation/dedup_bench/eval_dedup_bench.py --smoke`** | `6.4 ms` | **8 / 8 PASS (100.0%)** | Sequential `created` $\rightarrow$ `duplicate` (same URL + cross-channel email) $\rightarrow$ `updated` $\rightarrow$ `cancelled` + subscriber `notifications` + non-collision of `SỐ [10]` vs `SỐ [12]`. |
| **`tests/test_inbox_integration.py`** (`TestInboxServiceAndEmailIngestionContract`) | `<0.1s` | **5 / 5 PASS** (`1` FastAPI `TestClient` class skipped offline) | Secret-stripped `/api/inbox/filter-config`, constant-time `X-Ingest-Token`, Pydantic wire schema parity, hash-first pre-flight check + `EXT` update/notifications in `drl_database.db`, and mock Gmail REST sync filtering OTP/external mail in-memory. |
| **`scripts/sanitize_drl_db.py --apply`** | `<0.1s` | **54 / 116 events cleaned** | Fixed `13` CS1-as-CS2 coords, removed `13` false `"AI"` tags, clamped `6` out-of-vocab tags, stripped `19` raw URLs from `keywords`, and cleared `13` inverted `reg_end > event_start` timestamps (`5_db_audit` $\rightarrow$ **7/7 PASS**). |

*(Environment note: On system Python 3.14 without `requirements.txt` installed, FastAPI/pandas-dependent tests — `TestFastAPIInboxRoutes`, `test_extractor_signals_classifier_to_query_db_on_completion`, and `test_workflow_signals_and_db_user` — could not import `fastapi`/`pandas` locally and must be run inside the server virtualenv.)*

---

## 2. Completed `email_ingestion` Architecture (Option A + CLI)

1. **Web Client 1-Click Gmail Sync (`/client`):**
   - `src/frontend/client.html` & `client.js`: Added **Kết nối Gmail (Đồng bộ ĐRL)** (`/auth/google?connect=true&gmail=true`) and **Đồng bộ Email từ Gmail** (`syncGmailEvents()` $\rightarrow$ `POST /api/client/sync-gmail`).
   - `src/backend/google_web.py`: Reuses existing Google OAuth web session flow with opt-in `gmail.readonly` consent (`GET /api/client/gmail-status`, `POST /api/client/sync-gmail`).
   - `src/extraction/inbox_service.py`: `sync_gmail_via_access_token()` fetches Gmail via REST using the session token, enforces `passes_privacy_and_keyword_gate()` in-memory (OTP/tuition/grade emails never touch disk/DB), checks `email_seen_hashes.json`, and persists unseen events via `ExtractionPipeline.extract_items()` (triggering `EXT -> CLF -> CRD` via `src/signals.py`).
2. **Outlook / Standalone CLI Shipper (`email_ingestion/run_ingestion.py`):**
   - Connects directly to `GET /api/inbox/filter-config`, `POST /api/inbox/check`, and `POST /api/inbox/batch` via `X-Ingest-Token` (`INGEST_API_KEY`).

---

## 3. Running the Frozen Dataset & Live LLM Ablation (On Deployment Server / With `.env`)

Once `GEMINI_API_KEY` (or `GROQ_API_KEY`) and frozen datasets (`dev_001_100.json`, `dedup_101_150.json`, `test_151_250.json`) are placed in `evaluation/datasets/`, run this 4-command ablation to quantify **Pre-filter vs. Offline Heuristic vs. Live LLM** on unseen held-out posts:

```bash
# 1. Server virtualenv full unit + FastAPI + signal integration tests
python3 -m unittest tests/test_extraction.py tests/test_inbox_integration.py tests/test_workflow_signals_and_db_user.py tests/test_google_web.py -v

# 2. 3-mode comparison on frozen test_151_250.json (Prefilter -> Heuristic -> LLM)
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode prefilter_only
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode heuristic
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode llm

# 3. Sequential lifecycle deduplication benchmark (101..150)
python3 evaluation/dedup_bench/eval_dedup_bench.py --input evaluation/datasets/dedup_101_150.json
```

Compare the three `extraction_bench/REPORT.md` runs across **Binary P/R/F1/FPR**, **4-Class Accuracy**, **Field Completeness**, and **`missing_vi_diacritics_in_desc` / `rubric_code_leak_in_desc`**, and inspect `evaluation/extraction_bench/results.csv` in Excel/Google Sheets for qualitative description quality.
