# Daily Engineering Changelog — 2026-12-09

Branch: `temp_extractor`  
Commits covered: `59b7b96` → `e1cc271` → `98c3f51`

---

## 1. Sync & Merge with `origin/temp_ING_EXT_CLF_RCM_SCH_NTF_PRG_CRD_DSH`
- Merged upstream progress into `temp_extractor` (`59b7b96`, `e1cc271`), integrating:
  - Tuned Gemini extraction routing (`5dfaad8`)
  - Web resource optimizations, followed fanpages card, and interested/registered feeds (`8d90bd8`)
  - Updated `docs/SYSTEM_ARCHITECTURE.md` and `docs/EXISTING_PROBLEMS.md` (`0233cd9`)

---

## 2. Mandatory DRL & Negative Penalty System (`6cb53cc`, `2f8cc18`)

### Ingestion & Extraction (`6cb53cc`)
- **Prompts & Schema (`src/extraction/prompts.py`, `src/extraction/contracts.py`)**:
  - Added `is_mandatory` (`BOOLEAN`) and `penalty_credit` (`INTEGER`, nullable) to `ExtractedEventDraft`, `to_event_db_payload`, and `GEMINI_ITEM_SCHEMA`.
- **Heuristics & Deduplication (`src/extraction/heuristics.py`, `src/extraction/deduplicator.py`)**:
  - Added `extract_mandatory_penalty_signal` with `NEGATED_PENALTY_SPAN_RE`, `EXPLICIT_PENALTY_POINTS_RE`, `SHCD_MANDATORY_RE` (`-20`), `COURSE_EVAL_MANDATORY_RE` (`-5`), and `GENERIC_MANDATORY_FORM_RE`.
  - Updated `persist_extracted_draft` to promote `is_mandatory` and synchronize `penalty_credit`.

### Database, CRD, PRG, Controllers & UI (`2f8cc18`)
- **Database (`database/drl_db_manager.py`, `database/models.py`)**:
  - Added `events.is_mandatory`, `events.penalty_credit <= 0`, `event_subscription.penalty_credit <= 0`, `users.penalty_points <= 0`, and `users.manual_penalty <= 0` across SQLite and PostgreSQL schemas/migrations.
- **Credit & Progress (`src/credit_calculation/credit_calculator.py`, `src/progress_tracking/tracker.py`)**:
  - Added `sync_user_penalty_points` and `apply_subscription_penalty_for_status` so `missed` subscriptions deduct `events.penalty_credit` and recompute `users.penalty_points = event_penalty + manual_penalty`, while flipping back to `done`/`registered` clears the event penalty.
  - Surfaced mandatory/penalty indicators on pre-deadline warnings and post-event confirmation prompts.
- **API & UI (`src/backend/client_controller.py`, `src/backend/admin_controller.py`, `src/frontend/client.js`, `src/frontend/client.css`)**:
  - Exposed `penalty_points`, `event_penalty`, `manual_penalty`, and net `total_score` in the client dashboard; added `manual_penalty` (`-100..0`) validation in `PATCH /api/client/profile`.
  - Added `is_mandatory` / `penalty_credit` overrides to `PATCH /api/admin/events/{event_id}`.
  - Added `.badge-mandatory` (`Bắt buộc · Trừ X ĐRL nếu bỏ lỡ`), `Đã trừ Xđ` badge on missed events, and overview score gauge / manual penalty input.

---

## 3. Hybrid School & Faculty Eligibility Filter (`98c3f51`)

### Shared Canonical Vocabulary & Matching (`src/extraction/eligibility.py`)
- Created `src/extraction/eligibility.py` as the single source of truth for:
  - `ALLOWED_SCHOOLS` (`HCMUS`, `UIT`, `HCMUT`, `USSH`, `UEL`, `IU`, `UHS`, `AGU`, `VNU-HCM`) and `VNU_HCM_MEMBER_SCHOOLS`.
  - `ALLOWED_FACULTIES` (all 10 canonical HCMUS faculties matching `PREF_FACULTIES` in `src/frontend/client.js`).
  - `normalize_school_token`, `normalize_faculty_token`, `has_open_all_audience_cue`, `infer_eligibility_from_audience`, `assess_user_eligibility`, and `backfill_missing_eligibility`.
  - Conservative open-audience handling: open cues (e.g. `"sinh viên các trường ngoài"`, `"sinh viên quan tâm đến"`) keep `eligible_schools`/`eligible_faculties` empty; `"UIT"` university mentions do not cross-match HCMUS `"Khoa Công nghệ Thông tin"`.

### Extraction, Database, Adapter & P5 Recommender
- **Extraction (`src/extraction/prompts.py`, `contracts.py`, `heuristics.py`, `deduplicator.py`)**:
  - Added enum-constrained `eligible_schools` and `eligible_faculties` to `GEMINI_ITEM_SCHEMA`, `ExtractedEventDraft`, `sanitize_and_enrich_draft`, and union-merging in `persist_extracted_draft`.
- **Database (`database/drl_db_manager.py`, `database/models.py`)**:
  - Added `events.eligible_schools`, `events.eligible_faculties` (`TEXT NOT NULL DEFAULT '[]'`), and `users.faculty` (`TEXT`) to both SQLite and PostgreSQL schemas/migrations.
- **Adapter & P5 Filter (`src/schemas.py`, `src/db_event_adapter.py`, `src/recommendation/demo_profile.py`, `src/recommendation/filter.py`, `src/recommendation/pipeline.py`)**:
  - Added `TargetAudienceStructured.schools`, `UserProfile.school`, `DemoUserProfile.school`, and hydrated `school` + `faculty` in `_serialize_db_user_record`.
  - Updated `parse_target_audience_list` so cohort tokens (e.g. `K26`) no longer skip faculty extraction.
  - Updated P5 F4 `audience_mismatch` to normalize faculties (`CNTT`/`FIT` == `Khoa Công nghệ Thông tin`) and enforce school / `VNU-HCM` membership checks.

### Backend APIs & Client Discover UI
- **Client & Admin APIs (`src/backend/client_controller.py`, `src/backend/admin_controller.py`)**:
  - Annotated `_format_event_for_client` responses with `eligible_schools`, `eligible_faculties`, `eligibility_status`, `eligibility_reason`, and `is_audience_restricted`.
  - Added `eligible_only`, `faculty_filter`, and `school_filter` filtering on `POST /api/client/discover`.
  - Exposed `user.faculty` in dashboard payloads and `PATCH /api/client/profile` (supporting clearing `"" → None` and `400` on unknown faculties).
  - Updated `PATCH /api/admin/events/{event_id}` to validate and persist `eligible_schools` and `eligible_faculties` without clobbering `category`/`min_credit` on partial updates.
- **Frontend UI (`src/frontend/client.html`, `src/frontend/client.css`, `src/frontend/client.js`)**:
  - Added `#eligibleOnlyCheck` (`Chỉ hoạt động phù hợp đối tượng`) and `#discoverFacultySelect` (`Đối tượng theo khoa`) in the Discover sidebar.
  - Added `.badge-eligibility-scope` and `.badge-ineligible` (`Ngoài đối tượng · ...`) on Discover cards and audience notes in `openEventDetailModal`.
  - Synced `faculty` through Onboarding and Profile Settings modals.

---

## 4. Fix Elective SHCD-Credit False Positives & Local DB Verification (`98c3f51`)
- **Rule Fix (`src/extraction/heuristics.py`, `src/credit_calculation/credit_calculator.py`, `src/extraction/prompts.py`)**:
  - Added `SHCD_ELECTIVE_CREDIT_RE` so optional workshops/talkshows/summer schools offering elective SHCD specialty credit (e.g. `"tích lũy hoạt động chuyên đề B, đợt sinh hoạt công dân"`, `"xác nhận hoàn thành chuyên đề Sinh hoạt công dân"`) no longer trigger mandatory `6.4` / `-20` ĐRL deductions unless `"tuần sinh hoạt công dân"` or `"bắt buộc"` is present.
- **Local DB Cleanup, Backfill & Test Data (`drl_database.db`, gitignored)**:
  - Repaired false-positive mandatory flags on events `#7`, `#31`, and `#132` (`is_mandatory=False`, `penalty_credit=0`, `category='1.9'`, `min_credit=5`).
  - Ran `backfill_missing_eligibility(db)` across existing rows (`26` rows updated).
  - Seeded 6 `[TEST LỌC]` mock events (`#133`–`#138`, `sources='mock_eligibility_test'`) for manual Discover UI verification.

---

## 5. Tests & Verification
- Added `tests/test_eligibility_filter.py` and regression cases in `tests/test_extraction.py` and `tests/test_penalty_points.py`.
- Verified after the latest rule edits:
  - `.venv/bin/python3 -m unittest tests/test_eligibility_filter.py tests/test_penalty_points.py tests/test_extraction.py tests/test_credit_calculator.py -v` → **43 tests passed, 0 failed**.
