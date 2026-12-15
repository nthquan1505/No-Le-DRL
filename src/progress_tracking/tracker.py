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

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from database import (
    DRLDatabaseManager,
    VALID_PROGRAMS,
    decode_json_list,
    get_drl_db,
    get_semester_progress,
    infer_event_semester,
    normalize_program,
)
from database.drl_db_manager import UTC7_TIMEZONE, parse_event_category
from src.credit_calculation.credit_calculator import (
    DEFAULT_MAX_CREDIT,
    CreditCalculator,
    finalize_completed_subscriptions,
    normalize_role,
)
from src.notification import (
    NotificationType,
    notify_milestone_reminder,
    notify_semester_milestone,
)

logger = logging.getLogger(__name__)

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
SEMESTER_END_THRESHOLD_PCT: int = 80


@dataclass
class ProgressCheckResult:
    """Structured output returned by `check_user_progress`."""

    user_id: str
    prompts: List[Dict[str, Any]] = field(default_factory=list)
    notifications_created: List[int] = field(default_factory=list)
    semester_notifications_created: List[int] = field(default_factory=list)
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


def compute_user_semester_score_projection(
    user_row: Mapping[str, Any],
    *,
    semester_label: str,
    program: Optional[str] = None,
    db: Optional[DRLDatabaseManager] = None,
    calc: Optional[CreditCalculator] = None,
) -> Dict[str, int]:
    """Compute `current_score`, Option A `expected_score`, and `target_score` for a user.

    - `current_score = max(0, min(100, raw_sum) + penalty_points)` (matching `client_controller.py`).
    - `expected_score` (Option A): sum of estimated credits from `registered` and `in_progress`
      non-cancelled subscriptions in `semester_label`, respecting remaining rubric category caps.
    """
    database = db if db is not None else get_drl_db()
    uid = str(user_row.get("user_id") or "").strip()
    prog = normalize_program(program or user_row.get("program"))

    max_caps = list(DEFAULT_MAX_CREDIT)
    school_id = user_row.get("school_id")
    if school_id is not None:
        r_row = database.fetch_one(
            "SELECT max_credit FROM rubric WHERE school_id = ?;",
            (int(school_id),),
            table="rubric",
        )
        if r_row:
            decoded_mc = decode_json_list(r_row.get("max_credit"), list(DEFAULT_MAX_CREDIT))
            max_caps = [
                int(decoded_mc[i]) if i < len(decoded_mc) else DEFAULT_MAX_CREDIT[i]
                for i in range(5)
            ]

    raw_credits = decode_json_list(user_row.get("credits"), [0, 0, 0, 0, 0])
    user_credits = [
        min(max_caps[i], max(0, int(raw_credits[i]) if i < len(raw_credits) else 0))
        for i in range(5)
    ]
    raw_sum = sum(user_credits)

    subs = database.fetch_all(
        "SELECT * FROM event_subscription WHERE user_id = ?;",
        (uid,),
        table="event_subscription",
    )
    per_event_penalty: Dict[int, int] = {}
    for s in subs:
        if str(s.get("status") or "").strip().lower() != "missed":
            continue
        if s.get("event_id") is None:
            continue
        pen = min(0, int(s.get("penalty_credit") or 0))
        if pen < 0:
            key = int(s["event_id"])
            if key not in per_event_penalty or pen < per_event_penalty[key]:
                per_event_penalty[key] = pen
    event_penalty = sum(per_event_penalty.values())
    manual_penalty = min(0, int(user_row.get("manual_penalty") or 0))
    penalty_points = max(-100, min(0, event_penalty + manual_penalty))

    current_score = max(0, min(100, raw_sum) + penalty_points)
    raw_user_target = user_row.get("target_score")
    user_target_score = (
        max(0, min(100, int(raw_user_target))) if raw_user_target is not None else None
    )
    target_score = (
        user_target_score
        if user_target_score is not None
        else (90 if current_score < 90 else 100)
    )

    active_subs = [
        s
        for s in subs
        if str(s.get("status") or "").strip().lower() in ("registered", "in_progress")
    ]
    expected_raw = 0
    if active_subs:
        eids = sorted({int(s["event_id"]) for s in active_subs})
        placeholders = ", ".join("?" for _ in eids)
        events_by_id: Dict[int, Dict[str, Any]] = {
            int(r["event_id"]): r
            for r in database.fetch_all(
                f"SELECT * FROM events WHERE event_id IN ({placeholders});",
                tuple(eids),
                table="events",
            )
        }
        remaining_caps = [max(0, max_caps[i] - user_credits[i]) for i in range(5)]
        credit_calc_instance = calc

        best_pts_by_event: Dict[int, Tuple[int, Optional[int]]] = {}
        for sub in active_subs:
            eid = int(sub["event_id"])
            ev = events_by_id.get(eid)
            if not ev or bool(ev.get("is_cancelled", False)):
                continue
            sub_sem = str(sub.get("semester") or "").strip() or (
                infer_event_semester(ev, program=prog) or ""
            )
            if semester_label and sub_sem and sub_sem.lower() != semester_label.lower():
                continue

            role = normalize_role(sub.get("role"))
            if role == "participant" and ev.get("min_credit") is not None:
                est_pts = max(0, int(ev["min_credit"]))
            else:
                try:
                    if credit_calc_instance is None:
                        credit_calc_instance = CreditCalculator(db=database)
                    est_pts = max(0, int(credit_calc_instance.credit_calc(ev, role=role) or 0))
                except Exception:
                    est_pts = max(0, int(ev.get("min_credit") or 0))

            cat_int, _ = parse_event_category(ev.get("category"))
            prev_pair = best_pts_by_event.get(eid)
            if prev_pair is None or est_pts > prev_pair[0]:
                best_pts_by_event[eid] = (est_pts, cat_int)

        for est_pts, cat_int in best_pts_by_event.values():
            if cat_int is not None and 1 <= cat_int <= 5:
                add_pts = min(est_pts, remaining_caps[cat_int - 1])
                remaining_caps[cat_int - 1] -= add_pts
                expected_raw += add_pts
            else:
                expected_raw += est_pts

    expected_score = min(max(0, 100 - current_score), max(0, expected_raw))
    return {
        "current_score": current_score,
        "expected_score": expected_score,
        "target_score": target_score,
        "projected_score": min(100, current_score + expected_score),
    }


def check_user_semester_end_notifications(
    user_id: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
    now_dt: Optional[datetime] = None,
    user_row: Optional[Mapping[str, Any]] = None,
    threshold_pct: int = SEMESTER_END_THRESHOLD_PCT,
) -> List[int]:
    """Emit end-of-semester notifications for a single non-graduated user if >=80% elapsed."""
    uid = str(user_id or "").strip()
    if not uid:
        return []

    database = db if db is not None else get_drl_db()
    now = _normalize_now(now_dt)

    u_row = user_row
    if u_row is None:
        u_row = database.fetch_one(
            "SELECT * FROM users WHERE user_id = ?;",
            (uid,),
            table="users",
        )
    if not u_row:
        return []
    if bool(u_row.get("graduated", False)):
        return []

    prog = normalize_program(u_row.get("program"))
    prog_info = get_semester_progress(now, program=prog, threshold_pct=threshold_pct)
    if not prog_info or not prog_info["is_past_threshold"]:
        return []

    sem_label = str(prog_info["semester"])
    sem_start_dt: datetime = prog_info["start_dt"]
    created: List[int] = []

    # 1. Unconditional semester summary reminder (idempotent per semester)
    nid_summary = notify_semester_milestone(
        uid,
        NotificationType.SEMESTER_SUMMARY_REMINDER,
        sem_start_dt,
        db=database,
        now_dt=now,
    )
    if nid_summary is not None:
        created.append(nid_summary)

    # 2. Low-score warning if current_score + expected_score < target_score
    proj = compute_user_semester_score_projection(
        u_row,
        semester_label=sem_label,
        program=prog,
        db=database,
    )
    if proj["current_score"] + proj["expected_score"] < proj["target_score"]:
        nid_low = notify_semester_milestone(
            uid,
            NotificationType.SEMESTER_LOW_SCORE_WARNING,
            sem_start_dt,
            db=database,
            now_dt=now,
        )
        if nid_low is not None:
            created.append(nid_low)

    return created


def run_semester_end_notification_check(
    *,
    db: Optional[DRLDatabaseManager] = None,
    now_dt: Optional[datetime] = None,
    threshold_pct: int = SEMESTER_END_THRESHOLD_PCT,
) -> Dict[str, int]:
    """One-time-per-(program, semester) check for >=80% end-of-semester notifications.

    Skips programs below 80% with 0 DB queries; once >=80%, queries only non-graduated
    users of that program who have not yet received `semester_summary_reminder` in the
    current semester.
    """
    database = db if db is not None else get_drl_db()
    now = _normalize_now(now_dt)
    users_checked = 0
    notifications_created = 0

    for prog in VALID_PROGRAMS:
        prog_info = get_semester_progress(now, program=prog, threshold_pct=threshold_pct)
        if not prog_info or not prog_info["is_past_threshold"]:
            continue

        sem_start_iso = prog_info["start_dt"].isoformat()
        pending_users = database.fetch_all(
            "SELECT u.* FROM users u "
            "WHERE COALESCE(u.graduated, FALSE) = FALSE "
            "  AND COALESCE(u.program, 'de_an') = ? "
            "  AND NOT EXISTS ("
            "      SELECT 1 FROM notifications n "
            "      WHERE n.user_id = u.user_id "
            "        AND n.type = ? "
            "        AND n.created_at >= ?"
            "  );",
            (prog, NotificationType.SEMESTER_SUMMARY_REMINDER, sem_start_iso),
            table="users",
        )
        for u_row in pending_users:
            uid = str(u_row.get("user_id") or "").strip()
            if not uid:
                continue
            try:
                created = check_user_semester_end_notifications(
                    uid,
                    db=database,
                    now_dt=now,
                    user_row=u_row,
                    threshold_pct=threshold_pct,
                )
                users_checked += 1
                notifications_created += len(created)
            except Exception as exc:
                logger.warning("Semester-end notification check failed for user_id=%s: %s", uid, exc)

    return {
        "users_checked": users_checked,
        "notifications_created": notifications_created,
    }


def check_user_progress(
    user_id: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
    now_dt: Optional[datetime] = None,
    finalize_credits: bool = True,
    include_semester_end: bool = True,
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

    # End-of-semester (>=80%) check — runs even if user has 0 active subscriptions
    if include_semester_end and hasattr(database, "insert_record"):
        sem_notifs = check_user_semester_end_notifications(uid, db=database, now_dt=now)
        if sem_notifs:
            result.semester_notifications_created.extend(sem_notifs)
            result.notifications_created.extend(sem_notifs)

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
