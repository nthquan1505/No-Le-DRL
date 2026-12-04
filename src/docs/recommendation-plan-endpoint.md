# `POST /api/recommendation/plan`

## Description

Runs the prototype weekly schedule planner against the recommendation
candidate pool. The pipeline builds the user profile, schedule, and credit
ledger, filters and scores candidates, then creates a weekly plan. It does not
run MMR selection or the P8 explanation stage.

Authentication is optional. If the request has a matching signed-in user and a
Google Calendar credential, the endpoint binds the plan to that database user
and lets the planner use the connected calendar. Otherwise, it uses the
prototype options in the request. The endpoint returns the planner pipeline
result directly as JSON.

## Request body

The body is an optional JSON object; an omitted body defaults to `{}`. There
are no endpoint-level required fields. Available values and defaults may depend
on recommendation configuration and the selected user/profile.

```json
{
  "user_id": "user-123",
  "persona_id": "demo_sv_01",
  "use_db_user": false,
  "use_learned_profile": true,
  "interest_chips": ["ai_tech"],
  "free_text": "Interested in AI and research",
  "weight_preset": "balanced",
  "custom_weights": {},
  "pref_hours": [8, 21],
  "max_budget_vnd": 30000,
  "max_travel_min": 45,
  "strict_max_travel": true,
  "current_by_group": {
    "C1": 22,
    "C2": 15,
    "C3": 10,
    "C4": 10,
    "C5": 0
  },
  "target_total": 85,
  "target_by_group": {},
  "credit_preset": "mid_semester",
  "schedule_preset": "light_schedule",
  "schedule": {
    "ics_text": "BEGIN:VCALENDAR\n...\nEND:VCALENDAR",
    "flexible_intervals": [],
    "calendar_items": [],
    "travel_overrides": {}
  },
  "home_address": "Example address",
  "home_campus": "cs1_nvc",
  "reference_now": "2026-10-01T08:00:00+07:00",
  "participated_event_ids": [],
  "hidden_event_ids": [],
  "saved_event_ids": [],
  "include_mandatory_demo": false,
  "planner": {
    "week_start": "2026-10-05",
    "weekly_target": 15,
    "mode": "balanced",
    "max_events_k": 4,
    "max_optional_k": 2,
    "max_budget_vnd": 100000
  },
  "planner_overrides": {}
}
```

### Request fields

- **Identity and profile:** `user_id`, `persona_id`, `use_db_user`,
  `use_learned_profile`, `interest_chips`, `free_text`, `weight_preset`,
  `custom_weights` (or `weights`), `cohort`, `faculty`, and `class_id`.
- **Schedule and event constraints:** `pref_hours`, `max_budget_vnd`,
  `max_travel_min`, `strict_max_travel`, `schedule_preset`, `schedule`,
  `home_address`, `home_campus`, `reference_now`, `participated_event_ids`,
  `hidden_event_ids`, and `saved_event_ids`.
- **Credit targets:** `current_by_group`, `target_total`, `target_by_group`,
  and `credit_preset`.
- **Other pipeline options:** `include_mandatory_demo` and
  `interest_calibration_mode`.
- **Planner options:** supply planner controls in the `planner` object:
  `week_start`, `weekly_target`, `mode`, `max_events_k`,
  `max_optional_k`, and `max_budget_vnd`. `mode` supports `fast`, `interest`,
  and `balanced`. `week_start` is the plan's start date; `weekly_target` is the
  desired weekly points target.
- **Planner configuration overrides:** use `planner_overrides` for explicit
  overrides. Additional keys in `planner` that are not planner request fields
  are also treated as planner overrides.

The top-level `max_budget_vnd` is the profile's per-event hard-filter budget.
`planner.max_budget_vnd` is a separate weekly total budget and is not copied
from the profile budget.

The `schedule` object may provide `flexible_intervals` with
`start_datetime` and `end_datetime`, `ics_text`, `calendar_items`,
`calendar_exam_event_ids`, `calendar_excluded_event_ids`, and
`travel_overrides`. A non-empty schedule object is used in preference to the
schedule preset. Calendar and travel behavior also depends on the connected
Google Calendar credential and configured campuses.

## Successful response

Returns a JSON object with these top-level fields:

- `elapsed_ms`: pipeline execution time.
- `module6_provider`, `module6_rule_version`: credit provider and rule version.
- `pipeline_summary`: candidate/filter counts, confirmed event IDs,
  reference time, and source/database metadata.
- `profile_used`, `profile_learning`: effective profile and its learning state.
- `module6_state`, `demo_module6_state`: effective credit ledger and targets.
- `demo_module4_state`: schedule engine, calendar status, and schedule counts.
- `planner_result`: the weekly plan.
- `dropped_events`: events excluded by the hard-filter stage.

`planner_result` includes `status` (`optimal`, `partial_target`, or
`empty_pool`), target feasibility and points, selected `core_events` and
`optional_events`, a `session_grid`, `flexible_events`, core/total metrics,
events excluded from the week, warnings, applied constraints, and solver
details.

Example for `planner_result`:
```json
{
    "status": "partial_target",
    "is_target_feasible": false,
    "mode": "interest",
    "week_start": "2026-11-16",
    "week_end": "2026-11-23",
    "raw_target_points": 95.0,
    "target_points": 95.0,
    "target_capped_by_total": false,
    "target_source": "semester_shortfall",
    "max_achievable_points": 20.0,
    "shortfall_points": 75.0,
    "constraints_applied": {
        "max_events_k": 4,
        "max_optional_k": 2,
        "max_budget_vnd": null,
        "remaining_cap_by_group": {
            "C1": 25.0,
            "C2": 25.0,
            "C3": 25.0,
            "C4": 20.0,
            "C5": 30.0
        },
        "remaining_total_cap": 95.0,
        "confirmed_event_ids": [],
        "mandatory_event_ids": []
    },
    "core_events": [
        {
            "event_id": "db_26",
            "title": "WORKSHOP “GẤP HOA SẮC THẮM, GỬI GẮM TRI ÂN”",
            "tier": "core",
            "rubric_item_id": "3.5",
            "parent_group_id": "C3",
            "expected_points": 5.0,
            "marginal_effective_points": 5.0,
            "fee_vnd": 25000,
            "fee_unknown": false,
            "online_mode": "offline",
            "display_track": "fixed_schedule",
            "is_online_flexible": false,
            "is_long_campaign": false,
            "start_datetime": "2026-11-16T14:00:00+07:00",
            "end_datetime": null,
            "duration_min": 120,
            "estimated_travel_min": 10,
            "sessions": [
                1
            ],
            "session_labels": [
                "T2 · Chiều (16/11)"
            ],
            "interest": 0.545015,
            "fit": 0.92,
            "urgency": 9.6e-05,
            "mode_cost": 2.043686,
            "optional_net_utility": null,
            "warnings": []
        },
        {
            "event_id": "db_23",
            "title": "Seminar Facility Location Games, from Origin to Recent Development",
            "tier": "core",
            "rubric_item_id": "1.9",
            "parent_group_id": "C1",
            "expected_points": 5.0,
            "marginal_effective_points": 5.0,
            "fee_vnd": 0,
            "fee_unknown": false,
            "online_mode": "offline",
            "display_track": "fixed_schedule",
            "is_online_flexible": false,
            "is_long_campaign": false,
            "start_datetime": "2026-11-17T15:00:00+07:00",
            "end_datetime": "2026-11-17T16:30:00+07:00",
            "duration_min": 90,
            "estimated_travel_min": 10,
            "sessions": [
                4
            ],
            "session_labels": [
                "T3 · Chiều (17/11)"
            ],
            "interest": 0.591835,
            "fit": 0.92,
            "urgency": 0.000116,
            "mode_cost": 1.844701,
            "optional_net_utility": null,
            "warnings": []
        },
        {
            "event_id": "db_20",
            "title": "Hội thảo: Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật",
            "tier": "core",
            "rubric_item_id": "1.9",
            "parent_group_id": "C1",
            "expected_points": 5.0,
            "marginal_effective_points": 5.0,
            "fee_vnd": 0,
            "fee_unknown": false,
            "online_mode": "offline",
            "display_track": "fixed_schedule",
            "is_online_flexible": false,
            "is_long_campaign": false,
            "start_datetime": "2026-11-18T14:00:00+07:00",
            "end_datetime": "2026-11-18T16:00:00+07:00",
            "duration_min": 120,
            "estimated_travel_min": 10,
            "sessions": [
                7
            ],
            "session_labels": [
                "T4 · Chiều (18/11)"
            ],
            "interest": 0.634215,
            "fit": 0.92,
            "urgency": 0.000161,
            "mode_cost": 1.664586,
            "optional_net_utility": null,
            "warnings": []
        },
        {
            "event_id": "db_114",
            "title": "MINIGAME 20/11 | GIỮ MÙA PHẤN - GÓI TRỌN YÊU THƯƠNG, GỬI NGÀN TRI ÂN",
            "tier": "core",
            "rubric_item_id": "3.5",
            "parent_group_id": "C3",
            "expected_points": 5.0,
            "marginal_effective_points": 5.0,
            "fee_vnd": 0,
            "fee_unknown": false,
            "online_mode": "online",
            "display_track": "fixed_schedule",
            "is_online_flexible": false,
            "is_long_campaign": false,
            "start_datetime": "2026-11-19T20:00:00+07:00",
            "end_datetime": null,
            "duration_min": 120,
            "estimated_travel_min": 0,
            "sessions": [
                11
            ],
            "session_labels": [
                "T5 · Tối (19/11)"
            ],
            "interest": 0.568532,
            "fit": 0.91,
            "urgency": 5e-05,
            "mode_cost": 1.951239,
            "optional_net_utility": null,
            "warnings": []
        }
    ],
    "optional_events": [],
    "session_grid": {
        "2026-11-16": {
            "morning": null,
            "afternoon": {
                "event_id": "db_26",
                "tier": "core"
            },
            "evening": null
        },
        "2026-11-17": {
            "morning": null,
            "afternoon": {
                "event_id": "db_23",
                "tier": "core"
            },
            "evening": null
        },
        "2026-11-18": {
            "morning": null,
            "afternoon": {
                "event_id": "db_20",
                "tier": "core"
            },
            "evening": null
        },
        "2026-11-19": {
            "morning": null,
            "afternoon": null,
            "evening": {
                "event_id": "db_114",
                "tier": "core"
            }
        },
        "2026-11-20": {
            "morning": null,
            "afternoon": null,
            "evening": null
        },
        "2026-11-21": {
            "morning": null,
            "afternoon": null,
            "evening": null
        },
        "2026-11-22": {
            "morning": null,
            "afternoon": null,
            "evening": null
        }
    },
    "flexible_events": [],
    "metrics_core": {
        "event_count": 4,
        "online_count": 1,
        "offline_count": 3,
        "sessions_used_count": 4,
        "total_points_gained": 20.0,
        "points_gained_by_group": {
            "C1": 10.0,
            "C2": 0.0,
            "C3": 10.0,
            "C4": 0.0,
            "C5": 0.0
        },
        "projected_by_group": {
            "C1": 15.0,
            "C2": 0.0,
            "C3": 10.0,
            "C4": 0.0,
            "C5": 0.0
        },
        "projected_total_score": 25.0,
        "total_fee_vnd": 25000,
        "remaining_budget_vnd": null,
        "total_duration_min": 450,
        "total_travel_min": 30,
        "avg_interest": 0.584899,
        "avg_fit": 0.9175
    },
    "metrics_total": {
        "event_count": 4,
        "online_count": 1,
        "offline_count": 3,
        "sessions_used_count": 4,
        "total_points_gained": 20.0,
        "points_gained_by_group": {
            "C1": 10.0,
            "C2": 0.0,
            "C3": 10.0,
            "C4": 0.0,
            "C5": 0.0
        },
        "projected_by_group": {
            "C1": 15.0,
            "C2": 0.0,
            "C3": 10.0,
            "C4": 0.0,
            "C5": 0.0
        },
        "projected_total_score": 25.0,
        "total_fee_vnd": 25000,
        "remaining_budget_vnd": null,
        "total_duration_min": 450,
        "total_travel_min": 30,
        "avg_interest": 0.584899,
        "avg_fit": 0.9175
    },
    "excluded_from_week": [
        {
            "event_id": "db_71",
            "title": "Đăng ký tham quan Công ty TNHH Netcompany Việt Nam",
            "reason_code": "outside_week_window",
            "detail": "Khoảng [2026-10-09T14:00:00+07:00, 2026-10-09T16:00:00+07:00) không giao khung tuần [2026-11-16, 2026-11-23)."
        }
        // ... (other excluded events can be listed here)
    ],
    "warnings": [
        "partial_target_shortfall"
    ],
    "solver_info": {
        "backend": "greedy_fallback",
        "solver_status": "forced_greedy",
        "status_step1": "GREEDY_MAX_GAIN",
        "status_step2": "GREEDY_STRATEGY_A_PARTIAL",
        "status_step3": "SKIPPED_PARTIAL_TARGET",
        "solve_ms": 1.444,
        "candidate_count": 5,
        "module6_verified": true,
        "module6_diff": 0.0
    }
}
```

## Errors

Planner validation failures return HTTP `400`:

```json
{"error": "validation message", "violations": []}
```

Other `ValueError` failures return HTTP `400` with an `error` field:

```json
{"error": "error message"}
```
