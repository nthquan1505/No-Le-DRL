## Existing Problems & Proposed Solutions

> Based on teacher feedback and codebase analysis. Status: **Implemented & Verified (42/42 tests passing)**.

---

### 1. The user's feeds still show past events (`end_date_time < current_date_time`)
- **Root Cause:** In `src/backend/client_controller.py` (`POST /api/client/discover`), `keep_ended = include_ended or bool(sem_filter)`. Because a semester filter (e.g., `HK1, 26-27`) is sent by default, `keep_ended` evaluates to `True` and bypasses `_is_event_ended(r, ref_now)`.
- **Proposed Solution:**
  - Decouple `include_ended` from `bool(sem_filter)` so selecting a semester still excludes ended events by default (`keep_ended = include_ended`).
  - Enforce `event_end_datetime >= now` (with `event_start_datetime` end-of-day / `reg_end_datetime` fallback when `event_end_datetime` is null) in both the SQL query, `_is_event_ended()`, and `src/recommendation/filter.py`.
  - Optionally add an explicit UI toggle (*"Hiển thị sự kiện đã kết thúc"*) in the Khám phá sidebar for users who want to view past events.
- **Required from you:** Nothing.

---

### 2. Users aren't allowed to follow/filter specific fanpages in the feeds
- **Proposed Solution:**
  - **Database:** Add a `user_followed_fanpages(user_id, fanpage_id, created_at)` table and ensure `events` reliably stores/resolves `fanpage_id` (or normalized `source_slug` backfilled from `sources`/`post_url`).
  - **Backend:** Add `GET /api/client/fanpages` (list active fanpages + `is_followed`), `POST` / `DELETE /api/client/fanpages/{fanpage_id}/follow`, and accept `fanpage_ids` and `followed_only` filters in `POST /api/client/discover`. Optionally boost followed fanpages in `src/recommendation/scoring.py`.
  - **Frontend (`client.html`, `client.js`):** Add a *"Fanpage / Nguồn"* multi-select filter and *"Chỉ hiện fanpage đang theo dõi"* toggle in the Khám phá sidebar, plus Follow/Unfollow buttons on event cards or a *"Quản lý Fanpage"* modal.
- **Required from you:** Nothing.

---

### 3. Consider merging the Plan tab with Schedule
- **Current State:** `src/frontend/client.html` separates `Kế hoạch` (`tab-plan`) and `Thời khóa biểu` (`tab-timetable`).
- **Proposed Solution:**
  - Merge both into a single **Thời khóa biểu & Kế hoạch** tab (reducing top navigation from 5 tabs to 4).
  - Keep the weekly calendar grid as the primary canvas (Google Calendar blocks + subscribed DRL events) with a collapsible side panel (or top drawer) for **Đề xuất kế hoạch tuần** (`POST /api/recommendation/plan`).
  - Overlay recommended plan events onto free calendar slots as dashed preview blocks with one-click *"Chấp nhận & Thêm vào lịch"*.
- **Decision:** Confirmed — remove the standalone `Kế hoạch` tab completely once merged into `Thời khóa biểu & Kế hoạch`.

---

### 4. Add 2 subsections to the feeds page for `interested` and `registered`/`in_progress` events
- **Proposed Solution:**
  - Add a sub-tab bar at the top of the **Khám phá** (`tab-discover`) page:
    1. **Khám phá / Đề xuất** — default active discovery feed
    2. **Quan tâm** (`status = 'interested'`) — quick CTA to open `registration_url` and mark as registered
    3. **Đã đăng ký / Đang diễn ra** (`status IN ('registered', 'in_progress')`) — countdown, schedule reminder, and quick status/evidence access
  - Populate from `subscription_status` already returned by `_format_event_for_client()` and `state.dashboard.subscriptions`, with live count badges on each sub-tab.
- **Required from you:** Nothing.

---

### 5. Add a first-time user manual / web tour guide
- **Proposed Solution:**
  - Bundle a lightweight, self-hosted tour library (e.g., **Driver.js** served locally to avoid external CDN dependency) or a small zero-dependency spotlight/popover module.
  - Define a 5–6 step guided tour: (1) Tổng quan ĐRL & Pet, (2) Khám phá & bộ lọc, (3) Quan tâm / Đăng ký sự kiện, (4) Thời khóa biểu & Google Calendar, (5) Minh chứng & Lịch sử, (6) Hồ sơ sở thích.
  - Persist `has_completed_tour` on `users` (plus `localStorage` fallback) so it triggers automatically once on first login, and add a *"Hướng dẫn sử dụng / Xem lại tour"* option in the user dropdown menu.
- **Required from you:** Nothing (optionally review/customize the Vietnamese tour copy).

---

### 6. Notifications are still in-web only; push via Zalo / Discord bot or Gmail SMTP
- **Current State:** `src/notification/service.py` only inserts into the `notifications` DB table, and `src/progress_tracking/tracker.py` only runs when the user logs in or opens the dashboard.
- **Proposed Solution:**
  - **Background Scheduler:** Run `check_user_progress()` periodically (every 15–30 minutes via `scheduler.py` / APScheduler) across users with active subscriptions so reminders fire even when the web app is closed.
  - **Pluggable Dispatcher (`src/notification/dispatcher.py`):** Dispatch newly created notifications with a delivery log table (idempotency & retry tracking):
    - **Gmail SMTP (Priority 1):** Send HTML emails via `aiosmtplib`/`smtplib` using the student's stored email.
    - **Discord Bot / Webhook (Priority 2):** Support personal Discord Webhook URLs (zero bot setup) and/or Discord Bot DMs via a `/link <code>` command.
    - **Zalo OA / Bot (Priority 3):** Integrate Zalo Official Account API if an approved OA is available.
  - **User Settings:** Add notification channel toggles and linking inputs in the *"Hồ sơ & Sở thích"* modal.
- **Required from you:**
  - **Chosen channel:** **Gmail SMTP** (credentials & `APP_BASE_URL` saved in local `.env`; Resend API key also saved in `.env` as optional fallback). Discord / Zalo OA deferred.

---

### 7. HTTP requests are enormous and rely on Internet connections; optimize web resources
- **Root Causes Identified:**
  1. **Pet animation loop (`src/frontend/client.js:912-923`):** `setInterval(..., 290)` reassigns `img.src = '/assets/pet/...'` ~3.5 times/second (>200 requests/minute when uncached).
  2. **External CDN dependencies:** Google Fonts (`fonts.googleapis.com` / `fonts.gstatic.com`) in `client.html`, `admin.html`, and `login.html`, plus external Facebook CDN event images (`images_url`).
  3. **Heavy payloads:** Admin loads `/api/events?limit=500` in one call, and client mutations return the full dashboard payload every time.
- **Proposed Solution:**
  - **Pet Sprite Sheet:** Combine the 32 PNG frames into a single **CSS Sprite Sheet** (or animated WebP) animated via CSS `background-position` + `steps()`, reducing hundreds of requests to **1 cached request**.
  - **Self-host fonts:** Bundle `Inter` `.woff2` files locally in `src/frontend/assets/fonts/` and remove all `fonts.googleapis.com` links.
  - **Image optimization:** Add `loading="lazy"` on event cards, optionally cache scraped thumbnails locally as compressed WebP with a local fallback placeholder.
  - **HTTP caching & compression:** Enable FastAPI `GZipMiddleware`, set `Cache-Control: public, max-age=31536000, immutable` on versioned static assets, and paginate heavy list endpoints.
- **Required from you:** Nothing.

---

### 8. Allow admin to login via Google account
- **Current State:** `src/backend/google_web.py` always creates/starts a student session and redirects to `/client/dashboard`; `admin_controller.py` only accepts `ADMIN_TOKEN`.
- **Proposed Solution:**
  - Add an admin email allowlist (`ADMIN_GOOGLE_EMAILS` env var) and/or a `role` column on `users`.
  - In `/auth/google/callback`, verify `email_verified == True`; if the email is in the admin allowlist (or `is_admin_user(user)` is `True`), also call `start_admin_session(response, user_id=user.user_id)`.
  - Pass an optional `mode=admin` flag through OAuth `state` so **"Đăng nhập Admin bằng Google"** on `login.html` redirects directly to `/admin` (rejecting non-allowlisted emails with `403`). Keep `ADMIN_TOKEN` as a fallback.
- **Decision & Config:**
  - `ADMIN_GOOGLE_EMAILS` configured in local `.env`.
  - Keep existing `ADMIN_TOKEN` login alongside Google Admin login.
  - Ensure admin email(s) are listed as Test Users in Google Cloud Console if OAuth is in Testing mode, and that the redirect URI is whitelisted.

---

### 9. Received mail inboxes sent to admin are not moderated
- **Current State:** `src/backend/inbox_controller.py` writes ingested emails directly into live `events`, and Admin Tab 3 (`Hộp thư`) is view-only.
- **Proposed Solution:**
  - **Moderation Status:** Add `moderation_status` (`'pending' | 'approved' | 'rejected'`) to `events` (or a staging table). Student-submitted/synced emails default to `'pending'`; admin-scraped/created events default to `'approved'`.
  - **Visibility Guard:** Filter `WHERE moderation_status = 'approved'` in student feeds (`POST /api/client/discover`) and public event endpoints.
  - **Admin Moderation UI & API:** Add `POST /api/admin/inbox/{id}/approve` and `POST /api/admin/inbox/{id}/reject` (plus edit-before-approve). In Admin Tab 3, add a **"Chờ duyệt"** queue with raw email preview, extracted fields, and **Duyệt / Sửa & Duyệt / Từ chối** actions.
- **Decision:** Confirmed — hold **all** received/synced emails as `pending` until moderated by an admin.

---

### 10. Add a progress bar for the scraper in the admin page
- **Current State:** `POST /api/admin/refetch-extract` runs all fanpages in one synchronous HTTP request and only broadcasts start/end text over WebSocket.
- **Proposed Solution:**
  - **Backend:** Track scrape job progress (`job_id`, `total_fanpages`, `completed_fanpages`, `current_fanpage`, `stage`: `scraping | extracting | syncing`, `posts_fetched`, `events_found`, `errors`, `percent`), emit structured `scrape_progress` events over `/ws`, and expose `GET /api/admin/scrape-status` so page refreshes restore the active bar.
  - **Frontend:** Add a progress bar component inside `.admin-scrape-banner` (`admin.html`, `admin.js`) updated live via `connectAdminWebSocket()`.
- **Required from you:** Nothing.

---

### 11. Add criteria for admin's manual classifications
- **Current State:** `admin.js` only lists top-level groups `1..5` in `#adminManualCategorySelect`, even though `PATCH /api/admin/events/{event_id}` already supports criterion codes like `1.6` or `3.2` and `data/raw/rubric.yaml` already defines all criteria.
- **Proposed Solution:**
  - **Backend:** Add `GET /api/admin/rubric-criteria` (cached from `data/raw/rubric.yaml`) returning groups `1..5` with their sub-criteria (`ref`, `name`, `default_points`, `scope_note`, `event_matchable`).
  - **Frontend:** Replace the flat 5-option `<select>` in the Admin Event Modal with a cascading two-level selector (Mục `1–5` → Tiêu chí chi tiết e.g. `1.6`, `3.2`, ...) or grouped `<optgroup>` combobox, showing the criterion description and auto-previewing `min_credit`.
- **Required from you:** Nothing (uses existing `data/raw/rubric.yaml`).

---

### 12. Users can mark events completed and earn credit without registering or before `end_date_time`
- **Root Cause:** `POST /api/client/subscriptions` accepts `status = "done"` on creation, and `PATCH /api/client/subscriptions/{event_id}` allows transitioning from any status (including `interested`) to `done` at any time before `event_end_datetime`.
- **Proposed Solution:**
  - **Backend Enforcement:**
    1. Reject `status = "done"` in `POST /api/client/subscriptions` (only allow `interested` or `registered`).
    2. In `PATCH /api/client/subscriptions/{event_id}`, **strictly require current status to be `in_progress`** (meaning the user registered beforehand and the event has started/entered `in_progress`) before allowing transition to `done`.
    3. Require `now >= event_end_datetime` (or `event_start_datetime + DEFAULT_EVENT_DURATION_HOURS` fallback if `event_end_datetime` is null) before allowing `in_progress -> done`.
    4. Enforce the same `now >= event_end_datetime` guard inside `finalize_completed_subscriptions()` as defense-in-depth.
  - **Frontend (`client.js`):** Disable/hide the *"Hoàn thành"* button unless the user's status is `in_progress` **and** `now >= event_end_datetime`, with a tooltip explaining why.
- **Decision:** Confirmed — users must register first; only allow completion via `in_progress -> done` after `event_end_datetime`.

---

## Summary: Configuration & Finalized Decisions

### A. Credentials & `.env` Variables (All Configured)
| Problem | Variable / Item | Status | Notes |
|---|---|---|---|
| **#6 (Gmail SMTP)** | `SMTP_USER`, `SMTP_PASS`, `APP_BASE_URL` | **Configured in `.env`** | Gmail App Password + optional `RESEND_API_KEY` fallback. |
| **#8 (Admin Google Login)** | `ADMIN_GOOGLE_EMAILS` | **Configured in `.env`** | Keeps existing `ADMIN_TOKEN` login as fallback. |

### B. Finalized Product Decisions
1. **#3 (Plan + Schedule):** Confirmed — remove the standalone `Kế hoạch` tab after merging into `Thời khóa biểu & Kế hoạch`.
2. **#6 (Notification Channel):** Confirmed — **Gmail SMTP**.
3. **#8 (Admin Auth):** Confirmed — Google login via `ADMIN_GOOGLE_EMAILS` + keep existing `ADMIN_TOKEN` login.
4. **#9 (Email Moderation):** Confirmed — hold **all** received/synced emails as `pending` until moderated by admin.
5. **#12 (Completion Rule):** Confirmed — users must register first; only allow completion via `in_progress -> done` after `event_end_datetime`.
