"""External Push Notification Dispatcher — Gmail SMTP (`src/notification/dispatcher.py`).

Sends email notifications for newly created `notifications` rows when:
- `SMTP_USER` and `SMTP_PASS` are configured in `.env`,
- the target user has an `email` address,
- `users.email_notifications_enabled` is True,
- and `(notification_id, 'email')` has not yet been delivered in `notification_deliveries`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from html import escape
import logging
import os
import smtplib
import threading
from typing import Any, Dict, Optional, Tuple

from database import DRLDatabaseManager, get_drl_db, now_iso_utc7
from database.drl_db_manager import UTC7_TIMEZONE

logger = logging.getLogger(__name__)

_EMAIL_DISPATCH_LOCK = threading.Lock()

SEMESTER_EMAIL_DEDUP_DAYS = 30
EVENT_UPDATE_EMAIL_DEDUP_HOURS = 24

EMAIL_ALLOWED_NOTIFICATION_TYPES = frozenset(
    {
        "update",
        "cancellation",
        "mandatory_deadline_warning",
        "semester_summary_reminder",
        "semester_low_score_warning",
    }
)

NOTIF_SUBJECT_PREFIX_VI: Dict[str, str] = {
    "update": "Cập nhật sự kiện ĐRL",
    "cancellation": "Thông báo hủy/hoãn sự kiện ĐRL",
    "reminder_reg": "Mở cổng đăng ký sự kiện ĐRL",
    "missed_registration": "Nhắc nhở hạn đăng ký sự kiện ĐRL",
    "reminder_attend": "Sự kiện ĐRL sắp diễn ra trong 24h",
    "reminder_event_start": "Sự kiện ĐRL đã bắt đầu",
    "reminder_evidence": "Nhắc nhở nộp minh chứng & xác nhận ĐRL",
    "missed_event": "Nhắc nhở trạng thái tham gia sự kiện ĐRL",
    "mandatory_deadline_warning": "Cảnh báo hoạt động bắt buộc ĐRL sắp hết hạn",
    "semester_summary_reminder": "Nhắc nhở điền phiếu tổng kết học kỳ ĐRL",
    "semester_low_score_warning": "Cảnh báo tiến độ ĐRL — cần tham gia thêm hoạt động",
}


def is_email_allowed_type(notif_type: str) -> bool:
    return str(notif_type or "").strip() in EMAIL_ALLOWED_NOTIFICATION_TYPES


def is_smtp_configured() -> bool:
    return bool(os.getenv("SMTP_USER", "").strip() and os.getenv("SMTP_PASS", "").strip())


def build_email_html(subject: str, content: str, app_url: str, *, notif_type: str = "") -> str:
    clean_url = (app_url or "").strip().rstrip("/")
    target_path = "/client/summary" if notif_type == "semester_summary_reminder" else "/client/feeds"
    cta_label = "Điền phiếu tổng kết →" if notif_type == "semester_summary_reminder" else "Mở No lệ ĐRL →"
    cta_html = (
        f'<p style="margin:22px 0 0;">'
        f'<a href="{escape(clean_url)}{target_path}" '
        f'style="display:inline-block;padding:11px 20px;background:#146C54;color:#ffffff;'
        f'text-decoration:none;border-radius:10px;font-weight:700;font-size:14px;">'
        f"{cta_label}</a></p>"
        if clean_url
        else ""
    )
    escaped_content = escape(content)
    if notif_type == "semester_summary_reminder":
        summary_href = f"{escape(clean_url)}/client/summary" if clean_url else "/client/summary"
        escaped_content = escaped_content.replace(
            "tại đây",
            f'tại <a href="{summary_href}" style="color:#146C54;font-weight:700;text-decoration:underline;">đây</a>',
            1,
        )
    return f"""<!DOCTYPE html>
<html lang="vi">
<body style="margin:0;padding:24px;background:#F6F8F7;font-family:'Segoe UI',Arial,sans-serif;color:#111827;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #E5E7EB;border-radius:16px;padding:24px 28px;">
    <div style="font-size:13px;font-weight:700;color:#146C54;letter-spacing:0.04em;text-transform:uppercase;">No lệ ĐRL · Thông báo</div>
    <h2 style="margin:8px 0 12px;font-size:18px;color:#111827;">{escape(subject)}</h2>
    <p style="margin:0;font-size:14.5px;line-height:1.6;color:#374151;">{escaped_content}</p>
    {cta_html}
    <hr style="border:none;border-top:1px solid #E5E7EB;margin:24px 0 12px;" />
    <p style="margin:0;font-size:12px;color:#6B7280;">Email này được gửi tự động từ hệ thống No lệ ĐRL. Bạn có thể tắt thông báo Email trong mục Hồ sơ &amp; Sở thích.</p>
  </div>
</body>
</html>"""


def send_notification_email(
    to_email: str,
    subject: str,
    content: str,
    *,
    notif_type: str = "",
) -> Tuple[bool, Optional[str]]:
    """Synchronously send a single notification email via Gmail SMTP."""
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    smtp_port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").replace(" ", "").strip()
    from_name = os.getenv("SMTP_FROM_NAME", "No lệ ĐRL").strip() or "No lệ ĐRL"
    app_url = os.getenv("APP_BASE_URL", "").strip()

    if not smtp_user or not smtp_pass:
        return False, "SMTP_USER or SMTP_PASS is not configured."
    if not to_email or "@" not in to_email:
        return False, "Invalid recipient email."

    prefix = NOTIF_SUBJECT_PREFIX_VI.get(notif_type, "Thông báo ĐRL")
    full_subject = f"[No lệ ĐRL] {subject or prefix}"

    msg = MIMEMultipart("alternative")
    msg["From"] = formataddr((str(Header(from_name, "utf-8")), smtp_user))
    msg["To"] = to_email
    msg["Subject"] = str(Header(full_subject, "utf-8"))

    target_path = "/client/summary" if notif_type == "semester_summary_reminder" else "/client/feeds"
    plain_body = f"{content}\n\n{app_url.rstrip('/')}{target_path}" if app_url else content
    html_body = build_email_html(subject or prefix, content, app_url, notif_type=notif_type)
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.ehlo()
            if smtp_port != 465:
                server.starttls()
                server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [to_email], msg.as_string())
        return True, None
    except Exception as exc:
        logger.warning("SMTP email delivery failed for %s: %s", to_email, exc)
        return False, str(exc)


def _has_duplicate_recipient_delivery(
    database: DRLDatabaseManager,
    *,
    notification_id: int,
    to_email: str,
    notif_type: str,
    event_id: Optional[int],
    content: str,
) -> bool:
    """Return True if an identical email was already sent/claimed for `to_email`.

    Guards against both duplicate `users` accounts sharing the same email address
    and race conditions that create two `notifications` rows for the same event/semester.
    """
    norm_email = to_email.strip().lower()
    ntype = str(notif_type or "").strip()
    now_dt = datetime.now(UTC7_TIMEZONE)

    if ntype in ("semester_summary_reminder", "semester_low_score_warning"):
        cutoff_iso = (now_dt - timedelta(days=SEMESTER_EMAIL_DEDUP_DAYS)).isoformat()
        dup = database.fetch_one(
            "SELECT d.notification_id "
            "FROM notification_deliveries d "
            "JOIN notifications n ON n.notification_id = d.notification_id "
            "JOIN users u ON u.user_id = n.user_id "
            "WHERE d.channel = ? "
            "  AND d.status IN ('sent', 'sending') "
            "  AND d.notification_id != ? "
            "  AND LOWER(TRIM(COALESCE(u.email, ''))) = ? "
            "  AND n.type = ? "
            "  AND d.sent_at >= ? "
            "LIMIT 1;",
            ("email", int(notification_id), norm_email, ntype, cutoff_iso),
            table="notification_deliveries",
        )
        return dup is not None

    if ntype == "mandatory_deadline_warning" and event_id is not None:
        dup = database.fetch_one(
            "SELECT d.notification_id "
            "FROM notification_deliveries d "
            "JOIN notifications n ON n.notification_id = d.notification_id "
            "JOIN users u ON u.user_id = n.user_id "
            "WHERE d.channel = ? "
            "  AND d.status IN ('sent', 'sending') "
            "  AND d.notification_id != ? "
            "  AND LOWER(TRIM(COALESCE(u.email, ''))) = ? "
            "  AND n.type = ? "
            "  AND n.event_id = ? "
            "LIMIT 1;",
            ("email", int(notification_id), norm_email, ntype, int(event_id)),
            table="notification_deliveries",
        )
        return dup is not None

    cutoff_iso = (now_dt - timedelta(hours=EVENT_UPDATE_EMAIL_DEDUP_HOURS)).isoformat()
    if event_id is not None:
        dup = database.fetch_one(
            "SELECT d.notification_id "
            "FROM notification_deliveries d "
            "JOIN notifications n ON n.notification_id = d.notification_id "
            "JOIN users u ON u.user_id = n.user_id "
            "WHERE d.channel = ? "
            "  AND d.status IN ('sent', 'sending') "
            "  AND d.notification_id != ? "
            "  AND LOWER(TRIM(COALESCE(u.email, ''))) = ? "
            "  AND n.type = ? "
            "  AND n.event_id = ? "
            "  AND n.content = ? "
            "  AND d.sent_at >= ? "
            "LIMIT 1;",
            ("email", int(notification_id), norm_email, ntype, int(event_id), str(content), cutoff_iso),
            table="notification_deliveries",
        )
    else:
        dup = database.fetch_one(
            "SELECT d.notification_id "
            "FROM notification_deliveries d "
            "JOIN notifications n ON n.notification_id = d.notification_id "
            "JOIN users u ON u.user_id = n.user_id "
            "WHERE d.channel = ? "
            "  AND d.status IN ('sent', 'sending') "
            "  AND d.notification_id != ? "
            "  AND LOWER(TRIM(COALESCE(u.email, ''))) = ? "
            "  AND n.type = ? "
            "  AND n.event_id IS NULL "
            "  AND n.content = ? "
            "  AND d.sent_at >= ? "
            "LIMIT 1;",
            ("email", int(notification_id), norm_email, ntype, str(content), cutoff_iso),
            table="notification_deliveries",
        )
    return dup is not None


def dispatch_notification_email_sync(
    notification_id: int,
    user_id: str,
    notif_type: str,
    content: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> bool:
    """Idempotently deliver a notification email and record status in `notification_deliveries`."""
    if not is_email_allowed_type(notif_type):
        return False
    if not is_smtp_configured():
        return False

    database = db if db is not None else get_drl_db()
    nid = int(notification_id)

    with _EMAIL_DISPATCH_LOCK:
        existing = database.fetch_one(
            "SELECT status FROM notification_deliveries WHERE notification_id = ? AND channel = ?;",
            (nid, "email"),
            table="notification_deliveries",
        )
        existing_status = str((existing or {}).get("status") or "").strip().lower()
        if existing_status in ("sent", "sending", "deduped"):
            return False

        u_row = database.fetch_one(
            "SELECT email, email_notifications_enabled FROM users WHERE user_id = ?;",
            (str(user_id),),
            table="users",
        )
        if not u_row:
            return False
        if u_row.get("email_notifications_enabled") is False:
            return False
        to_email = str(u_row.get("email") or "").strip()
        if not to_email or "@" not in to_email:
            return False

        n_row = database.fetch_one(
            "SELECT event_id FROM notifications WHERE notification_id = ?;",
            (nid,),
            table="notifications",
        )
        raw_eid = (n_row or {}).get("event_id")
        event_id = int(raw_eid) if raw_eid is not None else None

        if _has_duplicate_recipient_delivery(
            database,
            notification_id=nid,
            to_email=to_email,
            notif_type=notif_type,
            event_id=event_id,
            content=content,
        ):
            database.insert_record(
                "notification_deliveries",
                {
                    "notification_id": nid,
                    "channel": "email",
                    "status": "deduped",
                    "error_message": "Deduplicated: identical email already delivered to recipient",
                    "sent_at": now_iso_utc7(),
                },
                or_replace=True,
                raise_on_error=False,
            )
            return False

        claim_ts = now_iso_utc7()
        if existing is None:
            claimed = database.insert_record(
                "notification_deliveries",
                {
                    "notification_id": nid,
                    "channel": "email",
                    "status": "sending",
                    "error_message": None,
                    "sent_at": claim_ts,
                },
                or_replace=False,
                fallback=None,
                raise_on_error=False,
            )
            if claimed is None:
                return False
        else:
            database.update_records(
                "notification_deliveries",
                {
                    "status": "sending",
                    "error_message": None,
                    "sent_at": claim_ts,
                },
                {"notification_id": nid, "channel": "email"},
            )

    subject = NOTIF_SUBJECT_PREFIX_VI.get(notif_type, "Thông báo mới")
    try:
        ok, err = send_notification_email(to_email, subject, content, notif_type=notif_type)
    except Exception as exc:
        logger.warning("SMTP email delivery raised for %s (nid=%s): %s", to_email, nid, exc)
        ok, err = False, str(exc)

    database.insert_record(
        "notification_deliveries",
        {
            "notification_id": nid,
            "channel": "email",
            "status": "sent" if ok else "failed",
            "error_message": err,
            "sent_at": now_iso_utc7(),
        },
        or_replace=True,
        raise_on_error=False,
    )
    return ok


def dispatch_notification_async(
    notification_id: int,
    user_id: str,
    notif_type: str,
    content: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> None:
    """Fire-and-forget SMTP email delivery in a daemon thread (disabled during pytest)."""
    if not is_email_allowed_type(notif_type):
        return
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("DISABLE_SMTP_DISPATCH") == "1":
        return
    if not is_smtp_configured():
        return

    def _worker() -> None:
        try:
            dispatch_notification_email_sync(
                notification_id,
                user_id,
                notif_type,
                content,
                db=db,
            )
        except Exception as exc:
            logger.warning("Async SMTP dispatch error (nid=%s): %s", notification_id, exc)

    t = threading.Thread(target=_worker, daemon=True, name=f"smtp-notif-{notification_id}")
    t.start()


def run_periodic_notification_sweep(db: Optional[DRLDatabaseManager] = None) -> Dict[str, int]:
    """Run `check_user_progress` for all users with active subscriptions to trigger milestone emails."""
    from src.progress_tracking import check_user_progress

    database = db if db is not None else get_drl_db()
    rows = database.fetch_all(
        "SELECT DISTINCT user_id FROM event_subscription WHERE LOWER(TRIM(COALESCE(status, ''))) != 'done';",
        table="event_subscription",
    )
    users_checked = 0
    notifs_created = 0
    for row in rows:
        uid = str(row.get("user_id") or "").strip()
        if not uid:
            continue
        try:
            res = check_user_progress(uid, db=database, finalize_credits=True)
            users_checked += 1
            notifs_created += len(res.notifications_created)
        except Exception as exc:
            logger.warning("Notification sweep failed for user_id=%s: %s", uid, exc)
    return {"users_checked": users_checked, "notifications_created": notifs_created}
