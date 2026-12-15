# Bugfix 02 — Cap-Before-Penalty & Multi-Role Credit/Penalty Accounting

## 1. Root Cause
Three related accounting defects surfaced after introducing negative penalties (`penalty_points`) and multi-role subscriptions (`PRIMARY KEY (user_id, event_id, role)` in `event_subscription`):

1. **`CreditCalculator._compute_total_score_from_credits` (`src/credit_calculation/credit_calculator.py`)**:
   - Computed `min(100, capped_sum + pen)` instead of `min(100, capped_sum) + pen`. A student with `120` category credits and a `-20` penalty still received `100` instead of `80` (surplus above `100` improperly absorbed the penalty, disagreeing with `client_controller.py`).
2. **Multi-role credit & penalty double counting**:
   - `complete_and_score_subscription` queried `WHERE user_id = ? AND event_id = ? AND role = ?`, while `_resolve_family_credited_points_in_tx` excluded `e.event_id != ?` (sibling roles on the *same* `event_id` were invisible to the family-credit cap).
   - Completing or upgrading a role on the same event (e.g. `participant` + `host` on one event) awarded `5 + 10 = 15` instead of capping at the highest role (`10`), breaking `test_credit_calculator.py::test_end_to_end_classify_min_credit_recommend_gain_and_role_completion` (`10 != 5`).
   - Similarly, `_sync_user_penalty_points_in_tx`, `_build_dashboard_payload`, `api_query_client_subscriptions`, and `compute_user_semester_score_projection` summed `penalty_credit` or active expected credits across all `(user_id, event_id, role)` rows, double-deducting `-20 × 2 = -40` when two roles of a mandatory event were `missed`.
   - Unchecking the higher-credit role (`host`) while keeping `participant` left `participant` at `0` if `participant` had originally been capped to `0` by `host`.
3. **Lightweight DB mocks (`sync_user_penalty_points`)**:
   - `sync_user_penalty_points` called `with self.db.transaction()`, raising `AttributeError` when routes ran against `types.SimpleNamespace` fake DBs in tests (`test_hidden_page_and_revert_api_routes`).

---

## 2. Cases & Edge Cases Handled
| Case | Before Fix | After Fix |
|---|---|---|
| Raw credit sum > 100 with penalty (e.g. `130 + (-20)`) | `100` (penalty absorbed) | `80` (`min(100, raw_sum) + penalty`) |
| Same event completed as `participant` (+5) then `host` (+10) | Inserted 2 rows summing to `+15` | Capped at `+10` (delta `+5` for `host`) |
| Uncheck `host` while keeping `'done'` `participant` role | Credits dropped to `0` or drifted | Re-credits `participant` cleanly (`+5`) |
| Multiple roles on a `missed` mandatory event (`-20`) | Deducted `-40` across 2 rows | Deducted `-20` once (`GROUP BY event_id`) |
| Multiple active roles registered for an event in progress | Projection doubled expected score | Takes max estimated role points per `event_id` |
| `subs_by_eid` / `subs_map` collapsing multi-role rows | Last DB row arbitrarily won | Picks highest status priority (`done > in_progress > registered > interested > missed`) |
| Fake/stub DB without `.transaction()` in `DELETE /api/client/subscriptions/{id}` | Raised `AttributeError` | Safely returns zeroed dict |

---

## 3. Approach
- Updated `_compute_total_score_from_credits` in `src/credit_calculation/credit_calculator.py` to cap `capped_sum` at `self.total_max` before adding `pen`.
- Added `exclude_role` to `_resolve_family_credited_points_in_tx` and `_get_family_credited_points_readonly` so sibling roles on the **same** `event_id` are included in prior-family credit calculation (`NOT (e.event_id = ? AND role = ?)`).
- Updated `_sync_user_penalty_points_in_tx` to aggregate `MIN(penalty_credit)` per distinct `event_id` (`GROUP BY event_id`), and added a `hasattr(self.db, "transaction")` guard in `sync_user_penalty_points`.
- Added `_dedupe_event_penalty` and `_index_subscriptions_by_event` in `src/backend/client_controller.py`, and ensured deselected `'done'` roles trigger clean rollback + recalculation for remaining `'done'` role(s).
- Updated `compute_user_semester_score_projection` in `src/progress_tracking/tracker.py` to deduplicate both `event_penalty` and active-subscription expected points per `event_id`.
- Added end-to-end assertions in `tests/test_penalty_points.py`.

---

## 4. Verification
Verified via pytest after edits:
- `tests/test_credit_calculator.py`
- `tests/test_penalty_points.py`
- `tests/test_user_program_and_subscription_semester.py`
- `tests/test_behavior_revert_and_hidden.py`
- `tests/test_eligibility_filter.py`
