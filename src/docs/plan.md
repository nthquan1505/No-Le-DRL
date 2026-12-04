# Phase Two Plan: Wire CT-UI to the Backend

## Goal

Turn the Phase One static CT-UI prototype into a working, cookie-authenticated
student frontend. Keep the existing HTML/CSS presentation as the baseline,
connect each screen and popup to the documented FastAPI endpoints, and provide
clear loading, empty, success, and error states.

The implementation must be detailed against the current API contract in
[`backend-api-endpoints-user.md`](./backend-api-endpoints-user.md). Inspect the
live response construction in the relevant controllers when the document does
not specify an exact field name or request shape. Do not guess payload fields
or invent endpoint parameters.

## Current State and Relevant Files

- The nine CT-UI templates are in `src/frontend/`: login, register, dashboard,
  discover, history, interested, notifications, activity detail, and evidence
  manager.
- The templates are currently presentation-only. Their forms/controls are
  static, and the CT-UI templates do not load a JavaScript file.
- `src/frontend/client.js` belongs to the existing client UI. Do not replace it
  or add the new behavior to it; isolate this pass in a new
  `src/frontend/ct-ui.js`.
- `src/backend/page_controller.py` serves the CT-UI HTML, CSS, and assets. Add
  a route for `/ct-ui.js` there so the shared script is served from the same
  origin as the API.
- `src/backend/auth_controller.py` and `src/backend/client_controller.py`
  implement auth and student workflows. `src/backend/recommendation_controller.py`
  implements recommendation/bootstrap workflows.
- The page endpoints are mounted on the main FastAPI application in
  `server.py`; do not create a separate frontend server or change API route
  prefixes.

## Scope and Decisions

### Included

- Login, registration, logout, and session-aware navigation.
- Dashboard data loading and rendering.
- Discover recommendations, client-side search/filter/pagination over the
  returned results, and activity detail.
- Interested activities and subscription create/remove actions.
- History, category totals, evidence manager, evidence upload/preview/delete.
- Notification rendering and marking one notification or all notifications
  read.
- Wiring navigation, forms, buttons, filters, and popup close controls that
  exist in the Phase One screens.
- Small markup changes needed for semantics, stable selectors, and dynamic
  content, while keeping the existing Figma-inspired layout and shared styles.

### Not included

- Changes to the backend API, database schema, authentication model, or
  recommendation algorithm.
- Using the inspection-only classification/recommendation endpoints as the
  student UI API.
- Replacing the frontend with a framework or adding a JavaScript dependency.
- Making presentation-only controls appear to work when the documented API
  cannot support them. Such gaps must be surfaced, not silently simulated.

### Contract and behavior decisions

- Use same-origin `fetch` calls with the HTTP-only session cookies. Do not store
  credentials, session cookies, or bearer tokens in JavaScript storage.
- Treat the API as the source of truth for scores, subscriptions, evidence,
  recommendations, and notifications. Remove hard-coded sample values after
  each section has a working data binding.
- Use `GET /api/client/dashboard` as the canonical source for the current
  student and their dashboard, subscriptions, evidence metadata, and recent
  notifications. Use the exact property names returned by the implementation.
- `POST /api/client/discover` is the student-facing discovery endpoint. Start
  with an empty JSON object (`{}`) and only add documented/verified options.
  Until a filter request shape is confirmed, search, sorting, and pagination
  operate on the results already returned by the API.
- The API does not document year/semester query parameters for the dashboard.
  Keep the History year/semester controls as client-side filters over loaded
  subscription dates; do not send invented parameters.
- The registration template has an email field, but the documented registration
  request accepts only `username`, `password`, and optional `start_year`
  (default `2024`). Do not send email or imply that it was saved. For this
  API-only phase, make the email field visibly unavailable (disabled with a
  short explanation) unless the backend contract is deliberately extended in
  a separate task.
- Password confirmation is client-side validation only. Omit it from the
  request. Omit `start_year` to use the documented backend default unless a
  start-year input is explicitly added and validated.
- `DELETE /api/client/subscriptions/{event_id}` also removes the subscription's
  evidence directory. Confirm before deleting a subscription; never trigger
  this endpoint merely by opening a page or popup.
- Keep the Activity Detail and Evidence Manager as their existing direct
  preview routes, passing the selected event through same-tab `sessionStorage`
  and a URL `event_id` query parameter. Store only non-sensitive display data.
  Use the dashboard/discover response to rehydrate on refresh when possible;
  show an explicit unavailable state if an event cannot be restored.
- The primary application supports a user and an admin role. After successful
  login, route a user to `/client` and an admin to `/admin`; do not route an
  admin into the student-only pages.

## API-to-UI Mapping

| UI flow | Endpoint(s) | Integration notes |
| --- | --- | --- |
| Login | `POST /api/auth/login` | Send `username` and `password`; handle `401`; role determines post-login destination. |
| Registration | `POST /api/auth/register` | Send `username` and `password`; optionally send a validated `start_year`. Do not send password confirmation or unsupported email. Handle `409` and `422`. |
| Session check | `GET /api/auth/me` | Public/optional-auth endpoint. On protected pages, redirect unauthenticated users to `/login` with a safe local return path. |
| Logout | `POST /api/auth/logout` | No body. Clear transient frontend state and navigate to `/login`. |
| Dashboard | `GET /api/client/dashboard` | Render identity, score summary, category progress, target, subscriptions, evidence counts, notifications, and prompts from the response. |
| Discover page | `POST /api/client/discover` | Send JSON `{}` initially. Render `count` and `events`; use response event objects for detail and subscription actions. |
| Interest/profile controls | `GET /api/client/bootstrap`, `PATCH /api/client/profile` | Use bootstrap values only where needed. Patch only supported fields such as `preferred_topics`, `preferred_formats`, or `weights`; handle the returned refreshed dashboard. |
| Add/record activity | `POST /api/client/subscriptions` | Send required `event_id`. Use documented `status`/`role` only when the UI has a corresponding choice. Respect the returned `subscription_status`, `registration_url`, and refreshed dashboard. |
| Change activity status | `PATCH /api/client/subscriptions/{event_id}` | Use only for an explicit lifecycle action; valid statuses are `interested`, `registered`, `in_progress`, and `done`. |
| Remove interested activity | `DELETE /api/client/subscriptions/{event_id}` | Confirm first because the endpoint deletes the subscription and its evidence directory. |
| Evidence upload | `POST /api/client/subscriptions/{event_id}/evidence` | Prefer raw `File` bytes with the original filename in the `filename` query parameter. Do not JSON-encode the file. |
| Evidence preview | `GET /api/client/evidence/{event_id}/{file_id}` | Fetch with same-origin credentials; open/download the returned bytes and revoke any generated object URL when finished. |
| Evidence delete | `DELETE /api/client/subscriptions/{event_id}/evidence/{file_id}` | Confirm, then refresh the evidence list from the response. |
| Notification read | `POST /api/client/notifications/read` | Send `{"notification_id": id}` for one item; omit the ID to mark all read. Update unread count/items from the response. |
| Optional recommendation presets | `GET /api/client/bootstrap` | Use only if the UI needs the documented interest chips, presets, or MMR defaults. Do not call prototype inspector routes for ordinary student pages. |

Do not wire the student pages to `POST /api/classify`,
`POST /api/dual-branch/run`, `POST /api/recommendation/run`, or
`POST /api/recommendation/mmr`; these are inspection/prototype routes, not the
documented student-facing workflow. Do not use the duplicate
`POST /api/client/inbox` route; no Phase One screen submits email.

## Implementation Sequence

### 1. Confirm API payload shapes

1. Read the corresponding entries in
   [`backend-api-endpoints-user.md`](./backend-api-endpoints-user.md).
2. Inspect the response assembly in `src/backend/client_controller.py` and
   `src/backend/recommendation_controller.py`, especially the dashboard,
   discover, subscription, evidence, and notification payloads.
3. Use `/docs` or a local authenticated request to record representative
   dashboard and discover responses. Identify exact names for event IDs,
   criterion/group, date/time, URLs, subscription status, points, and evidence
   metadata before writing DOM bindings.
4. If a necessary operation or field is absent from both the API docs and
   implementation, document it as a blocker rather than inventing a contract.

### 2. Add the shared frontend entry point

1. Create `src/frontend/ct-ui.js` as a dependency-free vanilla JavaScript
   module. Keep functions small and separated by concern:
   - `apiRequest()` for same-origin requests, JSON serialization, response
     parsing, and non-2xx errors.
   - page initialization based on `location.pathname` or an explicit
     `data-page` attribute.
   - shared session guard, navigation, loading/error display, and safe DOM
     rendering helpers.
   - page-specific handlers for auth, dashboard/discover, subscriptions,
     evidence, and notifications.
2. Add `GET /ct-ui.js` to `page_controller.py`, returning JavaScript with the
   correct media type and a clear 404 if the file is absent, following the
   existing `/ct-ui.css` route pattern.
3. Load `/ct-ui.js` with `defer` from all nine CT-UI templates. Do not load it
   from `admin.html`, and do not change `/client.js`.
4. Use `textContent` and DOM element creation for API-provided values. Do not
   insert event/user/API content using `innerHTML`.
5. Ensure fetch requests use `credentials: "same-origin"`. Send
   `Content-Type: application/json` only for JSON bodies; do not set it for
   raw evidence bytes.

### 3. Wire authentication

1. Convert login and registration fields into semantic forms with stable
   `name` attributes, labels, appropriate input types, and submit handlers.
   Remove `readonly` from fields intended to accept input.
2. Login: validate non-empty username/password; call
   `POST /api/auth/login`; redirect by the returned role; show a concise error
   for invalid credentials and preserve the entered username.
3. Registration: validate username/password, password confirmation, and any
   active fields; call `POST /api/auth/register`. Show field/form errors for
   account conflict and schema validation. Do not expose server tracebacks.
4. Session guard: on `/client`, `/discover`, `/history`, `/interested`,
   `/notifications`, `/activity-detail`, and `/evidence-manager`, call
   `GET /api/auth/me` before rendering protected data. If unauthenticated,
   navigate to `/login?next=<encoded-local-path>`. Accept `next` only when it
   is a same-origin path from the supported student routes; reject external or
   protocol-relative URLs.
5. Logout: wire the account menu action to `POST /api/auth/logout`, then clear
   page-local and `sessionStorage` event context and navigate to `/login`.
6. Prevent a logged-in user from remaining on login/register after successful
   authentication; offer a clear path to the appropriate page.

### 4. Wire dashboard, discovery, and activity detail

1. Dashboard (`/client`):
   - Load `GET /api/client/dashboard`.
   - Bind the user name/cohort, current score, category points/maxima,
     target/progress, and any prompts to the existing dashboard elements.
   - Render an explicit loading state, a retryable error state, and an
     appropriate empty state; do not silently keep sample values after failure.
2. Discover (`/discover`):
   - Load recommendations with `POST /api/client/discover` and `{}` initially.
   - Render event cards from `events`; show the returned count and empty state.
   - Implement search, selected interest filters, sort/recommendation choices,
     and pagination against the currently loaded results unless the verified
     endpoint contract supports server-side options.
   - Persist changed profile preferences through `PATCH /api/client/profile`
     using supported shapes. Do not send the UI's display labels as IDs unless
     they match the values returned by bootstrap/API data.
   - On “Xem chi tiết”, store the selected event object in
     `sessionStorage` and navigate to `/activity-detail?event_id=...`.
3. Activity Detail (`/activity-detail`):
   - Populate title, organizer, dates, location, description, points/criterion,
     source link, registration link, and poster only from fields verified in the
     response. Hide or disable links when the corresponding URL is absent.
   - Close returns to the previous same-origin page, with `/discover` as a
     safe fallback.
   - The registration action calls `POST /api/client/subscriptions` with the
     selected `event_id`. Respect the backend's default status behavior:
     an event with a registration URL defaults to `interested`; one without it
     defaults to `registered`. Use the returned URL/status to update the UI.
   - Open external source/registration URLs in a new tab with
     `rel="noopener noreferrer"`; do not navigate to untrusted script/data
     schemes.

### 5. Wire interested activities and history

1. Load the dashboard and derive the Interested list from subscriptions whose
   returned status is `interested`. Use the actual backend subscription status
   rather than a separate browser-only list.
2. Implement search/filter locally over loaded subscriptions. The
   “Bỏ quan tâm” action must confirm, call
   `DELETE /api/client/subscriptions/{event_id}`, then replace page state from
   the refreshed dashboard in the response.
3. History (`/history`):
   - Render score/category totals and activity rows from the dashboard's
     subscriptions and summary.
   - Group rows by the verified rubric/category field; display event dates,
     lifecycle status, finalized/estimated points, and evidence count from the
     response.
   - Implement year/semester and text search as client-side filters on loaded
     data unless a documented server filter is found.
   - Wire the evidence-view/manage controls to
     `/evidence-manager?event_id=...`, passing selected non-sensitive event
     context through `sessionStorage`.
   - Wire “Xuất hồ sơ minh chứng” only if an export format/endpoint exists. No
     export endpoint is documented; until one exists, keep the action disabled
     with an explanation rather than fabricate a download.

### 6. Wire evidence manager and notifications

1. Evidence Manager:
   - Resolve `event_id` from the URL and load the subscription/evidence metadata
     from the dashboard response. Render an explicit missing-event state if it
     cannot be resolved.
   - Render the actual evidence list, filenames, file type/size/date metadata,
     preview controls, delete controls, and empty state.
   - Accept only PDF, PNG, JPG, and JPEG; enforce the documented 10 MiB
     maximum in the UI for immediate feedback while treating server validation
     as authoritative.
   - Upload one file at a time as raw bytes with its original filename; update
     from the server response and show upload errors (`400`, `404`, `413`).
   - Preview by fetching the authenticated evidence URL, rendering/opening the
     returned blob, and revoking object URLs when closed.
   - Confirm file deletion, call the documented DELETE endpoint, then refresh
     the list from its response.
   - Close returns to the previous same-origin page, with `/history` as a safe
     fallback.
2. Notifications:
   - Render the dashboard's recent notification items and unread count.
   - Preserve the designed expand/collapse behavior locally.
   - When an item is marked/read/opened, call
     `POST /api/client/notifications/read` with its ID; if the UI offers a
     “mark all read” action, omit the ID. Update the count and items from the
     response instead of only changing the icon locally.
   - Do not claim to show older/paginated notifications: the documented
     dashboard endpoint supplies recent items and no notification-list
     endpoint is documented.

### 7. Common UX and error handling

- Show loading feedback for every initial API fetch and action that can take
  noticeable time; disable duplicate submits while a request is pending.
- Preserve form values after recoverable failures. Show success feedback only
  after a successful response.
- Parse FastAPI JSON `detail` messages where safe. Map expected statuses:
  - `401`: invalid login or expired/absent user session; protected pages return
    to login.
  - `409`: registration conflict.
  - `400` / `422`: validation/request feedback.
  - `404`: stale event/subscription/file; refresh the current data and explain
    the item is no longer available.
  - `413`: evidence file exceeds the server limit.
  - Other non-2xx/network failures: visible retryable error.
- Do not catch and ignore unexpected errors, convert failed requests to empty
  success states, or leave stale hard-coded sample content visible as if it
  were live.
- Render empty states separately from failed loads.
- Use semantic forms/buttons/links, keyboard-operable dialogs, accessible
  labels, and `aria-live` regions for errors/status messages.

## Verification Plan

### Static checks

- Confirm every intended CT-UI page loads `/ct-ui.js` and the page controller
  serves it with a JavaScript media type.
- Run `node --check src/frontend/ct-ui.js` if Node is available; do not add a
  build system solely for this check.
- Check that all API requests target documented same-origin paths, all
  interactive controls have handlers, and no secret/session data is written to
  local/session storage.
- Confirm `src/frontend/client.js` and backend API behavior remain unchanged.

### Manual end-to-end checks

Run the app from the repository root using the local project environment:

```powershell
.\.venv\Scripts\python.exe main.py serve --host 127.0.0.1 --port 8000 --no-scrape
```

Use `/docs` or a test account to verify these flows:

1. Register with valid and invalid data; confirm password confirmation is
   client-side only, email is not submitted, and duplicate username errors are
   visible.
2. Log in with valid/invalid credentials; confirm cookie session survives page
   navigation/reload; confirm protected page redirects when logged out.
3. Log out; verify both session cookies are cleared and protected routes return
   to login. Test admin-role routing separately if an admin account is
   available.
4. Load dashboard and verify live summary/categories replace all sample values.
5. Load discover, search/filter/page through the returned results, open detail,
   close it, and create a subscription; verify duplicate/past/stale response
   handling.
6. Verify interested items derive from subscription status and deletion
   requires confirmation and refreshes the UI.
7. Verify History categories, totals, dates, status, and evidence counts match
   the dashboard payload; test year/semester filters without unsupported API
   parameters.
8. Upload a valid evidence file; reject unsupported and oversized files;
   preview/download and delete evidence; refresh and verify server state.
9. Read one notification and all notifications, verifying the server's unread
   count is reflected.
10. Repeat key pages at desktop and mobile widths; check navigation, dialogs,
    loading/error/empty states, and no horizontal overflow.

## Completion Criteria

- All seven main screens and both popup routes use live data or clearly
  communicate unavailable/unsupported features.
- User sessions are cookie-based and no credentials/tokens are persisted by
  frontend code.
- Mutations update the UI from server responses and handle documented errors.
- Evidence upload/preview/delete and subscription deletion respect limits and
  destructive-action confirmation.
- No unsupported API fields, routes, or behavior have been invented.
- The implementation remains vanilla HTML/CSS/JavaScript and leaves the
  existing `client.js` and backend behavior intact.