# User, Client, and Recommendation HTTP API

This document describes the HTTP routes implemented in:

- [`auth_controller.py`](../backend/auth_controller.py)
- [`client_controller.py`](../backend/client_controller.py)
- [`recommendation_controller.py`](../backend/recommendation_controller.py)
- [`google_web.py`](../backend/google_web.py)
- [`outlook_web.py`](../backend/outlook_web.py)

These are HTTP endpoints (mostly JSON requests and responses), not WebSocket
routes. The application mounts these routers without an additional prefix, so
the paths below are the paths to request on the server. Replace
`http://localhost:8000` in the examples with the server's base URL.

The endpoints use FastAPI. Unless noted otherwise, request bodies are JSON.
FastAPI may return `422 Unprocessable Entity` when a typed request body is
missing required fields or fails schema validation.

## Authentication and sessions

User sessions are stored in the `rss_user_session` HTTP-only cookie and admin
sessions in the `rss_admin_session` HTTP-only cookie. Both cookies are set with
`SameSite=Lax`, path `/`, and a seven-day lifetime. The protected client routes
below require a valid user session cookie. These endpoints use cookies rather
than bearer tokens.

### Register

`POST /api/auth/register`  
`POST /api/auth/signup` (alias)

Creates a client user account and immediately starts a user session.

Request:

```json
{
  "username": "student01",
  "password": "example-password",
  "start_year": 2024
}
```

`username` must be 2-64 characters; `password` must be 4-128 characters.
`start_year` defaults to `2024` and must be from 2000 through 2035.

Success: `200 OK`, sets `rss_user_session`:

```json
{"ok": true, "role": "user", "user": {"user_id": "...", "username": "student01"}}
```

The `user` object also contains `email`, `school_id`, `default_coordinate`,
`start_year`, `weights`, `credits`, `preferred_topics`, and `preferred_formats`.
It does not include the password or its stored hash.

Errors: `409 Conflict` if account creation reports a conflict; `422` for an
invalid request body.

### Login

`POST /api/auth/login`  
`POST /api/auth/signin` (alias)

Request:

```json
{"username": "student01", "password": "example-password"}
```

Both fields are required; username is 1-64 characters and password is 1-128
characters. Success sets `rss_user_session` and returns:

```json
{"ok": true, "role": "user", "user": {"user_id": "...", "username": "student01"}}
```

If the authenticated account is the configured admin user, the response role
is `admin` and the endpoint also sets `rss_admin_session`. Invalid credentials
return `401 Unauthorized`.

### Logout

`POST /api/auth/logout`

Requires no body and does not require an existing session. Clears both user and
admin cookies.

```json
{"ok": true}
```

### Current user

`GET /api/auth/me`

This is an optional-authentication check: it returns `200 OK` whether or not a
user is logged in.

```json
{"authenticated": true, "user": {"user_id": "...", "username": "student01"}}
```

When unauthenticated, `user` is `null` and `authenticated` is `false`.

### Combined session status

`GET /api/auth/session`

Returns user and admin session status and whether admin access is configured:

```json
{
  "user_authenticated": false,
  "user": null,
  "admin_configured": true,
  "admin_authenticated": false,
  "legacy_login_enabled": false
}
```

### Google sign-in and account connection

`GET /auth/google`

Redirects the browser to Google OAuth. With no query parameters, this can sign
in or create a Google-backed user account. Use `connect=true` while logged in
to connect Google to the current session; add `gmail=true` to request Gmail
access for email synchronization. A connection request without a valid user
session returns `401`.

`GET /auth/google/callback`

Google redirects here with the OAuth `state` and `code` query parameters. The
server validates the state, completes the OAuth exchange, then redirects to
`/client/dashboard` with `303 See Other`. Invalid or expired state returns
`400`; a failed OAuth exchange returns `502`.

## Client dashboard and activity subscriptions

All endpoints in this section require a valid `rss_user_session` cookie. User
identity is taken from that session; clients cannot choose another user's ID
through these routes.

### Load dashboard

`GET /api/client/dashboard`

Runs the user's lifecycle checks (including notification and completed-credit
updates) and returns the dashboard payload. The main properties are:

- `user`: identity, cohort, preferences, weights, and current category credits.
- `rubric`: school and per-category maximum credits.
- `summary`: total score, category progress, target score, and evidence count.
- `subscriptions`: each subscription with event details, status, role, estimated
  or finalized points, and evidence metadata.
- `notifications`: unread count and recent notification items.
- `prg_prompts`: registration or completion confirmations that need the user's
  attention.

### Discover activities

`POST /api/client/discover`

Accepts an optional JSON object. The endpoint binds the recommendation run to
the logged-in user, ignores a supplied `persona_id`, and defaults to the current
UTC+7 time, MMR enabled, and `top_n: 24`.

The response contains `count` and `events`. Each event includes descriptive
fields (such as `event_id`, `title`, dates, location, topic, and format), rubric
and estimated-credit fields, recommendation score components (`gain`, `fit`,
`interested`, `urgency`), MMR selection/rank, and the user's subscription state
when one exists.

### Update user profile

`PATCH /api/client/profile`

Accepts an optional JSON object containing any of these fields:

| Field | Accepted shape | Behavior |
| --- | --- | --- |
| `username` | String | Trims and collapses whitespace; must be 2-64 characters, cannot be `ADMIN` for a non-admin user, and must be unique. |
| `start_year` | Integer-like value | Must be from 2000 through 2100. |
| `weights` | Array of 4 numbers | Clamps values at zero and normalizes to sum to 1; an all-zero array becomes four equal weights. |
| `preferred_topics` | Array | Converts entries to strings and removes blank entries. |
| `preferred_formats` | Array | Converts entries to strings and removes blank entries. |
| `default_coordinate` | String or null-like value | Trims the value; blank becomes `null`. |
| `credits` | Array of 5 values | Converts to non-negative integers. |

Array fields with the wrong type or length are ignored. Invalid `username` or
`start_year` values return `400`; a username already in use returns `409`.
Returns the refreshed dashboard payload (same structure as
`GET /api/client/dashboard`).

### Subscribe to an activity

`POST /api/client/subscriptions`

Request fields:

| Field | Required | Notes |
| --- | --- | --- |
| `event_id` | Yes | Converted to an integer. |
| `status` | No | `interested`, `registered`, `in_progress`, or `done`. If omitted, a new subscription defaults to `registered` when the event has no registration URL, otherwise `interested`. Existing status is retained when omitted. |
| `role` | No | Participant role; normalized by the credit-calculation logic. |
| `gain`, `fit`, `interested`, `urgency` | No | Optional score values, clamped to `[0, 1]` when numeric. `gain` is calculated if omitted or invalid. |

Example:

```json
{"event_id": 42, "role": "participant", "status": "interested"}
```

Success includes `ok`, `subscription_status`, `registration_url`, and the
refreshed `dashboard`. Missing `event_id` returns `400`; a missing or cancelled
event returns `404`.

### Update subscription lifecycle

`PATCH /api/client/subscriptions/{event_id}`

Accepts optional `status` and/or `role`. Valid statuses are `interested`,
`registered`, `in_progress`, and `done`. Setting status to `done` triggers
finalization of eligible credits.

Success returns `ok`, `finalized`, and the refreshed `dashboard`. Invalid status
returns `400`; an event the user is not subscribed to returns `404`.

### Remove a subscription

`DELETE /api/client/subscriptions/{event_id}`

Removes the current user's subscription and its stored evidence directory.
Returns `{"ok": true, "dashboard": ...}`. Removing a nonexistent subscription
does not produce a not-found response.

### Submit a fanpage

`POST /api/client/fanpages`

Requires a user session. Request:

```json
{"url": "https://www.facebook.com/example-page", "name": "Example Page"}
```

`url` must identify a Facebook fanpage; `name` is optional. Invalid URLs return
`400`. The response indicates whether the page was newly added or was already
tracked. A new page is passed to the scrape trigger, and submitted fanpages are
announced to connected clients.

## Evidence files

Evidence routes require a user session and an existing subscription for the
specified event. Files are limited to 10 MiB and accepted extensions are PDF,
PNG, JPG, and JPEG.

### Upload evidence

`POST /api/client/subscriptions/{event_id}/evidence`

Two upload forms are supported:

1. Raw file bytes as the request body. Supply the original filename through the
   `filename` query parameter or `X-Filename` header.
2. JSON with a base64-encoded file:

```json
{"filename": "certificate.pdf", "data_base64": "JVBERi0x..."}
```

For a data URL, the endpoint strips the prefix through the first comma.

Success returns `ok`, the new `file` metadata, `evidence_files`, and the
refreshed `dashboard`. Missing filename, unsupported extension, empty content,
or invalid base64 returns `400`; files over 10 MiB return `413`; no matching
subscription returns `404`.

### Preview/download evidence

`GET /api/client/evidence/{event_id}/{file_id}`

Returns the file bytes with a media type inferred from its extension. The file
must belong to the authenticated user's subscription. Missing subscription or
file returns `404`.

### Delete evidence

`DELETE /api/client/subscriptions/{event_id}/evidence/{file_id}`

Deletes the matching file, removes its metadata, and returns `ok`,
`evidence_files`, and the refreshed `dashboard`. A missing subscription returns
`404`.

## Notifications and email inbox

### Mark notifications read

`POST /api/client/notifications/read`

Request:

```json
{"notification_id": 123}
```

If `notification_id` is omitted, marks all notifications for the current user as
read. Returns `ok`, `unread_count`, and up to 50 recent `items`.

### Forward an event-related email

`POST /api/client/inbox`

The current route is declared in `client_controller.py` and accepts an optional
JSON object with:

| Field | Notes |
| --- | --- |
| `content` | Required non-blank email body; otherwise returns `400`. |
| `subject` | Optional; blank is treated as absent. |
| `sender` | Optional; blank is treated as absent. |
| `message_id` | Optional; blank is treated as absent. |

It associates the submission with the authenticated user's `user_id` and
returns `{"ok": true, "result": ...}`. Inbox and event updates are broadcast
when applicable.

### Connect and sync Gmail

`GET /api/client/gmail-status`

Requires a user session. Returns `connected` and `gmail_authorized` booleans
for the current Google session.

`POST /api/client/sync-gmail`

Requires a user session and a Google connection with Gmail access. Runs email
synchronization for the current user and returns the ingestion result. If
Gmail is not connected/authorized, returns `403` with `detail:
"gmail_not_connected"` and a `connect_url` for the Google authorization flow.
Upstream Gmail/synchronization failures return `502`.

### Connect and sync Outlook

All routes below require a user session.

`GET /api/client/outlook-status`

Returns `{"connected": true|false}` for the current Outlook session.

`POST /api/client/outlook/device-start`

Starts the Microsoft device-code sign-in flow. Returns `user_code`,
`verification_uri`, `expires_in`, `interval`, and `message`. Microsoft
authorization failures return `502`.

`POST /api/client/outlook/device-poll`

Polls the pending device flow. Returns a `status` such as `connected`,
`pending`, or `no_pending_flow`; terminal Microsoft errors include `detail`.
Microsoft communication failures return `502`.

`POST /api/client/sync-outlook`

Synchronizes Outlook email for the current user and returns the ingestion
result. If Outlook is not connected, returns `403` with
`{"detail": "outlook_not_connected"}`. Upstream or synchronization failures
return `502`.

## Recommendation and classification APIs

The `/api/client/...` routes in this section require a user session and bind
recommendation data to the logged-in user. The other routes are prototype/
inspection endpoints and do not declare user authentication.

### Client recommendation bootstrap

`GET /api/client/bootstrap`

Returns recommendation and rubric metadata using the authenticated user's
record as the preferred active user. The payload includes user/persona choices,
interest chips, weights and schedule/credit presets, group caps, MMR defaults,
embedding fields, reference-time presets, and candidate-pool statistics.

### Run a client recommendation

`POST /api/client/recommend`

Accepts the recommendation options described under
[`POST /api/recommendation/run`](#run-recommendation) below. The server forces
the logged-in database user, removes `persona_id`, and enables MMR by default
when no `mmr` object is supplied. This is an in-memory recommendation run; it
does not persist a calendar file.

Returns the full recommendation pipeline result. Invalid option values surfaced
as `ValueError` return `400`.

### Run client MMR selection

`POST /api/client/mmr`

Accepts recommendation options and binds the run to the logged-in user. The
server forces `mmr.enabled` to `true` and removes `persona_id`; other MMR
options may be supplied in the `mmr` object. Returns the full recommendation
result. Invalid option values return `400`.

### Run the client weekly planner

`POST /api/client/plan`

Accepts the weekly-planner options and binds the plan to the logged-in user.
The server ignores a supplied `persona_id` and may use the user's connected
Google Calendar. Returns the planner result. Invalid options return `400`; a
planner validation error includes `error` and `violations`.

### Recommendation learning profile

`GET /api/client/profile/learning`

Returns the logged-in user's persisted recommendation-learning profile.

`POST /api/client/behavior`

Records a recommendation interaction for the logged-in user. The server
overrides any supplied `user_id` with the session user. Accepts an optional
JSON object; invalid input returns `400`.

`POST /api/client/profile/reset`

Resets the logged-in user's learned recommendation weights to their declared
weights. Accepts an optional JSON object; the server binds the operation to the
session user. Invalid input returns `400`.

### Prototype bootstrap

`GET /api/bootstrap`

Returns the inspector bootstrap object: `embedder_status`,
`dual_branch_summary`, and `dual_branch_events`.

### List dual-branch events

`GET /api/dual-branch/events`

Returns `summary` and the database-sourced event list with classification
status, predicted criterion/group, top suggestion, branch agreement, review
reasons, and vector-routing details.

### Recommendation bootstrap

`GET /api/recommendation/bootstrap`

Returns recommendation configuration and pool metadata, including `active_user`,
`db_users`, `personas`, `interest_chips`, presets, MMR defaults, embedding fields,
and pool statistics. If a valid user cookie is present, that user is preferred;
otherwise the service chooses its default available user/persona. Authentication
is not required.

### Recommendation profile

`GET /api/recommendation/profile`

Returns the recommendation-learning profile for the optional `user_id` query
parameter (defaults to an empty value, interpreted by the service). This
prototype/inspection endpoint does not require a user session. Invalid values
return `400`.

### Inspect classification

`POST /api/classify`

Request example:

```json
{
  "title": "Community workshop",
  "description": "A workshop for students",
  "organizer": "Student Association",
  "format": ["workshop"],
  "role": "participant",
  "stage1_top_k": 2,
  "k1": 10,
  "k2": 10,
  "beta": 0.5,
  "alpha": 0.5
}
```

At least one of `title` or `description` is required. Optional inputs include
`organizer`, `format`, `role`, `post_id`, `use_cached_query`,
`sample_branch_vector`, `rubric_branch_vector`, `sample_stage1_vector`,
`sample_stage2_vector`, `rubric_stage1_vector`, and `rubric_stage2_vector`.
Vector profile names must be one of `title`, `title_description`, or
`title_description_format`. `use_cached_query` reuses a stored query embedding
when `post_id` has a cached vector for the requested profile.
`stage1_top_k` is clamped to 1-4; `k1` and `k2` to 1-30; `beta` and `alpha` to
0-1.

The response includes the formatted query and embedding status, parameters used,
reference-pool sizes, dual-branch classification details, and a Module 6 credit
estimate. Invalid input returns `400`.

### Run classification against database events

`POST /api/dual-branch/run`

Accepts an optional JSON object. Supported fields:

- Branch selection: `sample_branch`, `rubric_branch`, `sample_stage1`,
  `sample_stage2`, `rubric_stage1`, `rubric_stage2`.
- Run controls: `only_unclassified` (default `false`),
  `write_back_db` (default `true`), and `write_output_files` (default `true`).

Returns run status, source/database/algorithm details, selected branch vectors,
embedding and classification counts, updated category count, validation status,
and `dual_branch_events`.

`POST /api/dual-branch/run-db` accepts the same body and performs the same run,
but additionally returns the raw loaded batch as `events`.

### Signal-triggered classification refresh

`POST /api/signals/extraction-completed`

Accepts an optional JSON body, but the body is not used. Runs the database
classification pipeline with database and output-file writes enabled, then
returns:

```json
{"status": "ok", "signal_received": "...", "result": {...}}
```

This route itself triggers the refresh; it does not depend on a request body
containing event data.

### Run recommendation

`POST /api/recommendation/run`

Accepts an optional JSON object and executes the schedule, credit, scoring, and
MMR pipeline against the database-backed candidate pool. It is an inspection/
prototype route and does not require a user session. Common options include:

| Option | Purpose |
| --- | --- |
| `persona_id`, `user_id`, `use_db_user` | Select a demo persona or request database-backed user data. |
| `interest_chips`, `free_text` | Configure interest profile. |
| `weight_preset`, `custom_weights` or `weights` | Choose recommendation weights. |
| `pref_hours`, `max_budget_vnd`, `max_travel_min`, `strict_max_travel` | Set schedule and hard constraints. |
| `current_by_group`, `target_total`, `target_by_group`, `credit_preset` | Set credit ledger/targets. |
| `schedule_preset`, `schedule`, `home_address`, `home_campus` | Configure schedule, calendar, and travel context. |
| `reference_now` | ISO-8601 reference time for deadline calculations. |
| `participated_event_ids`, `hidden_event_ids` | Mark events as already completed or hidden. |
| `interest_calibration_mode`, `include_mandatory_demo` | Configure scoring calibration or include the synthetic mandatory demo event. |
| `mmr` | MMR selector settings. Flat compatibility options include `top_n`, `mmr_lambda`, `mmr_alpha_semantic`, `mmr_cosine_rescale_mode`, `mmr_enable_exploration_slot`, and `mmr_pin_mandatory`. |

The `schedule` object can include schedule preset/custom slots, busy intervals,
flexible intervals, `ics_text`, calendar items, and travel overrides. Exact
available preset IDs and MMR values are configuration-dependent; inspect the
bootstrap endpoints for current defaults and choices.

The response contains `pipeline_summary`, `profile_used`, Module 4 schedule and
Module 6 credit state, interest calibration, `mmr_selection`,
`selected_events`, `ranked_events`, and `dropped_events`. Invalid option values
surfaced as `ValueError` return `400`.

### Run recommendation MMR

`POST /api/recommendation/mmr`

Accepts the same general recommendation options as
`POST /api/recommendation/run`. This endpoint forces `mmr.enabled` to `true`,
then returns the full pipeline result. Invalid option values return `400`.

### Run prototype weekly planner

`POST /api/recommendation/plan`

Accepts the weekly-planner options described for the client planner, but does
not require authentication. When a matching user session and Google Calendar
connection are present, the planner can use that user's data and calendar;
otherwise it uses the supplied prototype options. Validation errors return
`400` with `error` and, for planner validation failures, `violations`.

### Recommendation learning profile actions

`POST /api/recommendation/behavior`

Records a prototype recommendation interaction. Accepts an optional JSON
object; invalid input returns `400`.

`POST /api/recommendation/profile/reset`

Resets the recommendation-learning profile specified by the request to its
declared weights. Accepts an optional JSON object; invalid input returns `400`.

### Benchmark runs

`GET /api/benchmark/runs`

Lists available recommendation benchmark runs.

`GET /api/benchmark/run`

Returns the selected benchmark report. The optional `run_id` query parameter
selects a run; invalid IDs return `400` and missing run data returns `404`.

### Prototype scoring

These scoring endpoints do not require a user session.

`GET /api/scoring/rules`

Returns the scoring rule version and source document, defaults, group caps,
criterion count, and criteria grouped by scope.

`POST /api/scoring/event`

Evaluates an event using its stored classification. Request fields include:
`event_id` (required), and optional `role`, `user_id`, `semester_id`,
`metadata_override`, and `counted_keys`. Missing `event_id` or other invalid
values return `400`.

`POST /api/scoring/complete`

Completes an event participation and updates the user's credits. The JSON
request requires `user_id` and `event_id`; optional fields are `role` (defaults
to `participant`) and `other_awards`. Invalid or missing required values return
`400`.

## Minimal cookie-based examples

Register or log in and retain the session cookie:

```sh
curl -i -c cookies.txt \
  -H "Content-Type: application/json" \
  -d '{"username":"student01","password":"example-password","start_year":2024}' \
  http://localhost:8000/api/auth/register
```

Then call a protected endpoint with that cookie:

```sh
curl -b cookies.txt http://localhost:8000/api/client/dashboard
```

The OpenAPI UI at `/docs` can also be used to inspect the FastAPI-generated
request and response schemas. Several endpoints accept generic JSON objects,
so their detailed option shapes are described above rather than enforced by a
dedicated Pydantic request model.