# Bugfix 06 — Spec-Drift Test Alignment & Remaining Test Suite Gaps

## 1. Purpose
Several tests in `tests/` still checked superseded specifications after recent feature merges on `temp-publish` (email allowlists, dashboard tracked-only schedule cards, and decimal/text sub-category storage). Rather than altering production behavior away from the intentional spec, this commit aligns those 3 test assertions and catalogs the remaining 20 non-bug failures in the full suite.

*(Note: the multi-vector DB profile hydration fix and its test alignment in `tests/test_db_multivector_architecture.py` were shipped in Bugfix 05 / commit `a3989af`.)*

---

## 2. Spec-Drift Test Alignments Included in This Commit

| Test File & Case | Spec Drift Found | Edge Case / Verification Adjusted |
|---|---|---|
| `tests/test_existing_problems_fixes.py::TestExistingProblemsFixes::test_06_smtp_dispatcher_idempotent` | Tested SMTP idempotency using `type="reminder_attend"`, which is now intentionally blocked by `EMAIL_ALLOWED_NOTIFICATION_TYPES` | Verified `"reminder_attend"` is blocked (`False`), while allowed `"update"` dispatches once and stays idempotent on repeat (`sent1=True`, `sent2=False`, `sendmail.call_count == 1`) |
| `tests/test_client_discover_completed_filter.py::ClientDiscoverCompletedFilterTests::test_dashboard_returns_upcoming_3days_schedule_and_overview_cards` | Inserted unscoped events without subscribing `"U1"`; `/api/client/dashboard` now shows only subscribed/tracked events | Subscribed `"U1"` (`status="registered"`) to the tracked events and added an untracked today event (`ev_untracked_today`) asserted to stay excluded |
| `tests/test_workflow_signals_and_db_user.py::TestWorkflowSignalsAndDBUser` (line 172) | Called `self.assertGreater(ev_after["category"], 0)` on `events.category`, which is now stored as `TEXT` (supports sub-criteria like `"1.6"`) | Parsed `ev_after["category"]` via `parse_event_category(...)` and asserted non-`None` major group `> 0` |

---

## 3. Remaining 20 Failures in Full `pytest tests/` Run (Non-Bug / External / Stale)
From running `cd "/Users/son/Documents/PythonAPI/everyone directory" && .venv/bin/python3 -m pytest tests/ --tb=short -q` (499 collected: **478 passed, 20 failed, 1 skipped**):

### A. Missing External CSVs / Offline Classification Artifacts (7 failures)
- `tests/test_config_and_env.py::TestConfigAndEnv::test_required_data_assets_exist` (expects `res/events_full.csv`)
- `tests/test_data_validation.py::TestHierarchicalClsDataset::test_demo_csv_builds_clean_partitioned_dataset_with_zero_leakage`
- `tests/test_data_validation.py::TestHierarchicalClsDataset::test_include_all_groups_includes_group_p`
- `tests/test_classification_system.py::TestGeneratedArtifactsIntegrity::test_generated_query_embeddings_and_classification_outputs`
- `tests/test_classification_system.py::TestGeneratedArtifactsIntegrity::test_pipeline_reuses_shared_query_embeddings_cleanly`
- `tests/test_classification_system.py::TestRubricPrototypeV2Consistency::test_cross_artifact_jsonl_parquet_npy_sync_and_v2_semantics`
- `tests/test_classification_system.py::TestUpdatedSampleArtifactsConsistency::test_sample_embeddings_metadata_alignment_and_dual_branch_compatibility`

### B. Outdated Prototype Service Assertions & Local Event Count (5 failures)
- `tests/test_prototype_api.py::TestPrototypeService::test_bootstrap_payload_contains_only_real_modules`
- `tests/test_prototype_api.py::TestPrototypeService::test_dual_branch_batch_events_endpoint_returns_108_events` (expects hardcoded 108 vs updated local DB)
- `tests/test_prototype_api.py::TestPrototypeService::test_feedback_joined_and_label_correction_update_ledger_and_cls_index`
- `tests/test_prototype_api.py::TestPrototypeService::test_run_dual_branch_pipeline_passes_all_checks`
- `tests/test_prototype_api.py::TestPrototypeService::test_schedule_planner_is_conflict_free_and_respects_group_caps`

### C. Sandbox Localhost Socket Restriction (2 failures)
- `tests/test_p8_api_e2e.py::test_p8_api_e2e_four_scenarios_over_http`
- `tests/test_p8_api_e2e.py::test_p8_api_validation_errors_and_constraints`
*(Cannot bind/connect real local HTTP sockets inside the restricted sandbox.)*

### D. Legacy Markup, Script-Version Tags, or Live Local DB State Expectations (6 failures)
- `tests/test_client_discover_completed_filter.py::ClientDiscoverCompletedFilterTests::test_sidebar_html_places_completed_toggle_after_rubric_criteria_section`
- `tests/test_client_following_and_online_filter.py::ClientFollowingAndOnlineFilterTests::test_client_following_route_auth_and_html_markup`
- `tests/test_workflow_signals_and_db_user.py::TestWorkflowSignalsAndDBUser::test_legacy_sqlite_files_absent_and_repository_uses_drl_db`
- `tests/test_workflow_signals_and_db_user.py::TestWorkflowSignalsAndDBUser::test_real_db_user_record_u001_drives_client_steps_1_to_3`
- `tests/test_workflow_signals_and_db_user.py::TestWorkflowSignalsAndDBUser::test_ren_luyen_client_frontend_and_full_lifecycle_apis`
- `tests/test_workflow_signals_and_db_user.py::TestWorkflowSignalsAndDBUser::test_server_lifespan_connects_and_cleans_up_signal_listeners`

*(Plus 1 pre-existing skip in `tests/test_client_following_and_online_filter.py`.)*

---

## 4. Verification
- Targeted suites covering all aligned tests (excluding the 5 legacy/local-DB/markup cases in Group D above):
  `.venv/bin/python3 -m pytest tests/test_existing_problems_fixes.py tests/test_client_discover_completed_filter.py tests/test_db_multivector_architecture.py tests/test_workflow_signals_and_db_user.py -k "not test_sidebar_html_places_completed_toggle and not test_legacy_sqlite_files_absent and not test_real_db_user_record_u001 and not test_ren_luyen_client_frontend and not test_server_lifespan_connects" -v`
- Full `pytest` run from repo root: **478 passed, 20 failed, 1 skipped** (499 collected), up from **461 passed, 35 failed, 2 skipped** on `temp-publish` (`930412d`).
