# Bugfix 01 — Future-Semester Events Treated as Ended in Discover (`_is_event_ended`)

## 1. Root Cause
In `src/backend/client_controller.py`, `_is_event_ended(ev_row, now_dt, *, program=None)` previously checked:
```python
if current_sem and ev_sem and ev_sem.lower() != current_sem.lower():
    return True
```
Because inequality (`!=`) treats **any** non-current semester as ended:
- During the end of `HK1, 26-27` (for example in December 2026 for `de_an` users, where `HK2, 26-27` begins on `2027-01-01`), every upcoming event in January–May 2027 inferred `ev_sem = "HK2, 26-27" != "HK1, 26-27"` and was marked `is_ended = True`.
- Default Discover requests (`POST /api/client/discover` with `include_ended=False`) filtered out all open 2027 events, causing both real-user blind spots near semester boundaries and failures across 4 existing integration tests.

Additionally, after `events.semester` was removed in favor of per-user `infer_event_semester(ev_row, program=...)` (which falls back to `created_at` when all event/reg dates are missing), an older test fixture (`Old Semester Without Dates`) omitted dates and therefore inferred today's semester unless `created_at` reflected when it was created.

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| Current semester (`HK1, 26-27`), active/future date | `is_ended = False` | `is_ended = False` |
| Current semester (`HK1, 26-27`), past end/deadline | `is_ended = True` | `is_ended = True` |
| Strictly past semester (`HK3, 25-26` or undated `created_at` in `HK2, 25-26`) | `is_ended = True` | `is_ended = True` |
| **Future semester (`HK2, 26-27`, Jan–May 2027) while today is Dec 2026 (`HK1, 26-27`)** | **Wrongly `is_ended = True` (hidden)** | **`is_ended = False` (visible when `semester` is `'all'`/omitted)** |
| Future-semester event whose `reg_end_datetime` & `event_end_datetime` somehow already passed relative to `now_dt` | `True` (via semester check) | `True` (falls through to timestamp checks) |
| Explicit `semester="HK1, 26-27"` filter in Discover | Filters to HK1 | Still filters strictly to HK1 |
| Training program boundary differences (`de_an`: HK2 starts Jan 1 vs `dai_tra`: HK1 runs through Jan 31) | Broken for `de_an` on Jan events in Dec | Handled cleanly per `user_program` |
| Unparseable / non-`HKx, YY-YY` semester string (`cur_key[0] < 0` or `ev_key[0] < 0`) | `ev_sem != current_sem` | Safe fallback to exact case-insensitive mismatch |

---

## 3. Approach
- Moved `_semester_sort_key` directly above `_is_event_ended` in `src/backend/client_controller.py`.
- Replaced `ev_sem.lower() != current_sem.lower()` with chronological tuple comparison `ev_key[:2] < cur_key[:2]` when both semester labels parse cleanly as `(yy, term_no)` pairs.
- Updated `tests/test_client_discover_completed_filter.py::test_discover_hides_non_current_semester_events_by_default` to assert the fixed behavior across past-dated, past-undated, current-active, current-ended, future-upcoming, and explicit-HK1 requests.

---

## 4. Verification
Verified via pytest after edits:
- `tests/test_client_discover_completed_filter.py` (excluding unrelated `upcoming_3days` and `sidebar_html` drift cases aligned later in Commit 5)
- `tests/test_existing_problems_fixes.py` (excluding `test_06_smtp_dispatcher_idempotent` aligned later in Commit 5)
- `tests/test_inbox_integration.py`
- `tests/test_user_program_and_subscription_semester.py`
