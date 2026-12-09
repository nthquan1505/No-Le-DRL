"""Progress Tracking (`PRG`) module (`src/progress_tracking/tracker.py`).

Implements the `PRG` lifecycle milestone engine defined in `docs/SYSTEM_ARCHITECTURE.md`:
- Invoked on user login (`POST /api/auth/login`) and dashboard synchronization.
- Queries `event_subscription` for `user_id = current_user` and evaluates each
  non-cancelled event against `reg_start_datetime`, `reg_end_datetime`,
  `event_start_datetime`, and `event_end_datetime`.
- Delegates all notification creation to `src/notification` (`NTF`).
- Automatically updates `event_subscription.status`:
  - `registered -> in_progress` once `event_start_datetime <= now <= event_end_datetime`.
  - `interested -> missed` once `now > reg_end_datetime` (missed registration phase).
  - `registered -> missed` (or `interested -> missed` if no `reg_end_datetime`)
    once `now > event_end_datetime` (missed attendance).
- Never deletes `event_subscription` rows so users can still update statuses later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from database import DRLDatabaseManager, get_drl_db
from database.drl_db_manager import UTC7_TIMEZONE
from src.credit_calculation.credit_calculator import (
    finalize_completed_subscriptions,
    normalize_role,
)
from src.notification import NotificationType, notify_milestone_reminder

VALID_SUBSCRIPTION_STATUSES: Tuple[str, ...] = (
    "interested",
    "registered",
    "in_progress",
    "done",
    "missed",
)

DEFAULT_EVENT_DURATION_HOURS: int = 3
UPCOMING_ATTEND_WINDOW_HOURS: int = 24
MANDATORY_WARNING_WINDOW_HOURS: int = 48


@dataclass
class ProgressCheckResult:
    """Structured output returned by `check_user_progress`."""

    user_id: str
    prompts: List[Dict[str, Any]] = field(default_factory=list)
    notifications_created: List[int] = field(default_factory=list)
    status_transitions: Dict[int, Tuple[str, str]] = field(default_factory=dict)
    finalized_credits: List[Dict[str, Any]] = field(default_factory=list)


def parse_iso_utc7(val: Any) -> Optional[datetime]:
    """Parse an ISO-8601 datetime string into a timezone-aware UTC+7 `datetime`."""
    if not val or not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=UTC7_TIMEZONE) if dt.tzinfo is None else dt.astimezone(UTC7_TIMEZONE)
    except ValueError:
        return None


def _normalize_now(now_dt: Optional[datetime]) -> datetime:
    if now_dt is None:
        return datetime.now(UTC7_TIMEZONE)
    if now_dt.tzinfo is None:
        return now_dt.replace(tzinfo=UTC7_TIMEZONE)
    return now_dt.astimezone(UTC7_TIMEZONE)


def check_user_progress(
    user_id: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
    now_dt: Optional[datetime] = None,
    finalize_credits: bool = True,
) -> ProgressCheckResult:
    """Evaluate all subscribed events for `user_id` against lifecycle milestones.

    Called by the server on successful user login (`auth_controller.py`) and
    during dashboard refresh (`client_controller.py`).
    """
    uid = str(user_id or "").strip()
    result = ProgressCheckResult(user_id=uid)
    if not uid:
        return result

    database = db if db is not None else get_drl_db()
    now = _normalize_now(now_dt)

    subs = database.fetch_all(
        "SELECT * FROM event_subscription WHERE user_id = ? ORDER BY event_id DESC;",
        (uid,),
        table="event_subscription",
    )
    if not subs:
        return result

    # Finalize any already-done subscriptions whose credit has not yet been computed
    if finalize_credits and any(s.get("status") == "done" and s.get("credit") is None for s in subs):
        result.finalized_credits = finalize_completed_subscriptions(uid, db=database)

    pending_subs = [s for s in subs if str(s.get("status") or "interested") != "done"]
    if not pending_subs:
        return result

    active_eids = sorted({int(s["event_id"]) for s in pending_subs})
    placeholders = ", ".join("?" for _ in active_eids)
    events_by_id: Dict[int, Dict[str, Any]] = {
        int(r["event_id"]): r
        for r in database.fetch_all(
            f"SELECT * FROM events WHERE event_id IN ({placeholders});",
            tuple(active_eids),
            table="events",
        )
    }

    existing_notifs = database.fetch_all(
        "SELECT event_id, type FROM notifications WHERE user_id = ?;",
        (uid,),
        table="notifications",
    )
    seen_reminders: Set[Tuple[int, str]] = {
        (int(n["event_id"]), str(n.get("type") or ""))
        for n in existing_notifs
        if n.get("event_id") is not None
    }

    def _emit_notification(ev_row: Dict[str, Any], eid: int, ntype: str) -> None:
        nid = notify_milestone_reminder(
            uid,
            eid,
            ntype,
            db=database,
            event_row=ev_row,
            existing_keys=seen_reminders,
            now_dt=now,
        )
        if nid is not None:
            result.notifications_created.append(nid)

    def _transition_status(eid: int, old_status: str, new_status: str) -> str:
        if old_status == new_status:
            return old_status
        database.update_records(
            "event_subscription",
            {"status": new_status},
            {"user_id": uid, "event_id": eid},
        )
        result.status_transitions[eid] = (old_status, new_status)
        return new_status

    for sub in pending_subs:
        eid = int(sub["event_id"])
        status = str(sub.get("status") or "interested")
        role = normalize_role(sub.get("role"))
        ev = events_by_id.get(eid)
        if not ev or bool(ev.get("is_cancelled", False)):
            continue

        title = str(ev.get("title") or f"Sự kiện #{eid}")
        reg_start = parse_iso_utc7(ev.get("reg_start_datetime"))
        reg_end = parse_iso_utc7(ev.get("reg_end_datetime"))
        ev_start = parse_iso_utc7(ev.get("event_start_datetime"))
        ev_end = parse_iso_utc7(ev.get("event_end_datetime"))
        if ev_end is None and ev_start is not None:
            ev_end = ev_start + timedelta(hours=DEFAULT_EVENT_DURATION_HOURS)

        ev_pen = min(0, int(ev.get("penalty_credit") or 0))
        is_mand = bool(ev.get("is_mandatory", False)) or ev_pen < 0
        applied_pen = min(0, int(sub.get("penalty_credit") or 0))

        # 0. Pre-deadline warning for mandatory/penalty events (no deduction applied before confirmation)
        if is_mand and status in ("interested", "registered", "in_progress"):
            warn_deadline = reg_end or ev_end or ev_start
            if (
                warn_deadline is not None
                and now < warn_deadline <= now + timedelta(hours=MANDATORY_WARNING_WINDOW_HOURS)
            ):
                _emit_notification(ev, eid, NotificationType.MANDATORY_DEADLINE_WARNING)

        # 1. Registration phase milestones (`interested`)
        if status == "interested":
            if reg_start is not None and now >= reg_start and (reg_end is None or now <= reg_end):
                _emit_notification(ev, eid, NotificationType.REMINDER_REG)
            elif reg_end is not None and now > reg_end:
                status = _transition_status(eid, status, "missed")
                _emit_notification(ev, eid, NotificationType.MISSED_REGISTRATION)

        # 2. Attendance phase milestones (`registered`, `in_progress`)
        if status in ("registered", "in_progress") and ev_start is not None:
            effective_end = ev_end or (ev_start + timedelta(hours=DEFAULT_EVENT_DURATION_HOURS))
            upcoming_start = ev_start - timedelta(hours=UPCOMING_ATTEND_WINDOW_HOURS)

            if upcoming_start <= now < ev_start:
                _emit_notification(ev, eid, NotificationType.REMINDER_ATTEND)
            elif now >= ev_start:
                if status == "registered":
                    status = _transition_status(eid, status, "in_progress")
                if now <= effective_end:
                    _emit_notification(ev, eid, NotificationType.REMINDER_EVENT_START)

        # Avoid infinite re-prompting once a missed mandatory event already has confirmed penalty applied
        penalty_already_confirmed = status == "missed" and applied_pen < 0

        # 3. Post-event phase milestones (`now > ev_end`)
        if ev_end is not None and now > ev_end:
            if status == "in_progress":
                _emit_notification(ev, eid, NotificationType.REMINDER_EVIDENCE)
            elif status == "interested":
                status = _transition_status(eid, status, "missed")
                _emit_notification(ev, eid, NotificationType.MISSED_EVENT)

            if (status == "in_progress" or (is_mand and status == "missed")) and not penalty_already_confirmed:
                pen_label = f" (Bắt buộc · bỏ lỡ bị trừ {abs(ev_pen)}đ ĐRL)" if ev_pen < 0 else (
                    " (Hoạt động bắt buộc)" if is_mand else ""
                )
                result.prompts.append(
                    {
                        "prompt_type": "confirm_completion",
                        "event_id": eid,
                        "title": title,
                        "current_status": status,
                        "current_role": role,
                        "is_mandatory": is_mand,
                        "penalty_credit": ev_pen,
                        "applied_penalty": applied_pen,
                        "ended_at": ev_end.isoformat(),
                        "message": f"Sự kiện '{title}'{pen_label} đã kết thúc. Bạn có hoàn thành hoạt động này không?",
                    }
                )
        # 4. Post-registration prompt when event has not yet ended
        elif reg_end is not None and now > reg_end and status in ("interested", "missed") and not penalty_already_confirmed:
            pen_label = f" (Bắt buộc · bỏ lỡ bị trừ {abs(ev_pen)}đ ĐRL)" if ev_pen < 0 else (
                " (Hoạt động bắt buộc)" if is_mand else ""
            )
            result.prompts.append(
                {
                    "prompt_type": "confirm_registration",
                    "event_id": eid,
                    "title": title,
                    "current_status": status,
                    "current_role": role,
                    "is_mandatory": is_mand,
                    "penalty_credit": ev_pen,
                    "applied_penalty": applied_pen,
                    "deadline_at": reg_end.isoformat(),
                    "message": f"Đã qua hạn đăng ký '{title}'{pen_label}. Bạn đã đăng ký thành công chưa?",
                }
            )

    return result
