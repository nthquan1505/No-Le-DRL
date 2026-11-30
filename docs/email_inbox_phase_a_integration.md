# Email Ingestion Server Integration — Phase A Summary

**Branch:** `temp_extractor`  
**Scope:** Backend API & `ExtractionPipeline` wiring (`email_ingestion` $\rightarrow$ FastAPI $\rightarrow$ `drl_database.db`), without browser JS changes (Phase B).

---

## 1. Goal & Architecture Shift

Previously, email submissions sent to the FastAPI server (`server.py`) hit admin-only routes in `src/backend/event_controller.py`, which called the legacy monolithic `events/extractor.py` (`ingest_email_message`) and wrote to `webapp.db` one email at a time — bypassing the rebuilt `src/utility/extraction/` package and `drl_database.db`.

Phase A replaces that path with a dedicated inbox controller and pure-Python service layer:

```text
  Client (`email_ingestion/run_ingestion.py` or future Phase B browser JS)
     │
     ├── 1. GET  /api/inbox/filter-config   ──▶ inbox_service.get_public_filter_config()
     │                                          (serves email_ingestion/filter_config.json without secrets)
     ├── 2. POST /api/inbox/check           ──▶ inbox_service.check_known_email_hashes()
     │                                          (pre-flight SHA-256 check against data/email_seen_hashes.json)
     └── 3. POST /api/inbox/batch           ──▶ inbox_service.ingest_email_batch_to_drl()
            (or /api/inbox,                     ──▶ ExtractionPipeline.extract_items() [1 batched LLM pass]
             /api/events/ingest-email)          ──▶ drl_database.db (`events` + `notifications`)
                                                ──▶ records seen hashes + broadcasts WebSocket updates
```

### Key Problems Resolved
1. **Unified database & extractor:** Incoming emails now go through `ExtractionPipeline` (`prefilter` $\rightarrow$ `LLM/heuristic` $\rightarrow$ `geocoder` $\rightarrow$ `deduplicator`) and persist to `drl_database.db` (`category = NULL`, `min_credit = NULL` for downstream `CLF` / `CRD` / `RCM`).
2. **Single-batch LLM efficiency:** `/api/inbox/batch` converts the entire batch into `[RawIngestionItem.from_email(...)]` and calls `extract_items()` once instead of looping 1-by-1.
3. **Auth mismatch fixed:** `X-Ingest-Token` (sent by `run_ingestion.py`) and student `rss_user_session` cookies are now accepted alongside admin credentials.
4. **Protocol completeness:** Added `/api/inbox/filter-config` and `/api/inbox/check`, preserved `content_hash` and `source` in Pydantic schemas, mapped `media_urls` $\rightarrow$ `images_url`, and allowed `/api/events/ingest-email` to accept both single and batch (`{"emails": [...]}`) payloads.

---

## 2. Authentication & Security (`require_inbox_caller`)

Defined in `src/model/session_model.py` and applied to all routes in `src/backend/inbox_controller.py`:

| Priority | Credential Accepted | Resolved Caller Context |
| :---: | :--- | :--- |
| 1 | `rss_user_session` cookie (logged-in student) | `{"role": "user", "client_id": str(user.user_id), "username": user.username}` (overrides payload `client_id` server-side) |
| 2 | `X-Ingest-Token` header matching `os.environ["INGEST_API_KEY"]` (constant-time `hmac.compare_digest`) | `{"role": "ingest_client", "client_id": None}` |
| 3 | `rss_admin_session` cookie or `X-Admin-Token` header | `{"role": "admin", "client_id": None}` |
| — | None / invalid | `401 Unauthorized` |

- `GET /api/inbox/filter-config` explicitly strips local-only keys (`ingest_api_key`, `ingest_endpoint`, `client_id`, `auto_sync_config`) before returning JSON.
- `GET /api/inbox` remains admin-only inside `src/backend/event_controller.py`.

---

## 3. Endpoint & Schema Reference

| Method & Route | Request Schema / Params | Behavior |
| :--- | :--- | :--- |
| `GET /api/inbox/filter-config` | Query `?client_version=<int>` | Returns `{"up_to_date": true, "version": N}` if client is current; otherwise returns sanitized `filter_config.json` with `"up_to_date": false`. |
| `POST /api/inbox/check` | `InboxHashCheckRequest` (`{"hashes": [...]}`) | Returns `{"known": [...], "total_checked": N}` from `data/email_seen_hashes.json`. |
| `POST /api/inbox/batch` | `BatchEmailIngestRequest` (`{"emails": [...]}`) | Runs one batched `ExtractionPipeline.extract_items()` pass into `drl_database.db`, records seen hashes, broadcasts `inbox_updated` / `event_updated`, returns counts (`processed`, `created`, `updated`, `cancelled`, `duplicates`, `ignored`, `skipped_seen`, `errors`) and per-item `results`. |
| `POST /api/inbox`<br>`POST /api/events/ingest-email` | `Union[BatchEmailIngestRequest, EmailIngestRequest]` | Accepts either a single email object (returns the single item result) or a batch fallback payload (`{"emails": [...]}`). |

**Updated `EmailIngestRequest` fields (`src/model/schemas.py`):**
`client_id`, `message_id`, `content_hash` *(new)*, `source` *(new)*, `subject`, `sender`, `received_at`, `content`, `media_urls`.

---

## 4. Files Created & Modified

| File | Action | Purpose |
| :--- | :---: | :--- |
| `src/utility/extraction/inbox_service.py` | Created | Pure-Python service (no FastAPI/SQLAlchemy deps): token check, public filter-config, atomic seen-hash store (`data/email_seen_hashes.json`, capped at 10,000), and batched `ingest_email_batch_to_drl()`. |
| `src/backend/inbox_controller.py` | Created | Thin FastAPI `APIRouter` exposing `/api/inbox/filter-config`, `/api/inbox/check`, `/api/inbox/batch`, `/api/inbox`, `/api/events/ingest-email`. |
| `tests/test_inbox_integration.py` | Created | Integration test suite covering secret stripping, token check, Pydantic compatibility with `run_ingestion.to_server_schema()`, end-to-end `check -> batch -> drl_database.db -> update -> notifications`, and optional FastAPI `TestClient` tests. |
| `src/model/schemas.py` | Modified | Added `content_hash`, `source` to `EmailIngestRequest`; added `InboxHashCheckRequest`. |
| `src/model/session_model.py` | Modified | Added `verify_ingest_token_value()` and `require_inbox_caller()`. |
| `src/model/__init__.py` | Modified | Exported `InboxHashCheckRequest`, `require_inbox_caller`, `verify_ingest_token_value`. |
| `src/utility/extraction/__init__.py` | Modified | Exported `inbox_service` helpers. |
| `src/backend/event_controller.py` | Modified | Removed legacy POST `/api/inbox`, `/api/events/ingest-email`, `/api/inbox/batch` handlers and unused `ingest_email_message` import. |
| `src/backend/__init__.py` | Modified | Exported `inbox_router`. |
| `server.py` | Modified | Mounted `app.include_router(inbox_router)`. |
| `.env.example` | Modified | Documented `INGEST_API_KEY=`. |
| `.gitignore` | Modified | Ignored runtime hash cache `data/email_seen_hashes.json`. |

---

## 5. Verification & Runtime Setup

### Observed Checks
- **Bytecode compilation (`python3 -m py_compile`):** Passed (`0` errors) across all 10 modified/created Python files.
- **Unit & Integration Tests (`python3 -m unittest tests/test_extraction.py tests/test_inbox_integration.py -v`):** **15 tests ran in `0.076s` — 14 passed, 1 skipped (`OK`)**:
  - `tests/test_extraction.py`: `10/10` passed.
  - `TestInboxServiceAndEmailIngestionContract`: `4/4` passed.
  - `TestFastAPIInboxRoutes`: skipped locally because `fastapi` is not installed in the system Python environment (will run automatically in the server virtualenv where `requirements.txt` is installed).
- **Email Sanity Suite (`python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py`):** **41 PASS / 0 FAIL** (`3.7 ms`).

### Environment Notes
- Set `INGEST_API_KEY=<shared-secret>` in `.env` on the server (and match `ingest_api_key` in local `email_ingestion/filter_config.json`) when using the Python CLI `email_ingestion/run_ingestion.py --send`.
- Browser clients logged into `/client` authenticate automatically via `rss_user_session` without needing `INGEST_API_KEY`.

---

## 6. Next Step — Phase B (Browser JS Consent Client)

With Phase A in place, Phase B can be layered directly on `/client` (`src/frontend/client.html`) with zero backend API changes:
1. Serve a client-side JS module (`src/frontend/static/email_sync.js`) triggered by an explicit **"Sync My Inbox (Outlook / Gmail)"** consent button.
2. Fetch `GET /api/inbox/filter-config`, run OAuth PKCE in-browser (MSAL.js SPA for Outlook / GIS for Gmail), apply the 4-step privacy & footer-stripped filter + optional in-browser QR decode, and upload unseen event emails via `POST /api/inbox/check` $\rightarrow$ `POST /api/inbox/batch`.
3. Validate the JS filter against the same shared `evaluation/email_ingestion_sanity/fixtures.json` via a small Node runner.
