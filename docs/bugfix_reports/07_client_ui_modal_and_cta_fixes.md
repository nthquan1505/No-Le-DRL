# Bugfix 07 — Client UI Reset Crash, Detail CTA States, Evidence Loader ID & Read Keepalive

## 1. Root Causes
Four frontend bugs introduced or uncovered during the `origin/temp-publish` UI updates in `src/frontend/client.js`:
1. **Uncaught `ReferenceError` on Learning Reset:** `resetProfileLearningFromSettings()` referenced `modalBody` in its `finally` block (`setContainerLoading(modalBody, false)`) without declaring `modalBody`, crashing whenever a student clicked *"Đặt lại dữ liệu đã học"*.
2. **`interested` (No External Link) & `missed` Detail Modal CTA Bug:** `openEventDetailModal()` and `onDetailPrimaryAction()` gated the *"interested -> registered"* CTA strictly on `ev.registration_url`. Events with status `'interested'` and no `registration_url` fell through to `'Quản lý minh chứng'` and opened the Evidence modal instead of allowing registration; `'missed'` events likewise showed `'Quản lý minh chứng'`.
3. **Wrong DOM ID for Evidence Upload Loading Overlay:** `onEvidenceFilesSelected()` queried `#evidenceListBox`, whereas `src/frontend/client.html` defines `id="evidenceFileList"`, causing `setContainerLoading` to no-op.
4. **Aborted Notification Read on Redirect Fallback:** `onClickSummaryNotification()` issued `POST /api/client/notifications/read` *after* starting `window.location.href = '/client/summary'` without `keepalive: true`, letting the browser cancel the request during full-page navigation.

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| Resetting adaptive profile learning in Settings | Throws `ReferenceError: modalBody is not defined` | Declares `#settingsModal .modal-body`, shows compact spinner while resetting, and clears it safely in `finally` |
| Event with `status='interested'` and no `registration_url` | Primary CTA shows `'Quản lý minh chứng'`; cannot register | Primary CTA shows `'Đăng ký tham gia'` (respecting `isRegClosed` & conflict check) and transitions to `'registered'` |
| Event with `status='missed'` in Detail Modal | Primary CTA shows `'Quản lý minh chứng'` and opens Evidence modal | Primary CTA is hidden/disabled and returns early |
| Uploading evidence files | Overlay never appears (`#evidenceListBox` missing) | Overlay targets `#evidenceFileList` cleanly |
| Clicking `semester_summary_reminder` without SPA handler | `fetch` queued after redirect; can abort mid-flight | Fires `keepalive: true` `fetch` before redirect |

---

## 3. Verification
- `.venv/bin/python3 -m pytest tests/test_client_ui_edge_cases.py -v` (5 passed)
- `/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc` syntax check on `src/frontend/client.js`
