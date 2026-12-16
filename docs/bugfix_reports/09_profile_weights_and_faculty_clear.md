# Bugfix 09 — Zero-Weight Sum Normalization, Invalid Weight Validation & Clearing Faculty

## 1. Root Causes
1. **Zero-Gain Weight Rounding Corruption:** Removing the `5%–70%` bounds in `src/frontend/client.js` let students set `w1_gain = 0%`, but both `_pctObjToDbWeights()` (`client.js`) and `api_update_client_profile()` (`src/backend/client_controller.py`) always dumped the 4-decimal rounding residual `diff` onto index `0`. When `w1_gain == 0` and `diff > 0`, `w1_gain` became `0.0001`; when `diff < 0`, `max(0, 0 + diff)` stayed `0` and left `sum(weights) != 1.0`.
2. **Unhandled Invalid Weight Payloads:** `PATCH /api/client/profile` called `float(x)` without `try/except` or `math.isfinite`, raising HTTP 500 on malformed strings and producing `NaN` on `Infinity`, and silently ignored wrong-length/wrong-type `weights`.
3. **Cannot Clear `faculty` in Settings:** `collectProfileSettingsPayload()` and `onboardPrimaryAction()` in `client.js` omitted `faculty` from the `PATCH /api/client/profile` body and only prepended non-empty faculty to `preferred_topics`. Choosing *"Chưa chọn khoa"* (`""`) left `users.faculty` unchanged in the database.

---

## 2. Cases & Edge Cases Handled
- Adjust rounding `diff` on the largest weight slot instead of index `0` in both `client_controller.py` and `client.js`, keeping `0` weights at `0.0` while preserving `sum == 1.0`.
- Reject non-list, wrong-length, boolean, non-numeric, `NaN`, or `Infinity` `weights` with HTTP 400 (`Trọng số không hợp lệ.`).
- Send `faculty: faculty || ''` explicitly in `collectProfileSettingsPayload()` and `onboardPrimaryAction()` so clearing faculty persists `NULL` (`None`).

---

## 3. Verification
- `.venv/bin/python3 -m pytest tests/test_profile_weights_and_faculty.py tests/test_eligibility_filter.py -v`
- `/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc` syntax check on `src/frontend/client.js`
