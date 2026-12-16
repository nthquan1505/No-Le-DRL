# Bugfix 10 — Classification Review Non-Finite Scores, `skip_reason` Preservation & Batch Fault Isolation

## 1. Root Causes
Three edge-case defects in the classification review pipeline (`origin/temp-publish` @ `a3206a0`):
1. **`admin.js` False `0.000` Ranking Score:** `loadAdminClassificationReview()` evaluated `Number(candidate.fused_score)`. In JavaScript, `Number(null)` and `Number("")` evaluate to `0` (finite!), displaying **`Điểm xếp hạng 0.000`** instead of `'Điểm xếp hạng không có sẵn'` when `fused_score` is missing.
2. **Unserialized `NaN`/`Inf` & Missing `skip_reason` in DB Review Payload:** `write_classification_review_to_db()` (`src/db_event_adapter.py`) used `json.dumps(..., allow_nan=False)` without sanitizing non-finite floats, and discarded `skip_reason` on `SKIPPED_NOT_EVENT` payloads (writing empty `review_reasons: []`).
3. **Uncaught Review Persistence Failure Aborting Batch Classification:** `ClassificationPipeline.run_from_database()` (`src/classification/pipeline/classification_pipeline.py`) called `write_classification_review_to_db()` unguarded inside the per-event loop, so a single failure could abort DB classification updates for subsequent events.

---

## 2. Cases & Edge Cases Handled
- Guard `rawScore !== null && rawScore !== undefined && String(rawScore).trim() !== ''` before `Number(rawScore)` in `src/frontend/admin.js`, and surface non-empty `review_reasons` when `suggested_candidates` is empty (e.g. `SKIPPED_NOT_EVENT`).
- Added `_sanitize_json_value()` in `src/db_event_adapter.py` so `NaN`/`Inf` scores convert to `None` cleanly under strict `allow_nan=False`; falls back to `[classification["skip_reason"]]` when `review_reasons` is empty.
- Wrapped `write_classification_review_to_db()` calls in `src/classification/pipeline/classification_pipeline.py` with `try/except Exception` warning logs so per-event review persistence errors stay non-fatal.

---

## 3. Verification
- `.venv/bin/python3 -m pytest tests/test_classification_review.py -v` (2 passed)
- `/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc` syntax check on `src/frontend/admin.js` (`JS_SYNTAX_OK`)
