"""Progress Tracking (`PRG`) module package (`src/progress_tracking`)."""

from .tracker import (
    DEFAULT_EVENT_DURATION_HOURS,
    SEMESTER_END_THRESHOLD_PCT,
    UPCOMING_ATTEND_WINDOW_HOURS,
    VALID_SUBSCRIPTION_STATUSES,
    ProgressCheckResult,
    check_user_progress,
    check_user_semester_end_notifications,
    compute_user_semester_score_projection,
    parse_iso_utc7,
    run_semester_end_notification_check,
)

__all__ = [
    "DEFAULT_EVENT_DURATION_HOURS",
    "SEMESTER_END_THRESHOLD_PCT",
    "UPCOMING_ATTEND_WINDOW_HOURS",
    "VALID_SUBSCRIPTION_STATUSES",
    "ProgressCheckResult",
    "check_user_progress",
    "check_user_semester_end_notifications",
    "compute_user_semester_score_projection",
    "parse_iso_utc7",
    "run_semester_end_notification_check",
]
