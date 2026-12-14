# Notification (`NTF`) Module — Technical Specification

## 1. Executive Summary & Module Scope

This document specifies the **NTF (Notification)** module located in `src/notification/`. Its responsibility is to centralize all creation, formatting, idempotency enforcement, and read-state management of user notifications persisted in the `notifications` table of `drl_database.db`.

`NTF` serves **two distinct upstream producers**:
1. **Extraction (`EXT` — `src/extraction/pipeline.py`)**: Called **once per extraction batch** with a list of updated or cancelled `event_id`s. `NTF` queries `event_subscription` for every `user_id` subscribed to each event and creates `"update"` or `"cancellation"` notifications for all affected subscribers.
2. **Progress Tracking (`PRG` — `src/progress_tracking/tracker.py`)**: Called per milestone with `(user_id, event_id, notif_type)` when a user's subscribed event reaches a lifecycle milestone (`reminder_reg`, `missed_registration`, `reminder_attend`, `reminder_event_start`, `reminder_evidence`, `missed_event`). `NTF` idempotently inserts a notification record for that user.

---

## 2. Architecture & Design Pack

### 2.1. System-Context Diagram

```mermaid
flowchart LR
    EXT["EXT Pipeline<br/>(src/extraction/pipeline.py)"] -->|"1x/batch: notify_events_changed(event_ids)"| NTF["NTF Module<br/>(src/notification)"]
    PRG["PRG Tracker<br/>(src/progress_tracking/tracker.py)"] -->|"notify_milestone_reminder(user_id, event_id, type)"| NTF
    DSH["Client Controller<br/>(src/backend/client_controller.py)"] -->|"get_user_notifications / mark_notifications_read"| NTF
    NTF -->|"SELECT event_subscription / events"| DB[("drl_database.db")]
    NTF -->|"INSERT / UPDATE notifications"| DB
```

### 2.2. Component Diagram

```mermaid
flowchart TB
    subgraph NTF_PKG["src/notification/"]
        INIT["__init__.py<br/>Public API Facade"]
        TYPES["NotificationType<br/>Canonical Type Constants"]
        FMT["format_event_change_content()<br/>format_milestone_content()"]
        BATCH["notify_events_changed()<br/>EXT Batch Fan-Out"]
        SINGLE["notify_milestone_reminder()<br/>PRG Idempotent Sender"]
        READ["get_user_notifications()<br/>mark_notifications_read()"]
        INIT --> TYPES
        INIT --> BATCH
        INIT --> SINGLE
        INIT --> READ
        BATCH --> FMT
        SINGLE --> FMT
    end

    DBM["database.DRLDatabaseManager"]
    BATCH --> DBM
    SINGLE --> DBM
    READ --> DBM
```

### 2.3. Sequence / Data-Flow Diagram (Dual Producer Flows)

```mermaid
sequenceDiagram
    autonumber
    participant EXT as EXT (pipeline.py)
    participant PRG as PRG (tracker.py)
    participant NTF as NTF (service.py)
    participant DB as drl_database.db

    Note over EXT,DB: Flow A — Batch Event Update / Cancellation (called once per batch)
    EXT->>NTF: notify_events_changed([e1, e2], changed_fields_by_event={...})
    loop For each unique event_id
        NTF->>DB: SELECT event_id, title, is_cancelled FROM events WHERE event_id = ?
        NTF->>DB: SELECT user_id FROM event_subscription WHERE event_id = ?
        loop For each subscribed user_id
            NTF->>DB: INSERT INTO notifications (user_id, type, content, event_id, is_read=0, created_at)
        end
    end
    NTF-->>EXT: {e1: count1, e2: count2}

    Note over PRG,DB: Flow B — Single-User Milestone Reminder (idempotent)
    PRG->>NTF: notify_milestone_reminder(user_id, event_id, notif_type, existing_keys)
    alt (event_id, notif_type) already exists
        NTF-->>PRG: None (skipped)
    else Not yet sent
        NTF->>DB: INSERT INTO notifications (user_id, type, content, event_id, is_read=0, created_at)
        NTF-->>PRG: notification_id
    end
```

### 2.4. Key Schemas & Data Models

#### `notifications` Table Contract

| Column | Type | Semantics |
| :--- | :--- | :--- |
| `notification_id` | `INT` (PK, auto-increment) | Unique notification identifier. |
| `user_id` | `TEXT` (FK → `users.user_id`) | Target recipient user ID (`ON DELETE CASCADE`). |
| `type` | `TEXT` | Canonical `NotificationType` string. |
| `content` | `TEXT` | Localized Vietnamese notification message. |
| `event_id` | `INT` (FK → `events.event_id`, nullable) | Related event ID (`ON DELETE SET NULL`; kept valid via `events.is_cancelled = 1`). |
| `is_read` | `BOOL` | `0` / `False` on creation; updated to `1` / `True` via `mark_notifications_read()`. |
| `created_at` | `TEXT` | ISO-8601 UTC+7 (`Asia/Ho_Chi_Minh`) creation timestamp. |

#### `NotificationType` Catalog & Vietnamese Message Templates

| Constant | `type` String | Producer | Idempotency Rule | Vietnamese Content Template |
| :--- | :--- | :--- | :--- | :--- |
| `EVENT_UPDATE` | `"update"` | `EXT` | Not deduplicated (each distinct update notifies subscribers) | `Sự kiện "{title}" vừa cập nhật thông tin: {vietnamese_field_labels}.` (mapped via `EVENT_FIELD_LABELS_VI` / `translate_event_fields_vi()`) |
| `EVENT_CANCELLATION` | `"cancellation"` | `EXT` | Triggered once when `events.is_cancelled` transitions `0 -> 1` | `Sự kiện "{title}" đã có thông báo tạm hoãn hoặc hủy tổ chức.` |
| `REMINDER_REG` | `"reminder_reg"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Sự kiện '{title}' đã mở cổng đăng ký. Hãy hoàn tất biểu mẫu trước hạn chót!` |
| `MISSED_REGISTRATION` | `"missed_registration"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Bạn đã bỏ lỡ hạn đăng ký sự kiện '{title}'. Nếu bạn đã đăng ký nhưng quên cập nhật, hãy cập nhật lại trạng thái tham gia.` |
| `REMINDER_ATTEND` | `"reminder_attend"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Sự kiện '{title}' sắp diễn ra trong vòng 24 giờ tới ({location}). Hãy chuẩn bị tham dự!` |
| `REMINDER_EVENT_START` | `"reminder_event_start"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Sự kiện '{title}' đã bắt đầu ({location}). Đừng quên tham dự và điểm danh!` |
| `REMINDER_EVIDENCE` | `"reminder_evidence"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Sự kiện '{title}' đã kết thúc. Hãy xác nhận hoàn thành và cập nhật minh chứng để được tính điểm rèn luyện!` |
| `MISSED_EVENT` | `"missed_event"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Sự kiện '{title}' đã kết thúc nhưng trạng thái của bạn chưa được cập nhật tham dự. Nếu bạn đã tham gia, hãy cập nhật trạng thái và minh chứng.` |
| `MANDATORY_DEADLINE_WARNING` | `"mandatory_deadline_warning"` | `PRG` | Idempotent per `(user_id, event_id, type)` | `Cảnh báo bắt buộc: '{title}' sắp hết hạn...` *(emailed)* |
| `SEMESTER_SUMMARY_REMINDER` | `"semester_summary_reminder"` | `PRG` | Idempotent per `(user_id, semester)` (`event_id = NULL`) | `Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây.` (`đây` linked to `/client/summary` in UI & HTML email; *emailed*) |
| `SEMESTER_LOW_SCORE_WARNING` | `"semester_low_score_warning"` | `PRG` | Idempotent per `(user_id, semester)` (`event_id = NULL`) | `Sắp hết học kì, bạn cần tham gia thêm hoạt động để đạt mục tiêu điểm rèn luyện.` *(emailed)* |

#### Email Dispatch Whitelist (`src/notification/dispatcher.py`)
Only **5 notification types** are dispatched via Gmail SMTP (`EMAIL_ALLOWED_NOTIFICATION_TYPES`):
- `"update"`, `"cancellation"`, `"mandatory_deadline_warning"`, `"semester_summary_reminder"`, and `"semester_low_score_warning"`.
- All other types remain in-app (`notifications` table & dashboard bell only).

### 2.5. Core Algorithm Pseudocode

```text
FUNCTION notify_events_changed(event_ids, db, notif_type=None, changed_fields_by_event=None, now_dt=None):
    unique_ids <- deduplicate_preserve_order(event_ids)
    counts <- {}
    FOR EACH eid IN unique_ids:
        ev <- SELECT event_id, title, is_cancelled FROM events WHERE event_id = eid
        IF ev is NULL:
            counts[eid] <- 0
            CONTINUE
        resolved_type <- notif_type OR ("cancellation" IF ev.is_cancelled ELSE "update")
        content <- format_event_change_content(ev.title, resolved_type, changed_fields_by_event[eid])
        subs <- SELECT user_id FROM event_subscription WHERE event_id = eid
        created <- 0
        FOR EACH sub IN subs:
            nid <- INSERT INTO notifications (sub.user_id, resolved_type, content, eid, False, now_iso)
            IF nid is NOT NULL:
                created <- created + 1
        counts[eid] <- created
    RETURN counts

FUNCTION notify_milestone_reminder(user_id, event_id, notif_type, db, event_row=None, existing_keys=None):
    IF existing_keys is NOT NULL:
        IF (event_id, notif_type) IN existing_keys:
            RETURN None
    ELSE:
        IF EXISTS(SELECT 1 FROM notifications WHERE user_id=user_id AND event_id=event_id AND type=notif_type):
            RETURN None

    ev <- event_row OR SELECT event_id, title, location, is_online FROM events WHERE event_id = event_id
    content <- format_milestone_content(ev.title, notif_type, ev.location, ev.is_online)
    nid <- INSERT INTO notifications (user_id, notif_type, content, event_id, False, now_iso)
    IF nid is NOT NULL AND existing_keys is NOT NULL:
        ADD (event_id, notif_type) TO existing_keys
    RETURN nid
```

### 2.6. Module File Catalog & Interface Contracts

| File Path | Sub-Module Role | Key Symbols |
| :--- | :--- | :--- |
| `src/notification/__init__.py` | Public facade for `NTF`. | `NotificationType`, `notify_events_changed`, `notify_milestone_reminder`, `get_user_notifications`, `mark_notifications_read` |
| `src/notification/service.py` | Core dispatcher, Vietnamese formatters, idempotency guard, read helpers. | `notify_events_changed()`, `notify_milestone_reminder()`, `get_user_notifications()`, `mark_notifications_read()` |
| `src/extraction/pipeline.py` | Batch caller invoking `notify_events_changed()` once per `extract_items()`. | `ExtractionPipeline.extract_items()` |
| `src/progress_tracking/tracker.py` | Milestone caller invoking `notify_milestone_reminder()`. | `check_user_progress()` |
| `src/backend/client_controller.py` | Delegates `POST /api/client/notifications/read` to `mark_notifications_read()`. | `api_mark_notifications_read()` |

#### Interface Contracts
1. **`notify_events_changed(event_ids, *, db=None, notif_type=None, changed_fields_by_event=None, now_dt=None) -> Dict[int, int]`**
   - **Preconditions**: `event_ids` is a sequence of integer event IDs; `db` is initialized.
   - **Postconditions**: Returns `{eid: count}` for every unique `eid` in `event_ids`; inserts 1 unread row per subscribed user.
2. **`notify_milestone_reminder(user_id, event_id, notif_type, *, db=None, event_row=None, existing_keys=None, content=None, now_dt=None) -> Optional[int]`**
   - **Preconditions**: Non-empty `user_id` and `notif_type`; `event_id` references an existing event.
   - **Postconditions**: At most 1 row exists in `notifications` for `(user_id, event_id, notif_type)`. Returns `notification_id` on insert or `None` if already present.
3. **`get_user_notifications(user_id, *, db=None, limit=50) -> Dict[str, Any]`** & **`mark_notifications_read(user_id, *, notification_id=None, db=None, limit=50) -> Dict[str, Any]`**
   - **Postconditions**: Returns `{"unread_count": int, "items": List[Dict]}` ordered by `notification_id DESC`; updates strictly scoped to `user_id`.

---

## 3. Evaluation Pack

### 3.1. Benchmark / Test Set & Expected Outputs

| Test Case ID | Input | Expected Output / DB State |
| :--- | :--- | :--- |
| `NTF-01` | `notify_events_changed([ev_upd, ev_can, ev_upd, ev_none])` (2 subs on `ev_upd`, 1 on `ev_can`, 0 on `ev_none`) | Returns `{ev_upd: 2, ev_can: 1, ev_none: 0}`; `"update"` & `"cancellation"` rows inserted; duplicate input `ev_upd` deduplicated. |
| `NTF-02` | `ExtractionPipeline.extract_email(...)` updating a subscribed event | `notify_events_changed` spy called **exactly 1 time**; `ItemExtractionResult.notifications_created == 1`. |
| `NTF-03` | `notify_milestone_reminder("u1", ev, "reminder_reg")` called twice | First call returns `notification_id` (`int`); second call returns `None`; DB has 1 row. |
| `NTF-04` | `mark_notifications_read("u1", notification_id=id1)` then `mark_notifications_read("u1")` | `unread_count` drops `2 -> 1 -> 0`; other users' notifications unaffected. |
| `NTF-05` | Full `EXT` lifecycle (`test_extraction.py`: create → update → cancel) | Subscriber receives `["update", "cancellation"]` in order. |

### 3.2. Evaluation Script & Rubric

- **Primary Test Suite**: `tests/test_prg_and_ntf.py`
- **Regression Suite**: `tests/test_extraction.py` (`TestEndToEndDatabaseLifecycle`)
- **Run Commands**:
  ```powershell
  python -m unittest tests.test_prg_and_ntf -v
  python -m unittest tests.test_extraction.TestEndToEndDatabaseLifecycle.test_full_lifecycle_create_duplicate_update_cancel_and_crd_integration -v
  ```
- **Pass Rubric**: 100% pass rate on all fan-out, idempotency, read-state, and single-call-per-batch assertions.

### 3.3. Metrics

| Metric | Target | Measured Result |
| :--- | :--- | :--- |
| `EXT` batch fan-out call amplification | 1 call / batch | **1 call / batch** (verified via `unittest.mock.patch` spy in `NTF-02`) |
| `PRG` duplicate reminder rate | 0% | **0%** (verified in `NTF-03`) |
| Subscriber notification delivery completeness (`EXT`) | 100% | **100%** (all subscribed users notified; 0-subscriber events cleanly return `0`) |
| `EXT` regression pass rate | 100% | **100%** (`test_full_lifecycle_create_duplicate_update_cancel_and_crd_integration` passed in 0.044s) |

### 3.4. Error Taxonomy

| Error Category | Root Cause | Handling in `NTF` |
| :--- | :--- | :--- |
| `E-MISSING-EVENT` | `event_id` in `event_ids` does not exist in `events` | Skipped cleanly; returns `counts[eid] = 0`. |
| `E-EMPTY-INPUT` | Empty `event_ids`, blank `user_id`, or blank `notif_type` | Early return (`{}` or `None`) without issuing DB queries. |
| `E-DUP-EVENT-ID` | Same `event_id` passed twice in a single batch list | Deduplicated in order before querying subscribers, preventing double-sending. |
| `E-DB-WRITE` | Transient SQLite lock on `INSERT INTO notifications` | Retried automatically by `DRLDatabaseManager._run_with_retry()`. |

### 3.5. Before / After Evidence

| Dimension | Before (Scattered Inline Inserts) | After (`src/notification/service.py`) |
| :--- | :--- | :--- |
| `EXT` notifications | Inline `_notify_subscribers()` in `deduplicator.py` called per item. | Centralized `notify_events_changed(event_ids)` called **once** per batch in `pipeline.py`. |
| `PRG` notifications | Inline `db.insert_record("notifications", ...)` inside `client_controller.py`. | Centralized `notify_milestone_reminder(...)` with reusable idempotency guard and templates. |
| Read-state updates | Raw SQL in `client_controller.py`. | Reusable `get_user_notifications()` and `mark_notifications_read()` helpers. |
| Message consistency | Hardcoded across 2 unrelated modules. | Single source of truth in `NotificationType` + `format_*_content()`. |

---

## 4. Failure & Risk Pack

### 4.1. Failure Catalogue

| ID | Failure Mode | Trigger | Blast Radius | Detection | Mitigation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `F-NTF-01` | Partial batch notification failure | DB connection drops mid-loop in `notify_events_changed` | Some subscribers notified, others missed | `insert_record` returns `None` / retry logs | `DRLDatabaseManager._run_with_retry()` handles transient locks; returned `{eid: count}` exposes discrepancies. |
| `F-NTF-02` | Duplicate milestone notification race | Two concurrent requests for the same `user_id` execute simultaneously | Duplicate row in `notifications` | Duplicate `(user_id, event_id, type)` rows | `existing_keys` check + DB lookup prevents normal duplicates; SQLite WAL serializes writes. |
| `F-NTF-03` | Stale `is_cancelled` state | Caller passes `event_id` before committing `is_cancelled = 1` | `"update"` sent instead of `"cancellation"` | Wrong `type` in `notifications` | `pipeline.py` persists all `events` mutations before calling `notify_events_changed()`. |

### 4.2. Threat & Privacy Analysis

- **Cross-User Read/Write Isolation (IDOR)**: `mark_notifications_read(user_id, notification_id=...)` always includes `{"user_id": str(user_id), "notification_id": int(notification_id)}` in the `WHERE` clause so a user can never mark or read another user's notifications.
- **Stored XSS Prevention**: Event `title` and `location` come from external Facebook posts/emails. `NTF` stores plain text, and `src/frontend/client.js` renders `n.content` exclusively through `escapeHtml(...)`.
- **SQL Injection**: All queries use parameterized bindings through `DRLDatabaseManager`.

### 4.3. Red-Team Cases

| Red-Team Scenario | Adversarial Input / Condition | Observed / Safeguarded Outcome |
| :--- | :--- | :--- |
| **RT-01: HTML/Script in Event Title** | Event title contains `<img src=x onerror=alert(1)>`. | Stored as plain text in `notifications.content`; escaped via `escapeHtml()` in `client.js` on render. |
| **RT-02: Duplicate `event_id` Batch** | `notify_events_changed([42, 42, 42])`. | Deduplicated to `[42]`; each subscriber receives **1** notification, not 3. |
| **RT-03: Cross-User Mark-Read** | User `u2` calls `mark_notifications_read("u2", notification_id=u1_notif_id)`. | 0 rows updated because `WHERE user_id = 'u2' AND notification_id = ...` does not match. |
| **RT-04: Non-Existent Event ID** | `notify_events_changed([999999])`. | Returns `{999999: 0}` without raising an exception. |

### 4.4. Safeguards & Fallback / Escalation Paths

- **Safeguards**: Order-preserving `event_id` deduplication, `(user_id, event_id, type)` idempotency for `PRG`, user-scoped `WHERE` clauses, parameterized queries, and automatic DB write retries.
- **Fallback / Escalation Paths**:
  - If `changed_fields_by_event` is omitted for an `"update"` → gracefully falls back to generic Vietnamese update message.
  - If `location` is missing on an attendance reminder → gracefully falls back to `"Online"`.
  - If `event_row` is not passed to `notify_milestone_reminder` → fetches event metadata from `events` automatically.

### 4.5. Unresolved Risks

1. **No Database-Level Unique Index on Milestone Reminders**: Idempotency is currently enforced at the application layer (rather than a partial unique index) because `"update"` notifications are intentionally allowed to repeat for the same `(user_id, event_id)`. Under extreme concurrent login bursts, a race could theoretically insert two identical reminder rows.
2. **Repeated `EXT` Update Storms**: If an organizer posts 5 sequential edits to the same event, subscribers receive 5 separate `"update"` notifications (no rate-limiting or coalescing window yet).
3. **Pagination Cap (`limit=50`)**: `get_user_notifications()` returns the latest 50 notifications and computes `unread_count` over that window; users with >50 unread notifications will see a capped count until older ones are marked read.
