# Bugfix 03 — PRG Semester-End Option, Server Lifespan Task Cleanup & PRG Tests

## 1. Root Cause
1. **`check_user_progress()` semester-end side-effect coupling (`src/progress_tracking/tracker.py`)**:
   - `check_user_progress()` unconditionally invoked `check_user_semester_end_notifications()` and merged semester-level notifications directly into `notifications_created` with no toggle or separate field.
   - Because December 10–15 is already `>= 80%` elapsed in `HK1, 26-27` (`de_an`: Sep 16 – Dec 31), calling `check_user_progress` in December emitted 2 extra semester notifications alongside per-event milestones, breaking existing unit tests dated Dec 9–11 (`3 != 1`).
2. **Untracked background startup task in `server.py`**:
   - `lifespan()` spawned `asyncio.create_task(_server_semester_end_check())` without tracking/cancelling it on shutdown and ran it even inside pytest lifespan tests.
3. **Stale symbol & status expectations in `tests/test_prg_and_ntf.py`**:
   - `test_login_endpoint_triggers_prg_and_ntf` imported `register_user_account` from `src.model.repository` (moved to `src.model` / `src.model.session_model`) and expected `status="registered"` past `event_end` to flip directly to `"missed"` instead of `"in_progress"` (the updated safety behavior where users confirm completion before getting penalized).

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| `check_user_progress(..., include_semester_end=True)` (default) | Always emits & mixes IDs | Still runs >=80% check on real DBs AND records IDs separately in `result.semester_notifications_created` |
| `check_user_progress(..., include_semester_end=False)` | Cannot suppress semester sweep | Skips semester-end sweep cleanly (`semester_notifications_created == []`) |
| Mid-semester per-event milestone tests (`Oct 9–11`) vs late-semester (`Dec 15`) | Straddled HK1 80% date (`Dec 10`) | Isolated mid-semester per-event assertions + explicit Dec 15 toggle assertions |
| FastAPI server shutdown mid-sweep / during `pytest` | Fire-and-forget task unawaited | Skips startup sweep under `PYTEST_CURRENT_TEST`; cancels & awaits `semester_end_task` in `finally:` |
| Login trigger test (`interested` event past end) | `ImportError` + stale `"registered" -> "missed"` assumption | Imports `src.model.register_user_account` and verifies `"interested" -> "missed"` + `MISSED_EVENT` notification |

---

## 3. Approach
- Added `semester_notifications_created: List[int]` to `ProgressCheckResult` and `include_semester_end: bool = True` to `check_user_progress()` in `src/progress_tracking/tracker.py`.
- Tracked `semester_end_task` inside `server.py::lifespan()`, skipped startup spawn under `PYTEST_CURRENT_TEST`, and cancelled/awaited it in `finally:`.
- Updated `tests/test_prg_and_ntf.py` (`test_prg_24h_before_and_event_start_and_evidence_reminder`, `test_prg_missed_event_when_still_registered_after_event_end`, and `test_login_endpoint_triggers_prg_and_ntf`).

---

## 4. Verification
Verified via pytest after edits:
- `.venv/bin/python3 -m pytest tests/test_prg_and_ntf.py -v`
