"""Notification (`NTF`) module package (`src/notification`)."""

from .service import (
    NotificationType,
    format_event_change_content,
    format_milestone_content,
    get_user_notifications,
    mark_notifications_read,
    notify_events_changed,
    notify_milestone_reminder,
)

__all__ = [
    "NotificationType",
    "format_event_change_content",
    "format_milestone_content",
    "get_user_notifications",
    "mark_notifications_read",
    "notify_events_changed",
    "notify_milestone_reminder",
]
