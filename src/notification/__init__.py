"""Notification (`NTF`) module package (`src/notification`)."""

from .dispatcher import EMAIL_ALLOWED_NOTIFICATION_TYPES
from .service import (
    EVENT_FIELD_LABELS_VI,
    NotificationType,
    format_event_change_content,
    format_milestone_content,
    format_semester_notification_content,
    get_user_notifications,
    mark_notifications_read,
    notify_events_changed,
    notify_milestone_reminder,
    notify_semester_milestone,
    translate_event_fields_vi,
)

__all__ = [
    "EMAIL_ALLOWED_NOTIFICATION_TYPES",
    "EVENT_FIELD_LABELS_VI",
    "NotificationType",
    "format_event_change_content",
    "format_milestone_content",
    "format_semester_notification_content",
    "get_user_notifications",
    "mark_notifications_read",
    "notify_events_changed",
    "notify_milestone_reminder",
    "notify_semester_milestone",
    "translate_event_fields_vi",
]
