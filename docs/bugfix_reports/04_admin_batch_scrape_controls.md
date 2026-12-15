# Bugfix 04 — Restore Admin Fanpage Multi-Select Batch Controls & Table Alignment

## 1. Root Cause
In `src/frontend/admin.html` (`#tab-fanpages`), an earlier UI merge accidentally dropped the batch-scrape HTML controls while `src/frontend/admin.js` (lines 1045–1186) still rendered and queried them:
- `admin.js` renders a leading checkbox `<td>` (making 6 columns per row) and references `#fpSelectAllCheckbox` and `#queueSelectedScrapeBtn` in `updateFanpageSelectionUI()`.
- `admin.html` only had 5 `<th>` headers (`colspan="5"`), missing `#fpSelectAllCheckbox`, missing `#queueSelectedScrapeBtn`, and calling `loadFanpages()` instead of `loadFanpages({ force: true })` on the Refresh button.
- This shifted every table column right by 1 slot and broke `tests/test_admin_batch_scrape.py::test_admin_frontend_has_multi_select_controls`.

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| Fanpage table header vs row cell count | 5 `<th>` headers vs 6 `<td>` cells (column misalignment) | 6 `<th>` headers matching 6 `<td>` cells + `colspan="6"` |
| Select-all checkbox (`#fpSelectAllCheckbox`) | Missing from DOM (`indeterminate` / `checked` sync skipped) | Present, wired to `toggleSelectAllFanpages(this.checked)` |
| Batch scrape button (`#queueSelectedScrapeBtn`) | Missing from DOM | Present, disabled when 0 selected, wired to `rescrapeSelectedFanpages()` |
| Manual Refresh button (`Làm mới`) | `loadFanpages()` returned 30s/session cache | `loadFanpages({ force: true })` bypasses cache |

---

## 3. Approach
Updated `#tab-fanpages` in `src/frontend/admin.html` to restore `#queueSelectedScrapeBtn`, `#fpSelectAllCheckbox`, `colspan="6"`, and `loadFanpages({ force: true })`.

---

## 4. Verification
Verified via:
- `.venv/bin/python3 -m pytest tests/test_admin_batch_scrape.py -v`
- `/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc` syntax check on `src/frontend/admin.js`
