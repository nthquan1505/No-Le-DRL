"""Progress Tracking (`PRG`) module package (`src/progress_tracking`)."""

from .tracker import (
    DEFAULT_EVENT_DURATION_HOURS,
    UPCOMING_ATTEND_WINDOW_HOURS,
    VALID_SUBSCRIPTION_STATUSES,
    ProgressCheckResult,
    check_user_progress,
    parse_iso_utc7,
)

__all__ = [
    "DEFAULT_EVENT_DURATION_HOURS",
    "UPCOMING_ATTEND_WINDOW_HOURS",
    "VALID_SUBSCRIPTION_STATUSES",
    "ProgressCheckResult",
    "check_user_progress",
    "parse_iso_utc7",
]
