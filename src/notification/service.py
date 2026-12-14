"""Notification (`NTF`) module service (`src/notification/service.py`).

Implements the `NTF` database contract from `docs/SYSTEM_ARCHITECTURE.md`:
1. Batch input from `EXT`: `notify_events_changed(event_ids, ...)` looks up all
   subscribed users in `event_subscription` for each updated/cancelled event and
   creates notification records in `notifications`.
2. Milestone input from `PRG`: `notify_milestone_reminder(user_id, event_id, notif_type, ...)`
   idempotently creates a single-user reminder or missed-milestone notification
   in `notifications`.
3. Dashboard helpers: `get_user_notifications` and `mark_notifications_read`.
"""

from __future__ import annotations

from datetime import datetime
import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from database import DRLDatabaseManager, get_drl_db, now_iso_utc7
from database.drl_db_manager import UTC7_TIMEZONE
from src.notification.dispatcher import dispatch_notification_async

_NOTIFICATION_CREATE_LOCK = threading.Lock()


class NotificationType:
    """Canonical `notifications.type` string constants."""

    # EXT-triggered event change notifications
    EVENT_UPDATE: str = "update"
    EVENT_CANCELLATION: str = "cancellation"

    # PRG-triggered milestone notifications
    REMINDER_REG: str = "reminder_reg"
    MISSED_REGISTRATION: str = "missed_registration"
    REMINDER_ATTEND: str = "reminder_attend"
    REMINDER_EVENT_START: str = "reminder_event_start"
    REMINDER_EVIDENCE: str = "reminder_evidence"
    MISSED_EVENT: str = "missed_event"
    MANDATORY_DEADLINE_WARNING: str = "mandatory_deadline_warning"
    SEMESTER_SUMMARY_REMINDER: str = "semester_summary_reminder"
    SEMESTER_LOW_SCORE_WARNING: str = "semester_low_score_warning"

    ALL_PRG_TYPES: Tuple[str, ...] = (
        REMINDER_REG,
        MISSED_REGISTRATION,
        REMINDER_ATTEND,
        REMINDER_EVENT_START,
        REMINDER_EVIDENCE,
        MISSED_EVENT,
        MANDATORY_DEADLINE_WARNING,
        SEMESTER_SUMMARY_REMINDER,
        SEMESTER_LOW_SCORE_WARNING,
    )


def _format_now_iso(now_dt: Optional[datetime]) -> str:
    if now_dt is None:
        return now_iso_utc7()
    if now_dt.tzinfo is None:
        return now_dt.replace(tzinfo=UTC7_TIMEZONE).isoformat()
    return now_dt.astimezone(UTC7_TIMEZONE).isoformat()


EVENT_FIELD_LABELS_VI: Dict[str, str] = {
    "reg_start_datetime": "thời gian mở đăng ký",
    "reg_end_datetime": "hạn đăng ký",
    "event_start_datetime": "thời gian bắt đầu",
    "event_end_datetime": "thời gian kết thúc",
    "location": "địa điểm",
    "coordinate": "địa điểm",
    "fee": "lệ phí",
    "award": "quyền lợi",
    "registration_url": "liên kết đăng ký",
    "is_cancelled": "trạng thái tổ chức",
    "title": "tiêu đề",
    "description": "mô tả",
    "is_online": "hình thức tổ chức",
    "target_audience": "đối tượng tham gia",
    "topic": "chủ đề",
    "format": "hình thức",
    "post_url": "liên kết bài viết",
    "images_url": "hình ảnh",
    "category": "mục điểm rèn luyện",
    "min_credit": "điểm rèn luyện dự kiến",
    "is_mandatory": "tính chất bắt buộc",
    "penalty_credit": "điểm trừ dự kiến",
}


def translate_event_fields_vi(changed_fields: Optional[Sequence[str]]) -> List[str]:
    """Map raw `events` column names to deduplicated Vietnamese phrases (preserving order)."""
    labels: List[str] = []
    seen: Set[str] = set()
    for raw in changed_fields or []:
        key = str(raw or "").strip()
        if not key:
            continue
        label = EVENT_FIELD_LABELS_VI.get(key.lower(), key)
        if label not in seen:
            seen.add(label)
            labels.append(label)
    return labels


def format_event_change_content(
    title: str,
    notif_type: str,
    changed_fields: Optional[Sequence[str]] = None,
) -> str:
    """Build Vietnamese notification content for `EXT` event update/cancellation."""
    clean_title = (title or "Sự kiện").strip()
    if notif_type == NotificationType.EVENT_CANCELLATION:
        return f'Sự kiện "{clean_title}" đã có thông báo tạm hoãn hoặc hủy tổ chức.'

    labels = translate_event_fields_vi(changed_fields)
    if labels:
        return f'Sự kiện "{clean_title}" vừa cập nhật thông tin: {", ".join(labels)}.'
    return f'Sự kiện "{clean_title}" vừa có cập nhật thông tin mới.'


def format_milestone_content(
    title: str,
    notif_type: str,
    *,
    location: Optional[str] = None,
    is_online: bool = False,
    penalty_credit: int = 0,
) -> str:
    """Build Vietnamese notification content for `PRG` lifecycle milestones."""
    clean_title = (title or "Sự kiện").strip()
    loc_label = (location or "").strip() or ("Online" if is_online else "Online")
    pen_abs = abs(min(0, int(penalty_credit or 0)))

    if notif_type == NotificationType.MANDATORY_DEADLINE_WARNING:
        if pen_abs > 0:
            return (
                f"Cảnh báo bắt buộc: '{clean_title}' sắp hết hạn. "
                f"Nếu bỏ lỡ có nguy cơ bị trừ {pen_abs} điểm rèn luyện — hãy hoàn tất và xác nhận!"
            )
        return (
            f"Cảnh báo bắt buộc: '{clean_title}' sắp hết hạn. "
            "Hãy hoàn tất tham gia/biểu mẫu đúng hạn để tránh ảnh hưởng ĐRL!"
        )
    if notif_type == NotificationType.REMINDER_REG:
        return f"Sự kiện '{clean_title}' đã mở cổng đăng ký. Hãy hoàn tất biểu mẫu trước hạn chót!"
    if notif_type == NotificationType.MISSED_REGISTRATION:
        pen_note = (
            f" (Hoạt động bắt buộc — nếu bỏ lỡ có thể bị trừ {pen_abs}đ ĐRL)."
            if pen_abs > 0
            else ""
        )
        return (
            f"Bạn đã bỏ lỡ hạn đăng ký sự kiện '{clean_title}'. "
            "Nếu bạn đã đăng ký nhưng quên cập nhật, hãy cập nhật lại trạng thái tham gia."
            + pen_note
        )
    if notif_type == NotificationType.REMINDER_ATTEND:
        return (
            f"Sự kiện '{clean_title}' sắp diễn ra trong vòng 24 giờ tới ({loc_label}). "
            "Hãy chuẩn bị tham dự!"
        )
    if notif_type == NotificationType.REMINDER_EVENT_START:
        return (
            f"Sự kiện '{clean_title}' đã bắt đầu ({loc_label}). "
            "Đừng quên tham dự và điểm danh!"
        )
    if notif_type == NotificationType.REMINDER_EVIDENCE:
        return (
            f"Sự kiện '{clean_title}' đã kết thúc. "
            "Hãy xác nhận hoàn thành và cập nhật minh chứng để được tính điểm rèn luyện!"
        )
    if notif_type == NotificationType.MISSED_EVENT:
        pen_note = (
            f" Hoạt động bắt buộc — xác nhận nếu bạn không tham gia sẽ ghi nhận -{pen_abs}đ ĐRL."
            if pen_abs > 0
            else ""
        )
        return (
            f"Sự kiện '{clean_title}' đã kết thúc nhưng trạng thái của bạn chưa được cập nhật tham dự. "
            "Nếu bạn đã tham gia, hãy cập nhật trạng thái và minh chứng."
            + pen_note
        )
    return f"Nhắc nhở về sự kiện '{clean_title}'."


def format_semester_notification_content(notif_type: str) -> str:
    """Build canonical Vietnamese notification content for end-of-semester milestones."""
    if notif_type == NotificationType.SEMESTER_SUMMARY_REMINDER:
        return "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây."
    if notif_type == NotificationType.SEMESTER_LOW_SCORE_WARNING:
        return "Sắp hết học kì, bạn cần tham gia thêm hoạt động để đạt mục tiêu điểm rèn luyện."
    return "Sắp hết học kì, hãy kiểm tra tiến độ điểm rèn luyện của bạn."


def notify_events_changed(
    event_ids: Sequence[int],
    *,
    db: Optional[DRLDatabaseManager] = None,
    notif_type: Optional[str] = None,
    changed_fields_by_event: Optional[Mapping[int, Sequence[str]]] = None,
    now_dt: Optional[datetime] = None,
) -> Dict[int, int]:
    """Batch entrypoint called by `EXT` for updated or cancelled events.

    For every unique `event_id` in `event_ids`:
    1. Reads event metadata (`title`, `is_cancelled`) from `events`.
    2. Determines notification type: explicit `notif_type` if provided, otherwise
       `'cancellation'` when `events.is_cancelled` is truthy, else `'update'`.
    3. Queries `event_subscription` for all users subscribed to `event_id`.
    4. Inserts a notification record into `notifications` for each subscriber.

    Returns a mapping `{event_id: notifications_created_count}`.
    """
    if not event_ids:
        return {}

    database = db if db is not None else get_drl_db()
    now_iso = _format_now_iso(now_dt)
    fields_map = changed_fields_by_event or {}

    unique_ids: List[int] = []
    seen: Set[int] = set()
    for raw_id in event_ids:
        if raw_id is None:
            continue
        eid = int(raw_id)
        if eid not in seen:
            seen.add(eid)
            unique_ids.append(eid)

    counts: Dict[int, int] = {}
    for eid in unique_ids:
        ev = database.fetch_one(
            "SELECT event_id, title, is_cancelled FROM events WHERE event_id = ?;",
            (eid,),
            table="events",
        )
        if not ev:
            counts[eid] = 0
            continue

        resolved_type = notif_type or (
            NotificationType.EVENT_CANCELLATION
            if bool(ev.get("is_cancelled", False))
            else NotificationType.EVENT_UPDATE
        )
        content = format_event_change_content(
            title=str(ev.get("title") or f"Sự kiện #{eid}"),
            notif_type=resolved_type,
            changed_fields=fields_map.get(eid),
        )

        subs = database.fetch_all(
            "SELECT user_id FROM event_subscription WHERE event_id = ?;",
            (eid,),
            table="event_subscription",
        )
        created = 0
        for sub in subs:
            uid = sub.get("user_id")
            if not uid:
                continue
            nid = database.insert_record(
                "notifications",
                {
                    "user_id": str(uid),
                    "type": resolved_type,
                    "content": content,
                    "event_id": eid,
                    "is_read": False,
                    "created_at": now_iso,
                },
            )
            if nid is not None:
                created += 1
                dispatch_notification_async(
                    int(nid),
                    str(uid),
                    resolved_type,
                    content,
                    db=database,
                )
        counts[eid] = created

    return counts


def notify_milestone_reminder(
    user_id: str,
    event_id: int,
    notif_type: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
    event_row: Optional[Mapping[str, Any]] = None,
    existing_keys: Optional[Set[Tuple[int, str]]] = None,
    content: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Optional[int]:
    """Single-user milestone notification entrypoint called by `PRG`.

    Idempotent on `(user_id, event_id, notif_type)` so repeated logins or
    dashboard refreshes never generate duplicate milestone notifications.

    Returns the newly created `notification_id`, or `None` if already sent.
    """
    uid = str(user_id or "").strip()
    if not uid:
        return None
    eid = int(event_id)
    ntype = str(notif_type or "").strip()
    if not ntype:
        return None

    database = db if db is not None else get_drl_db()

    if existing_keys is not None and (eid, ntype) in existing_keys:
        return None

    ev = event_row
    if ev is None:
        ev = database.fetch_one(
            "SELECT event_id, title, location, is_online, penalty_credit FROM events WHERE event_id = ?;",
            (eid,),
            table="events",
        )

    title = str((ev or {}).get("title") or f"Sự kiện #{eid}")
    location = (ev or {}).get("location")
    is_online = bool((ev or {}).get("is_online", False))
    penalty_credit = min(0, int((ev or {}).get("penalty_credit") or 0))

    message = content if content is not None else format_milestone_content(
        title=title,
        notif_type=ntype,
        location=str(location) if location is not None else None,
        is_online=is_online,
        penalty_credit=penalty_credit,
    )

    with _NOTIFICATION_CREATE_LOCK:
        if existing_keys is not None and (eid, ntype) in existing_keys:
            return None
        existing = database.fetch_one(
            "SELECT notification_id FROM notifications WHERE user_id = ? AND event_id = ? AND type = ? LIMIT 1;",
            (uid, eid, ntype),
            table="notifications",
        )
        if existing is not None:
            if existing_keys is not None:
                existing_keys.add((eid, ntype))
            return None

        nid = database.insert_record(
            "notifications",
            {
                "user_id": uid,
                "type": ntype,
                "content": message,
                "event_id": eid,
                "is_read": False,
                "created_at": _format_now_iso(now_dt),
            },
        )
        if nid is not None and existing_keys is not None:
            existing_keys.add((eid, ntype))

    if nid is not None:
        dispatch_notification_async(
            int(nid),
            uid,
            ntype,
            message,
            db=database,
        )
    return int(nid) if nid is not None else None


def notify_semester_milestone(
    user_id: str,
    notif_type: str,
    semester_start_dt: datetime,
    *,
    db: Optional[DRLDatabaseManager] = None,
    content: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Optional[int]:
    """Single-user semester-level notification entrypoint (idempotent per semester).

    Inserts into `notifications` with `event_id = None` at most once per
    `(user_id, notif_type)` since `semester_start_dt`, and dispatches email
    asynchronously if `notif_type` is in the email whitelist.
    """
    uid = str(user_id or "").strip()
    ntype = str(notif_type or "").strip()
    if not uid or not ntype:
        return None

    database = db if db is not None else get_drl_db()
    sem_start_iso = _format_now_iso(semester_start_dt)
    message = content if content is not None else format_semester_notification_content(ntype)

    with _NOTIFICATION_CREATE_LOCK:
        existing = database.fetch_one(
            "SELECT notification_id FROM notifications "
            "WHERE user_id = ? AND type = ? AND created_at >= ? LIMIT 1;",
            (uid, ntype, sem_start_iso),
            table="notifications",
        )
        if existing is not None:
            return None

        nid = database.insert_record(
            "notifications",
            {
                "user_id": uid,
                "type": ntype,
                "content": message,
                "event_id": None,
                "is_read": False,
                "created_at": _format_now_iso(now_dt),
            },
        )

    if nid is not None:
        dispatch_notification_async(
            int(nid),
            uid,
            ntype,
            message,
            db=database,
        )
    return int(nid) if nid is not None else None


def get_user_notifications(
    user_id: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Fetch recent notifications and unread count for `user_id`."""
    database = db if db is not None else get_drl_db()
    rows = database.fetch_all(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY notification_id DESC LIMIT ?;",
        (str(user_id), int(limit)),
        table="notifications",
    )
    unread_count = sum(1 for n in rows if not bool(n.get("is_read", False)))
    return {
        "unread_count": unread_count,
        "items": rows,
    }


def mark_notifications_read(
    user_id: str,
    *,
    notification_id: Optional[int] = None,
    db: Optional[DRLDatabaseManager] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Mark one notification (`notification_id`) or all notifications for `user_id` as read."""
    database = db if db is not None else get_drl_db()
    if notification_id is not None:
        database.update_records(
            "notifications",
            {"is_read": True},
            {"user_id": str(user_id), "notification_id": int(notification_id)},
        )
    else:
        database.update_records(
            "notifications",
            {"is_read": True},
            {"user_id": str(user_id)},
        )
    return get_user_notifications(user_id, db=database, limit=limit)
