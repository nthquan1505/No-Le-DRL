# Bugfix Reports Index (`test/bugfixes-2026-12-15`)

- **Base branch:** `temp-publish` (`930412d`)
- **Test branch:** `test/bugfixes-2026-12-15`
- **Overall `pytest tests/` delta (run from repository root):**
  - **Before (`930412d`):** 461 passed, 35 failed, 2 skipped
  - **After (Commit 5 `a3989af` + aligned tests):** **478 passed, 20 failed, 1 skipped** (+17 passing tests; remaining 20 failures are external missing CSV/outputs, sandbox HTTP socket restriction, outdated `test_prototype_api.py` counts, or stale local-DB/HTML assertions).
- **Additional syntax & evaluation checks:**
  - `jsc` syntax check across `src/frontend/client.js`, `src/frontend/admin.js`, `src/frontend/landing.js`, `src/frontend/sw.js`, and `src/frontend/prototype/app.js`: **passed (`JS_SYNTAX_OK`)**
  - `.venv/bin/python3 evaluation/regex_sanity/eval_regex_sanity.py --no-db`: **42 PASS, 0 FAIL**

---

## Modular Bugfix Commits

| # | Commit | Module | Bug & Root Cause Summary | Key Edge Cases Covered | Report |
|---|---|---|---|---|---|
| 1 | `9a5e99b` | Discover (`client_controller.py`) | `_is_event_ended` treated any semester string `!= current_sem` as ended instead of ordering semesters chronologically | Past undated events (`created_at` fallback), future semester (`HK2, 26-27` during `HK1, 26-27`), explicit `semester` filter, dated current active/ended events | [01_future_semester_is_event_ended.md](./01_future_semester_is_event_ended.md) |
| 2 | `3f5096f` | Credit & Penalty (`credit_calculator.py`, `client_controller.py`, `tracker.py`) | Penalty subtracted before rubric/total cap (`100`) instead of after; multi-role sibling subscriptions on one `event_id` double-counted event caps and missed penalties | Cap-then-penalty (`min(100, capped) + pen`), unchecking higher-credit `done` sibling role while another stays `done`, `SimpleNamespace` stub DB in `test_behavior_revert_and_hidden.py` | [02_credit_cap_and_multirole_accounting.md](./02_credit_cap_and_multirole_accounting.md) |
| 3 | `39f2f35` | Progress Tracking & Server (`tracker.py`, `server.py`, `test_prg_and_ntf.py`) | `check_user_progress` always evaluated semester-end milestones alongside per-event checks; `server.py` background sweep wasn't cancelled on shutdown and started under pytest; PRG tests used Dec 10 (`>=80%` HK1 boundary) and outdated `missed` expectations | `include_semester_end=False` vs `True` on Dec 15, `PYTEST_CURRENT_TEST` guard + task cancellation in `lifespan`, mid-semester Oct fixture dates | [03_prg_semester_end_and_lifespan_cleanup.md](./03_prg_semester_end_and_lifespan_cleanup.md) |
| 4 | `0d54711` | Admin UI (`src/frontend/admin.html`) | Earlier UI merge dropped `#queueSelectedScrapeBtn`, `#fpSelectAllCheckbox`, `<th>` checkbox column (5 headers vs 6 `<td>` cells), and `{ force: true }` on refresh | Header/row alignment (`colspan="6"`), select-all indeterminate/checked sync, batch scrape button enable/disable, bypass 30s cache on Refresh | [04_admin_batch_scrape_controls.md](./04_admin_batch_scrape_controls.md) |
| 5 | `a3989af` | Recommendation (`src/recommendation/pipeline.py`, `tests/test_db_multivector_architecture.py`) | `build_demo_profile_from_db_user` hardcoded `interest_chips=[]`, dropped `format_chips`, and computed `user_vec` solely from leftover `free_text` | Mixed custom topics + canonical format chips (`fmt_seminar`, `fmt_contest`), canonical/aliased chip-only user (`free_text=None` still produces non-null `user_vec`), `embedder=None` | [05_db_profile_preference_chips_hydration.md](./05_db_profile_preference_chips_hydration.md) |
| 6 | *(this commit)* | Tests & Docs (`tests/`, `docs/bugfix_reports/`) | Spec-drift assertions (`reminder_attend` SMTP allowlist, tracked-only dashboard schedule cards, `TEXT` category column) + full catalog of 20 non-bug test failures | Blocked vs allowed SMTP types, subscribed vs untracked dashboard events, `parse_event_category` for sub-criteria like `"1.6"` | [06_test_suite_alignment_and_remaining_gaps.md](./06_test_suite_alignment_and_remaining_gaps.md) |
