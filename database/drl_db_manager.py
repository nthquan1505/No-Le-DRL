"""
Singleton Database Manager for No-Le-DRL (`drl_database.db` / PostgreSQL) based on SYSTEM_ARCHITECTURE.md.

Supports both:
- **PostgreSQL** (`psycopg` v3) when `DRL_DATABASE_URL` (or `db_url`) uses `postgresql://...` / `postgres://...`
- **SQLite** (`sqlite3`) fallback when using local `drl_database.db` or explicit `db_path` in tests

Tables managed:
1. `events`
2. `users`
3. `event_subscription`
4. `fanpages`
5. `notifications`
6. `rubric`

All timestamps use ISO-8601 format in UTC+7 (Asia/Ho_Chi_Minh).
List-of-values columns are stored as JSON-encoded `TEXT` arrays.
Map coordinates use `"lat,lng"` `TEXT` strings.
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, TypeVar, Union
from urllib.parse import urlparse, urlunparse
from zoneinfo import ZoneInfo

try:
    from config import DRL_DATABASE_URL, DRL_DB_PATH
except ImportError:
    DRL_DB_PATH = Path(__file__).resolve().parent.parent / "drl_database.db"
    DRL_DATABASE_URL = os.environ.get("DRL_DATABASE_URL", "").strip() or f"sqlite:///{DRL_DB_PATH.as_posix()}"

logger = logging.getLogger(__name__)

T = TypeVar("T")

try:
    UTC7_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    UTC7_TIMEZONE = timezone(timedelta(hours=7))


# JSON-encoded list columns per table for automatic serialization/deserialization
TABLE_JSON_LIST_FIELDS: Dict[str, Tuple[str, ...]] = {
    "events": (
        "keywords",
        "target_audience",
        "eligible_schools",
        "eligible_faculties",
        "topic",
        "format",
        "images_url",
    ),
    "users": ("weights", "credits", "preferred_topics", "preferred_formats"),
    "rubric": ("max_credit",),
}

BOOLEAN_FIELDS = frozenset(
    {
        "is_online",
        "is_cancelled",
        "is_mandatory",
        "is_read",
        "focus_mode",
        "has_completed_tour",
        "email_notifications_enabled",
        "graduated",
    }
)

ALLOWED_TABLES = frozenset(
    {
        "events",
        "users",
        "event_subscription",
        "fanpages",
        "notifications",
        "rubric",
        "rec_user_profile",
        "rec_behavior_log",
        "user_pet_state",
        "google_oauth_tokens",
        "user_followed_fanpages",
        "notification_deliveries",
        "semester_summaries",
    }
)

TABLE_PRIMARY_KEYS: Dict[str, Tuple[str, ...]] = {
    "rubric": ("school_id",),
    "events": ("event_id",),
    "users": ("user_id",),
    "event_subscription": ("user_id", "event_id", "role"),
    "fanpages": ("fanpage_id",),
    "notifications": ("notification_id",),
    "rec_user_profile": ("user_id",),
    "rec_behavior_log": ("log_id",),
    "user_pet_state": ("user_id",),
    "google_oauth_tokens": ("user_id",),
    "user_followed_fanpages": ("user_id", "fanpage_id"),
    "notification_deliveries": ("notification_id", "channel"),
    "semester_summaries": ("user_id", "semester"),
}

IDENTITY_PK_TABLES: Dict[str, str] = {
    "rubric": "school_id",
    "events": "event_id",
    "fanpages": "fanpage_id",
    "notifications": "notification_id",
    "rec_behavior_log": "log_id",
}

# Expected columns for safe in-place schema migration on existing SQLite databases
EXPECTED_NEW_COLUMNS_SQLITE: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "events": (
        ("is_cancelled", "BOOLEAN NOT NULL DEFAULT 0 CHECK (is_cancelled IN (0, 1))"),
        ("is_mandatory", "BOOLEAN NOT NULL DEFAULT 0 CHECK (is_mandatory IN (0, 1))"),
        ("penalty_credit", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0)"),
        ("coordinate", "TEXT"),
        ("registration_url", "TEXT"),
        ("parent_event_id", "INTEGER REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE"),
        ("moderation_status", "TEXT NOT NULL DEFAULT 'approved'"),
        ("eligible_schools", "TEXT NOT NULL DEFAULT '[]'"),
        ("eligible_faculties", "TEXT NOT NULL DEFAULT '[]'"),
        ("classification_review_json", "TEXT"),
    ),
    "users": (
        ("school_id", "INTEGER REFERENCES rubric (school_id) ON DELETE SET NULL ON UPDATE CASCADE"),
        ("faculty", "TEXT"),
        ("program", "TEXT NOT NULL DEFAULT 'de_an' CHECK (program IN ('de_an', 'dai_tra'))"),
        ("default_coordinate", "TEXT"),
        ("target_score", "INTEGER CHECK (target_score IS NULL OR (target_score >= 0 AND target_score <= 100))"),
        ("penalty_points", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_points <= 0)"),
        ("manual_penalty", "INTEGER NOT NULL DEFAULT 0 CHECK (manual_penalty <= 0)"),
        ("has_completed_tour", "BOOLEAN NOT NULL DEFAULT 0"),
        ("email_notifications_enabled", "BOOLEAN NOT NULL DEFAULT 1"),
        ("graduated", "BOOLEAN NOT NULL DEFAULT 0"),
    ),
    "event_subscription": (
        ("gain", "REAL CHECK (gain IS NULL OR (gain >= 0.0 AND gain <= 1.0))"),
        ("fit", "REAL CHECK (fit IS NULL OR (fit >= 0.0 AND fit <= 1.0))"),
        ("interested", "REAL CHECK (interested IS NULL OR (interested >= 0.0 AND interested <= 1.0))"),
        ("urgency", "REAL CHECK (urgency IS NULL OR (urgency >= 0.0 AND urgency <= 1.0))"),
        ("penalty_credit", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0)"),
        ("semester", "TEXT"),
    ),
    "fanpages": (
        ("facebook_url", "TEXT"),
    ),
    "notifications": (
        ("is_read", "BOOLEAN NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1))"),
        ("created_at", "TEXT"),
    ),
    "rubric": (
        ("school_name", "TEXT"),
    ),
    "user_pet_state": (
        ("pos_x", "REAL"),
        ("pos_y", "REAL"),
    ),
}

# Expected columns for safe in-place schema migration on existing PostgreSQL databases
EXPECTED_NEW_COLUMNS_POSTGRES: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "events": (
        ("is_cancelled", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("is_mandatory", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("penalty_credit", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0)"),
        ("coordinate", "TEXT"),
        ("registration_url", "TEXT"),
        ("parent_event_id", "INTEGER REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE"),
        ("moderation_status", "TEXT NOT NULL DEFAULT 'approved'"),
        ("eligible_schools", "TEXT NOT NULL DEFAULT '[]'"),
        ("eligible_faculties", "TEXT NOT NULL DEFAULT '[]'"),
        ("classification_review_json", "TEXT"),
    ),
    "users": (
        ("school_id", "INTEGER REFERENCES rubric (school_id) ON DELETE SET NULL ON UPDATE CASCADE"),
        ("faculty", "TEXT"),
        ("program", "TEXT NOT NULL DEFAULT 'de_an' CHECK (program IN ('de_an', 'dai_tra'))"),
        ("default_coordinate", "TEXT"),
        ("target_score", "INTEGER CHECK (target_score IS NULL OR (target_score >= 0 AND target_score <= 100))"),
        ("penalty_points", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_points <= 0)"),
        ("manual_penalty", "INTEGER NOT NULL DEFAULT 0 CHECK (manual_penalty <= 0)"),
        ("has_completed_tour", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("email_notifications_enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("graduated", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ),
    "event_subscription": (
        ("gain", "DOUBLE PRECISION CHECK (gain IS NULL OR (gain >= 0.0 AND gain <= 1.0))"),
        ("fit", "DOUBLE PRECISION CHECK (fit IS NULL OR (fit >= 0.0 AND fit <= 1.0))"),
        ("interested", "DOUBLE PRECISION CHECK (interested IS NULL OR (interested >= 0.0 AND interested <= 1.0))"),
        ("urgency", "DOUBLE PRECISION CHECK (urgency IS NULL OR (urgency >= 0.0 AND urgency <= 1.0))"),
        ("penalty_credit", "INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0)"),
        ("semester", "TEXT"),
    ),
    "fanpages": (
        ("facebook_url", "TEXT"),
    ),
    "notifications": (
        ("is_read", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("created_at", "TEXT"),
    ),
    "rubric": (
        ("school_name", "TEXT"),
    ),
    "user_pet_state": (
        ("pos_x", "DOUBLE PRECISION"),
        ("pos_y", "DOUBLE PRECISION"),
    ),
}

SCHEMA_SQL_SQLITE = """
CREATE TABLE IF NOT EXISTS rubric (
    school_id INTEGER PRIMARY KEY AUTOINCREMENT,
    school_name TEXT,
    max_credit TEXT NOT NULL DEFAULT '[20, 20, 20, 20, 20]'
);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    description TEXT,
    keywords TEXT NOT NULL DEFAULT '[]',
    is_online BOOLEAN NOT NULL DEFAULT 0 CHECK (is_online IN (0, 1)),
    is_cancelled BOOLEAN NOT NULL DEFAULT 0 CHECK (is_cancelled IN (0, 1)),
    reg_start_datetime TEXT,
    reg_end_datetime TEXT,
    event_start_datetime TEXT,
    event_end_datetime TEXT,
    location TEXT,
    coordinate TEXT,
    fee TEXT,
    target_audience TEXT NOT NULL DEFAULT '[]',
    eligible_schools TEXT NOT NULL DEFAULT '[]',
    eligible_faculties TEXT NOT NULL DEFAULT '[]',
    topic TEXT NOT NULL DEFAULT '[]',
    format TEXT NOT NULL DEFAULT '[]',
    award TEXT,
    registration_url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sources TEXT,
    post_url TEXT,
    images_url TEXT NOT NULL DEFAULT '[]',
    category TEXT,
    min_credit INTEGER,
    is_mandatory BOOLEAN NOT NULL DEFAULT 0 CHECK (is_mandatory IN (0, 1)),
    penalty_credit INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0),
    parent_event_id INTEGER REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE,
    moderation_status TEXT NOT NULL DEFAULT 'approved',
    classification_review_json TEXT
);

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT UNIQUE,
    password TEXT,
    email TEXT,
    school_id INTEGER,
    faculty TEXT,
    program TEXT NOT NULL DEFAULT 'de_an' CHECK (program IN ('de_an', 'dai_tra')),
    default_coordinate TEXT,
    start_year INTEGER,
    weights TEXT NOT NULL DEFAULT '[0.25, 0.25, 0.25, 0.25]',
    credits TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
    preferred_topics TEXT NOT NULL DEFAULT '[]',
    preferred_formats TEXT NOT NULL DEFAULT '[]',
    target_score INTEGER CHECK (target_score IS NULL OR (target_score >= 0 AND target_score <= 100)),
    penalty_points INTEGER NOT NULL DEFAULT 0 CHECK (penalty_points <= 0),
    manual_penalty INTEGER NOT NULL DEFAULT 0 CHECK (manual_penalty <= 0),
    has_completed_tour BOOLEAN NOT NULL DEFAULT 0,
    email_notifications_enabled BOOLEAN NOT NULL DEFAULT 1,
    graduated BOOLEAN NOT NULL DEFAULT 0,
    FOREIGN KEY (school_id) REFERENCES rubric (school_id) ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS event_subscription (
    user_id TEXT NOT NULL,
    event_id INTEGER NOT NULL,
    gain REAL CHECK (gain IS NULL OR (gain >= 0.0 AND gain <= 1.0)),
    fit REAL CHECK (fit IS NULL OR (fit >= 0.0 AND fit <= 1.0)),
    interested REAL CHECK (interested IS NULL OR (interested >= 0.0 AND interested <= 1.0)),
    urgency REAL CHECK (urgency IS NULL OR (urgency >= 0.0 AND urgency <= 1.0)),
    role TEXT NOT NULL DEFAULT 'participant' CHECK (role IN ('participant', 'host', 'collaborator')),
    status TEXT CHECK (status IS NULL OR status IN ('interested', 'registered', 'in_progress', 'done', 'missed')),
    credit INTEGER,
    penalty_credit INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0),
    other_awards TEXT,
    semester TEXT,
    PRIMARY KEY (user_id, event_id, role),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    FOREIGN KEY (event_id) REFERENCES events (event_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS fanpages (
    fanpage_id INTEGER PRIMARY KEY AUTOINCREMENT,
    fanpage_name TEXT,
    facebook_url TEXT UNIQUE,
    number_of_events INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    type TEXT,
    content TEXT,
    event_id INTEGER,
    is_read BOOLEAN NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    FOREIGN KEY (event_id) REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS rec_user_profile (
    user_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    declared_signature TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rec_behavior_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('click', 'save', 'joined', 'dismiss')),
    dismiss_reason TEXT,
    score_components_json TEXT,
    weights_before_json TEXT NOT NULL,
    weights_after_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_pet_state (
    user_id TEXT PRIMARY KEY,
    focus_mode BOOLEAN NOT NULL DEFAULT 0 CHECK (focus_mode IN (0, 1)),
    last_mood TEXT NOT NULL DEFAULT 'idle',
    pos_x REAL,
    pos_y REAL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS google_oauth_tokens (
    user_id TEXT PRIMARY KEY,
    access_token_enc TEXT NOT NULL,
    refresh_token_enc TEXT,
    expires_at REAL NOT NULL,
    scopes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS user_followed_fanpages (
    user_id TEXT NOT NULL,
    fanpage_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, fanpage_id),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    FOREIGN KEY (fanpage_id) REFERENCES fanpages (fanpage_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS notification_deliveries (
    notification_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    error_message TEXT,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (notification_id, channel),
    FOREIGN KEY (notification_id) REFERENCES notifications (notification_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS semester_summaries (
    user_id TEXT NOT NULL,
    semester TEXT NOT NULL,
    form_json TEXT NOT NULL DEFAULT '{}',
    auto_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
    final_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
    deduction_points INTEGER NOT NULL DEFAULT 0,
    total_score INTEGER NOT NULL DEFAULT 0,
    rank_code TEXT NOT NULL DEFAULT 'KEM',
    rank_label TEXT NOT NULL DEFAULT 'Chưa xếp loại',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted')),
    submitted_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, semester),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_semester_summaries_user ON semester_summaries (user_id, updated_at);

CREATE INDEX IF NOT EXISTS idx_events_unclassified ON events (category) WHERE is_cancelled = 0;
CREATE INDEX IF NOT EXISTS idx_events_uncredited ON events (min_credit) WHERE is_cancelled = 0;
CREATE INDEX IF NOT EXISTS idx_events_parent_event_id ON events (parent_event_id);
CREATE INDEX IF NOT EXISTS idx_users_school_id ON users (school_id);
CREATE INDEX IF NOT EXISTS idx_event_subscription_event_id ON event_subscription (event_id);
CREATE INDEX IF NOT EXISTS idx_event_subscription_user_semester ON event_subscription (user_id, semester);
CREATE INDEX IF NOT EXISTS idx_event_subscription_done_uncredited ON event_subscription (status, credit);
CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications (user_id, is_read, created_at);
CREATE INDEX IF NOT EXISTS idx_notifications_event_id ON notifications (event_id);
CREATE INDEX IF NOT EXISTS idx_rec_behavior_log_user_time ON rec_behavior_log (user_id, created_at);
"""

SCHEMA_STATEMENTS_POSTGRES: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS rubric (
        school_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        school_name TEXT,
        max_credit TEXT NOT NULL DEFAULT '[20, 20, 20, 20, 20]'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        event_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        title TEXT,
        description TEXT,
        keywords TEXT NOT NULL DEFAULT '[]',
        is_online BOOLEAN NOT NULL DEFAULT FALSE,
        is_cancelled BOOLEAN NOT NULL DEFAULT FALSE,
        reg_start_datetime TEXT,
        reg_end_datetime TEXT,
        event_start_datetime TEXT,
        event_end_datetime TEXT,
        location TEXT,
        coordinate TEXT,
        fee TEXT,
        target_audience TEXT NOT NULL DEFAULT '[]',
        eligible_schools TEXT NOT NULL DEFAULT '[]',
        eligible_faculties TEXT NOT NULL DEFAULT '[]',
        topic TEXT NOT NULL DEFAULT '[]',
        format TEXT NOT NULL DEFAULT '[]',
        award TEXT,
        registration_url TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        sources TEXT,
        post_url TEXT,
        images_url TEXT NOT NULL DEFAULT '[]',
        category TEXT,
        min_credit INTEGER,
        is_mandatory BOOLEAN NOT NULL DEFAULT FALSE,
        penalty_credit INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0),
        parent_event_id INTEGER REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE,
        moderation_status TEXT NOT NULL DEFAULT 'approved',
        classification_review_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        username TEXT UNIQUE,
        password TEXT,
        email TEXT,
        school_id INTEGER REFERENCES rubric (school_id) ON DELETE SET NULL ON UPDATE CASCADE,
        faculty TEXT,
        program TEXT NOT NULL DEFAULT 'de_an' CHECK (program IN ('de_an', 'dai_tra')),
        default_coordinate TEXT,
        start_year INTEGER,
        weights TEXT NOT NULL DEFAULT '[0.25, 0.25, 0.25, 0.25]',
        credits TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
        preferred_topics TEXT NOT NULL DEFAULT '[]',
        preferred_formats TEXT NOT NULL DEFAULT '[]',
        target_score INTEGER CHECK (target_score IS NULL OR (target_score >= 0 AND target_score <= 100)),
        penalty_points INTEGER NOT NULL DEFAULT 0 CHECK (penalty_points <= 0),
        manual_penalty INTEGER NOT NULL DEFAULT 0 CHECK (manual_penalty <= 0),
        has_completed_tour BOOLEAN NOT NULL DEFAULT FALSE,
        email_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
        graduated BOOLEAN NOT NULL DEFAULT FALSE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS event_subscription (
        user_id TEXT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        event_id INTEGER NOT NULL REFERENCES events (event_id) ON DELETE CASCADE ON UPDATE CASCADE,
        gain DOUBLE PRECISION CHECK (gain IS NULL OR (gain >= 0.0 AND gain <= 1.0)),
        fit DOUBLE PRECISION CHECK (fit IS NULL OR (fit >= 0.0 AND fit <= 1.0)),
        interested DOUBLE PRECISION CHECK (interested IS NULL OR (interested >= 0.0 AND interested <= 1.0)),
        urgency DOUBLE PRECISION CHECK (urgency IS NULL OR (urgency >= 0.0 AND urgency <= 1.0)),
        role TEXT NOT NULL DEFAULT 'participant' CHECK (role IN ('participant', 'host', 'collaborator')),
        status TEXT CHECK (status IS NULL OR status IN ('interested', 'registered', 'in_progress', 'done', 'missed')),
        credit INTEGER,
        penalty_credit INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0),
        other_awards TEXT,
        semester TEXT,
        PRIMARY KEY (user_id, event_id, role)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fanpages (
        fanpage_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        fanpage_name TEXT,
        facebook_url TEXT UNIQUE,
        number_of_events INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notifications (
        notification_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        type TEXT,
        content TEXT,
        event_id INTEGER REFERENCES events (event_id) ON DELETE SET NULL ON UPDATE CASCADE,
        is_read BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rec_user_profile (
        user_id TEXT PRIMARY KEY,
        state_json TEXT NOT NULL,
        declared_signature TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rec_behavior_log (
        log_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        user_id TEXT NOT NULL,
        event_id TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('click', 'save', 'joined', 'dismiss')),
        dismiss_reason TEXT,
        score_components_json TEXT,
        weights_before_json TEXT NOT NULL,
        weights_after_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_pet_state (
        user_id TEXT PRIMARY KEY,
        focus_mode BOOLEAN NOT NULL DEFAULT FALSE,
        last_mood TEXT NOT NULL DEFAULT 'idle',
        pos_x DOUBLE PRECISION,
        pos_y DOUBLE PRECISION,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS google_oauth_tokens (
        user_id TEXT PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        access_token_enc TEXT NOT NULL,
        refresh_token_enc TEXT,
        expires_at DOUBLE PRECISION NOT NULL,
        scopes TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_followed_fanpages (
        user_id TEXT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        fanpage_id INTEGER NOT NULL REFERENCES fanpages (fanpage_id) ON DELETE CASCADE ON UPDATE CASCADE,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, fanpage_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notification_deliveries (
        notification_id INTEGER NOT NULL REFERENCES notifications (notification_id) ON DELETE CASCADE ON UPDATE CASCADE,
        channel TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'sent',
        error_message TEXT,
        sent_at TEXT NOT NULL,
        PRIMARY KEY (notification_id, channel)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS semester_summaries (
        user_id TEXT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        semester TEXT NOT NULL,
        form_json TEXT NOT NULL DEFAULT '{}',
        auto_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
        final_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
        deduction_points INTEGER NOT NULL DEFAULT 0,
        total_score INTEGER NOT NULL DEFAULT 0,
        rank_code TEXT NOT NULL DEFAULT 'KEM',
        rank_label TEXT NOT NULL DEFAULT 'Chưa xếp loại',
        status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted')),
        submitted_at TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, semester)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_semester_summaries_user ON semester_summaries (user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_events_unclassified ON events (category) WHERE is_cancelled = FALSE",
    "CREATE INDEX IF NOT EXISTS idx_events_uncredited ON events (min_credit) WHERE is_cancelled = FALSE",
    "CREATE INDEX IF NOT EXISTS idx_events_parent_event_id ON events (parent_event_id)",
    "CREATE INDEX IF NOT EXISTS idx_users_school_id ON users (school_id)",
    "CREATE INDEX IF NOT EXISTS idx_event_subscription_event_id ON event_subscription (event_id)",
    "CREATE INDEX IF NOT EXISTS idx_event_subscription_user_semester ON event_subscription (user_id, semester)",
    "CREATE INDEX IF NOT EXISTS idx_event_subscription_done_uncredited ON event_subscription (status, credit)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications (user_id, is_read, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_event_id ON notifications (event_id)",
    "CREATE INDEX IF NOT EXISTS idx_rec_behavior_log_user_time ON rec_behavior_log (user_id, created_at)",
)

# Backwards-compatible alias
SCHEMA_SQL = SCHEMA_SQL_SQLITE

_INSERT_TABLE_RE = re.compile(r"^\s*INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", re.IGNORECASE)


def now_iso_utc7() -> str:
    """Return the current timestamp in ISO-8601 format with UTC+7 (Asia/Ho_Chi_Minh) offset."""
    return datetime.now(UTC7_TIMEZONE).isoformat()


_CATEGORY_SUB_RE = re.compile(r"^(?:c|mục\s*)?([1-5])\.(\d+[a-zA-Z]?)$", re.IGNORECASE)
_CATEGORY_MAJ_RE = re.compile(r"^(?:c|mục\s*)?([1-5])$", re.IGNORECASE)


def parse_event_category(raw: Any) -> Tuple[Optional[int], Optional[str]]:
    """Parse `events.category` (TEXT or legacy int) into `(major_cat_1_to_5, sub_criterion_ref)`.

    Examples:
      - `'1.6'` / `'C1.6'` -> `(1, '1.6')`
      - `'3'` / `'C3'` / `3` -> `(3, None)`
      - `'6.4'` -> `(None, '6.4')`
      - `None` / `''` -> `(None, None)`
    """
    if raw is None or isinstance(raw, bool):
        return None, None
    if isinstance(raw, int):
        return (raw, None) if 1 <= raw <= 5 else (None, None)
    s = str(raw).strip()
    if not s:
        return None, None
    if s == "6.4":
        return None, "6.4"
    m_sub = _CATEGORY_SUB_RE.match(s)
    if m_sub:
        maj = int(m_sub.group(1))
        return maj, f"{maj}.{m_sub.group(2)}"
    m_maj = _CATEGORY_MAJ_RE.match(s)
    if m_maj:
        return int(m_maj.group(1)), None
    return None, None


PROGRAM_DE_AN = "de_an"
PROGRAM_DAI_TRA = "dai_tra"
DEFAULT_PROGRAM = PROGRAM_DE_AN
VALID_PROGRAMS = (PROGRAM_DE_AN, PROGRAM_DAI_TRA)


def parse_program_strict(value: Any) -> Optional[str]:
    """Parse a user training program token strictly into `'de_an'` or `'dai_tra'`, or `None` if invalid."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    compact = re.sub(r"[\s\-_]+", "", text)
    if compact in ("dean", "đềán", "deán", "đềan", "3", "3hk", "3hocky", "3họckỳ"):
        return PROGRAM_DE_AN
    if compact in ("daitra", "đạitrà", "daitrà", "đạitra", "2", "2hk", "2hocky", "2họckỳ"):
        return PROGRAM_DAI_TRA
    if "đại trà" in text or "dai tra" in text or "dai_tra" in text:
        return PROGRAM_DAI_TRA
    if "đề án" in text or "de an" in text or "de_an" in text:
        return PROGRAM_DE_AN
    return None


def normalize_program(value: Any) -> str:
    """Normalize a training program value to `'de_an'` (default) or `'dai_tra'`."""
    return parse_program_strict(value) or DEFAULT_PROGRAM


def infer_semester_label(
    value: Union[datetime, str, None],
    program: Optional[str] = None,
) -> Optional[str]:
    """Infer semester label in `'HK1, 25-26'` format from an ISO timestamp or datetime.

    Evaluated in UTC+7 according to the user's training program (`users.program`):

    - `'de_an'` (Đề án — 3 học kỳ/năm, default):
      - HK1 (`YY-(YY+1)`): Sep 16 – Dec 31
      - HK2 (`(YY-1)-YY`): Jan 1 – May 15
      - HK3 (`(YY-1)-YY`): May 16 – Sep 15

    - `'dai_tra'` (Đại trà — 2 học kỳ/năm):
      - HK1 (`YY-(YY+1)` / `(YY-1)-YY`): Sep 15 – Jan 31 (next year)
      - HK2 (`(YY-1)-YY`): Feb 1 – Sep 14 (i.e. 01 Feb to before 15 Sep)
    """
    if value is None:
        return None
    dt: Optional[datetime] = None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC7_TIMEZONE)

    y = dt.year
    m = dt.month
    d = dt.day
    prog = normalize_program(program)

    if prog == PROGRAM_DAI_TRA:
        if (m == 9 and d >= 15) or m in (10, 11, 12):
            term = "HK1"
            y1, y2 = y % 100, (y + 1) % 100
        elif m == 1:
            term = "HK1"
            y1, y2 = (y - 1) % 100, y % 100
        else:
            term = "HK2"
            y1, y2 = (y - 1) % 100, y % 100
        return f"{term}, {y1:02d}-{y2:02d}"

    if (m == 9 and d >= 16) or m in (10, 11, 12):
        term = "HK1"
        y1, y2 = y % 100, (y + 1) % 100
    elif m in (1, 2, 3, 4) or (m == 5 and d <= 15):
        term = "HK2"
        y1, y2 = (y - 1) % 100, y % 100
    else:
        term = "HK3"
        y1, y2 = (y - 1) % 100, y % 100
    return f"{term}, {y1:02d}-{y2:02d}"


def infer_event_semester(
    ev_row: Optional[Dict[str, Any]],
    program: Optional[str] = None,
) -> Optional[str]:
    """Infer semester label for an event dict using its canonical anchor datetime and user program."""
    if not isinstance(ev_row, dict):
        return None
    anchor = (
        ev_row.get("event_start_datetime")
        or ev_row.get("reg_end_datetime")
        or ev_row.get("reg_start_datetime")
        or ev_row.get("event_end_datetime")
        or ev_row.get("created_at")
    )
    return infer_semester_label(anchor, program=program)


def infer_semester_end_datetime(
    semester_label: Optional[str],
    program: Optional[str] = None,
) -> Optional[str]:
    """Return the canonical UTC+7 end datetime ISO string for a semester label like `'HK1, 26-27'`.

    - `'de_an'` (3 học kỳ/năm):
      - `HK1, YY-(YY+1)` -> `YYYY-12-31T23:59:00+07:00`
      - `HK2, YY-(YY+1)` -> `(YYYY+1)-05-14T23:59:00+07:00`
      - `HK3, YY-(YY+1)` -> `(YYYY+1)-09-14T23:59:00+07:00`
    - `'dai_tra'` (2 học kỳ/năm):
      - `HK1, YY-(YY+1)` -> `(YYYY+1)-01-31T23:59:00+07:00`
      - `HK2, YY-(YY+1)` -> `(YYYY+1)-09-14T23:59:00+07:00`
    """
    text = str(semester_label or "").strip()
    if not text:
        return None
    m = re.match(r"^(HK[123])\s*,\s*(\d{2})-(\d{2})$", text, re.IGNORECASE)
    if not m:
        return None
    term = m.group(1).upper()
    y1 = int(m.group(2))
    start_year = (1900 + y1) if y1 >= 90 else (2000 + y1)
    prog = normalize_program(program)
    if prog == PROGRAM_DAI_TRA:
        if term == "HK1":
            return f"{start_year + 1:04d}-01-31T23:59:00+07:00"
        return f"{start_year + 1:04d}-09-14T23:59:00+07:00"
    if term == "HK1":
        return f"{start_year:04d}-12-31T23:59:00+07:00"
    if term == "HK2":
        return f"{start_year + 1:04d}-05-14T23:59:00+07:00"
    return f"{start_year + 1:04d}-09-14T23:59:00+07:00"


def get_semester_date_bounds(
    semester_label: Optional[str],
    program: Optional[str] = None,
) -> Optional[Tuple[datetime, datetime]]:
    """Return `(start_dt, end_dt)` in UTC+7 for a semester label & training program.

    - `'de_an'` (3 học kỳ/năm):
      - `HK1, YY-(YY+1)`: `YYYY-09-16 00:00:00` .. `YYYY-12-31 23:59:59`
      - `HK2, YY-(YY+1)`: `(YYYY+1)-01-01 00:00:00` .. `(YYYY+1)-05-15 23:59:59`
      - `HK3, YY-(YY+1)`: `(YYYY+1)-05-16 00:00:00` .. `(YYYY+1)-09-15 23:59:59`
    - `'dai_tra'` (2 học kỳ/năm):
      - `HK1, YY-(YY+1)`: `YYYY-09-15 00:00:00` .. `(YYYY+1)-01-31 23:59:59`
      - `HK2, YY-(YY+1)`: `(YYYY+1)-02-01 00:00:00` .. `(YYYY+1)-09-14 23:59:59`
    """
    text = str(semester_label or "").strip()
    if not text:
        return None
    m = re.match(r"^(HK[123])\s*,\s*(\d{2})-(\d{2})$", text, re.IGNORECASE)
    if not m:
        return None
    term = m.group(1).upper()
    y1 = int(m.group(2))
    start_year = (1900 + y1) if y1 >= 90 else (2000 + y1)
    prog = normalize_program(program)

    if prog == PROGRAM_DAI_TRA:
        if term == "HK1":
            return (
                datetime(start_year, 9, 15, 0, 0, 0, tzinfo=UTC7_TIMEZONE),
                datetime(start_year + 1, 1, 31, 23, 59, 59, tzinfo=UTC7_TIMEZONE),
            )
        return (
            datetime(start_year + 1, 2, 1, 0, 0, 0, tzinfo=UTC7_TIMEZONE),
            datetime(start_year + 1, 9, 14, 23, 59, 59, tzinfo=UTC7_TIMEZONE),
        )

    if term == "HK1":
        return (
            datetime(start_year, 9, 16, 0, 0, 0, tzinfo=UTC7_TIMEZONE),
            datetime(start_year, 12, 31, 23, 59, 59, tzinfo=UTC7_TIMEZONE),
        )
    if term == "HK2":
        return (
            datetime(start_year + 1, 1, 1, 0, 0, 0, tzinfo=UTC7_TIMEZONE),
            datetime(start_year + 1, 5, 15, 23, 59, 59, tzinfo=UTC7_TIMEZONE),
        )
    return (
        datetime(start_year + 1, 5, 16, 0, 0, 0, tzinfo=UTC7_TIMEZONE),
        datetime(start_year + 1, 9, 15, 23, 59, 59, tzinfo=UTC7_TIMEZONE),
    )


def get_semester_progress(
    now_dt: Optional[datetime] = None,
    *,
    program: Optional[str] = None,
    threshold_pct: int = 80,
) -> Optional[Dict[str, Any]]:
    """Compute semester timeline progress (`0..100`) and whether `pct >= threshold_pct`."""
    if now_dt is None:
        now = datetime.now(UTC7_TIMEZONE)
    elif now_dt.tzinfo is None:
        now = now_dt.replace(tzinfo=UTC7_TIMEZONE)
    else:
        now = now_dt.astimezone(UTC7_TIMEZONE)

    prog = normalize_program(program)
    sem_label = infer_semester_label(now, program=prog)
    if not sem_label:
        return None
    bounds = get_semester_date_bounds(sem_label, program=prog)
    if not bounds:
        return None
    start_dt, end_dt = bounds
    total_sec = max(1.0, (end_dt - start_dt).total_seconds())
    elapsed_sec = (now - start_dt).total_seconds()
    raw_ratio = elapsed_sec / total_sec
    pct = int(round(min(100.0, max(0.0, raw_ratio * 100.0))))
    remaining_sec = max(0.0, (end_dt - now).total_seconds())
    days_left = int((remaining_sec + 86399.0) // 86400.0) if remaining_sec > 0 else 0
    return {
        "semester": sem_label,
        "program": prog,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "pct": pct,
        "days_left": days_left,
        "is_past_threshold": pct >= int(threshold_pct),
    }


def to_iso_utc7(value: Union[datetime, str, None]) -> Optional[str]:
    """Normalize a datetime or ISO string to UTC+7 ISO-8601 format."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=UTC7_TIMEZONE) if value.tzinfo is None else value.astimezone(UTC7_TIMEZONE)
        return dt.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        dt = parsed.replace(tzinfo=UTC7_TIMEZONE) if parsed.tzinfo is None else parsed.astimezone(UTC7_TIMEZONE)
        return dt.isoformat()
    except ValueError:
        return text


def _strip_wrapping_quotes(text: str) -> str:
    """Strip outer matching single or double quotes around a JSON array literal (e.g. `'[1, 2]'`)."""
    s = text.strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        inner = s[1:-1].strip()
        if inner.startswith("[") and inner.endswith("]"):
            s = inner
        else:
            break
    return s


def encode_json_list(value: Any, default: Optional[List[Any]] = None) -> str:
    """Safely encode a Python list (or JSON string) into a JSON array string."""
    fallback_list = [] if default is None else default
    if value is None:
        return json.dumps(fallback_list, ensure_ascii=False)
    if isinstance(value, str):
        stripped = _strip_wrapping_quotes(value)
        if not stripped:
            return json.dumps(fallback_list, ensure_ascii=False)
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return json.dumps(parsed, ensure_ascii=False)
        except Exception:
            return json.dumps([stripped], ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False)
    return json.dumps(fallback_list, ensure_ascii=False)


def decode_json_list(value: Any, default: Optional[List[Any]] = None) -> List[Any]:
    """Safely decode a JSON array string into a Python list with fallback."""
    fallback_list = [] if default is None else list(default)
    if value is None:
        return fallback_list
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        stripped = _strip_wrapping_quotes(value)
        if not stripped:
            return fallback_list
        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, list) else fallback_list
        except Exception:
            return fallback_list
    return fallback_list


def _is_postgres_url(url: str) -> bool:
    low = (url or "").strip().lower()
    return low.startswith(("postgresql://", "postgres://", "postgresql+psycopg://", "postgresql+psycopg2://"))


def _normalize_postgres_dsn(url: str) -> str:
    cleaned = url.strip()
    for prefix in ("postgresql+psycopg://", "postgresql+psycopg2://", "postgres://"):
        if cleaned.lower().startswith(prefix):
            cleaned = "postgresql://" + cleaned[len(prefix):]
            break
    return cleaned


def _mask_dsn(dsn: str) -> str:
    """Return a safe display string for logs/health_check with password redacted."""
    try:
        parsed = urlparse(dsn)
        if parsed.password:
            user = parsed.username or ""
            host = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            netloc = f"{user}:***@{host}{port}"
            return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))
    except Exception:
        pass
    return dsn


def _adapt_sql_for_postgres(query: str, has_params: bool = True) -> str:
    """
    Translate SQLite-style `?` positional placeholders (and `:name` named placeholders)
    to `psycopg` `%s` / `%(name)s` placeholders without touching quoted string literals or comments.
    Also escapes literal `%` characters when parameters are bound so psycopg doesn't misread them.
    """
    if not has_params:
        return query

    out: List[str] = []
    n = len(query)
    i = 0
    in_single = False
    in_double = False

    while i < n:
        ch = query[i]

        if in_single:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and query[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_single = False
            elif ch == "%":
                out.append("%")
            i += 1
            continue

        if in_double:
            out.append(ch)
            if ch == '"':
                if i + 1 < n and query[i + 1] == '"':
                    out.append('"')
                    i += 2
                    continue
                in_double = False
            elif ch == "%":
                out.append("%")
            i += 1
            continue

        # Line comment `-- ...`
        if ch == "-" and i + 1 < n and query[i + 1] == "-":
            nl = query.find("\n", i)
            segment = query[i:] if nl == -1 else query[i:nl]
            out.append(segment.replace("%", "%%"))
            if nl == -1:
                break
            i = nl
            continue

        # Block comment `/* ... */`
        if ch == "/" and i + 1 < n and query[i + 1] == "*":
            end = query.find("*/", i + 2)
            segment = query[i:] if end == -1 else query[i : end + 2]
            out.append(segment.replace("%", "%%"))
            if end == -1:
                break
            i = end + 2
            continue

        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue

        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue

        if ch == "?":
            out.append("%s")
            i += 1
            continue

        # Named parameter `:param_name` (avoid PostgreSQL `::type` cast)
        if ch == ":":
            if i + 1 < n and query[i + 1] == ":":
                out.append("::")
                i += 2
                continue
            if i + 1 < n and (query[i + 1].isalpha() or query[i + 1] == "_"):
                j = i + 2
                while j < n and (query[j].isalnum() or query[j] == "_"):
                    j += 1
                param_name = query[i + 1 : j]
                out.append(f"%({param_name})s")
                i = j
                continue

        if ch == "%":
            # Preserve existing `%s` or `%(name)s` if caller already wrote psycopg syntax
            if i + 1 < n and (query[i + 1] == "s" or query[i + 1] == "("):
                out.append("%")
            else:
                out.append("%%")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class _PostgresConnectionProxy:
    """
    Thin wrapper around `psycopg.Connection` yielded inside `with db.transaction() as conn:`
    so existing callers using `?` placeholders (`conn.execute("... ? ...", params)`) work seamlessly.
    """

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, query: str, params: Optional[Union[Sequence[Any], Dict[str, Any]]] = None) -> Any:
        has_params = params is not None and len(params) > 0 if hasattr(params, "__len__") else params is not None
        adapted = _adapt_sql_for_postgres(query, has_params=has_params)
        if has_params:
            return self._conn.execute(adapted, params)
        return self._conn.execute(query)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class DRLDatabaseManager:
    """
    Thread-safe Singleton Database Manager for No-Le-DRL (`PostgreSQL` or `SQLite`).

    Provides:
    - Automatic dialect selection (`postgresql` via `DRL_DATABASE_URL` or `sqlite` via `db_path`)
    - Thread-local persistent connections with auto-reconnect and retry on transient lock/network errors
    - Safe query helpers (`fetch_one`, `fetch_all`, `fetch_scalar`, `execute_write`, `execute_many`)
      with transaction rollback and configurable fallback return values on errors
    """

    _instance: Optional["DRLDatabaseManager"] = None
    _instance_lock = threading.Lock()

    def __new__(
        cls,
        db_path: Optional[Union[str, Path]] = None,
        busy_timeout_ms: int = 5000,
        max_retries: int = 3,
        db_url: Optional[str] = None,
    ) -> "DRLDatabaseManager":
        with cls._instance_lock:
            if cls._instance is None:
                instance = super().__new__(cls)
                instance._initialized = False
                cls._instance = instance
        return cls._instance

    def __init__(
        self,
        db_path: Optional[Union[str, Path]] = None,
        busy_timeout_ms: int = 5000,
        max_retries: int = 3,
        db_url: Optional[str] = None,
    ) -> None:
        if getattr(self, "_initialized", False):
            return
        with self._instance_lock:
            if getattr(self, "_initialized", False):
                return

            resolved_url, resolved_path, dialect = self._resolve_target(db_path=db_path, db_url=db_url)
            self.dialect: str = dialect
            self.is_postgres: bool = dialect == "postgresql"
            self.is_sqlite: bool = dialect == "sqlite"
            self.db_url: str = resolved_url
            self.db_path: Path = resolved_path
            self.target_label: str = _mask_dsn(resolved_url) if self.is_postgres else str(resolved_path)

            self.busy_timeout_ms: int = max(1000, int(busy_timeout_ms))
            self.max_retries: int = max(1, int(max_retries))
            self._local = threading.local()
            self._schema_ready = False
            self.initialize_schema()
            atexit.register(self.close_connection)
            self._initialized = True

    @staticmethod
    def _resolve_target(
        db_path: Optional[Union[str, Path]],
        db_url: Optional[str],
    ) -> Tuple[str, Path, str]:
        """Resolve `(db_url, db_path, dialect)` from explicit arguments or environment configuration."""
        if db_url and db_url.strip():
            raw = db_url.strip()
            if _is_postgres_url(raw):
                return _normalize_postgres_dsn(raw), Path(DRL_DB_PATH), "postgresql"
            if raw.lower().startswith("sqlite:///"):
                p = Path(raw[len("sqlite:///"):])
                return raw, p, "sqlite"
            p = Path(raw)
            return f"sqlite:///{p.as_posix()}", p, "sqlite"

        if db_path is not None:
            if isinstance(db_path, str) and _is_postgres_url(db_path):
                return _normalize_postgres_dsn(db_path), Path(DRL_DB_PATH), "postgresql"
            if isinstance(db_path, str) and db_path.strip().lower().startswith("sqlite:///"):
                p = Path(db_path.strip()[len("sqlite:///"):])
                return db_path.strip(), p, "sqlite"
            p = Path(db_path)
            return f"sqlite:///{p.as_posix()}", p, "sqlite"

        env_url = os.environ.get("DRL_DATABASE_URL", "").strip() or str(DRL_DATABASE_URL or "").strip()
        if env_url and _is_postgres_url(env_url):
            return _normalize_postgres_dsn(env_url), Path(DRL_DB_PATH), "postgresql"
        if env_url.lower().startswith("sqlite:///"):
            p = Path(env_url[len("sqlite:///"):])
            return env_url, p, "sqlite"

        default_path = Path(DRL_DB_PATH)
        return f"sqlite:///{default_path.as_posix()}", default_path, "sqlite"

    @classmethod
    def get_instance(
        cls,
        db_path: Optional[Union[str, Path]] = None,
        db_url: Optional[str] = None,
    ) -> "DRLDatabaseManager":
        """Return the singleton DRLDatabaseManager instance."""
        return cls(db_path=db_path, db_url=db_url)

    @classmethod
    def reset_instance(cls) -> None:
        """Close active thread connection and reset singleton instance (primarily for testing)."""
        with cls._instance_lock:
            if cls._instance is not None:
                cls._instance.close_connection()
                cls._instance = None

    @staticmethod
    def _import_psycopg() -> Tuple[Any, Any]:
        try:
            import psycopg
            from psycopg.rows import dict_row
            return psycopg, dict_row
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL URL configured for DRLDatabaseManager, but `psycopg` is not installed. "
                "Run: pip install \"psycopg[binary]>=3.2.0\""
            ) from exc

    POSTGRES_HEALTHCHECK_TTL_SEC: float = 30.0

    def _create_connection(self) -> Any:
        if self.is_postgres:
            psycopg, dict_row = self._import_psycopg()
            timeout_sec = max(15, int(round(self.busy_timeout_ms / 1000.0)))
            conn = psycopg.connect(
                self.db_url,
                connect_timeout=timeout_sec,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
                row_factory=dict_row,
                autocommit=False,
            )
            return conn

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists() and self.db_path.resolve() == Path(DRL_DB_PATH).resolve():
            seed_path = Path(DRL_DB_PATH).resolve().parent / "data" / "drl_database.seed.db"
            if seed_path.is_file():
                shutil.copy2(seed_path, self.db_path)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=self.busy_timeout_ms / 1000.0,
            detect_types=sqlite3.PARSE_DECLTYPES,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms};")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def _is_connection_usable(self, conn: Optional[Any]) -> bool:
        if conn is None:
            return False
        try:
            if self.is_postgres:
                if getattr(conn, "closed", False) or getattr(conn, "broken", False):
                    return False
                # Clear aborted transaction state before health probe if idle in error
                info = getattr(conn, "info", None)
                if info is not None and getattr(info, "transaction_status", 0) == 3:  # INERROR
                    conn.rollback()
                last_ok = float(getattr(self._local, "last_verified_at", 0.0) or 0.0)
                if last_ok > 0.0 and (time.monotonic() - last_ok) < self.POSTGRES_HEALTHCHECK_TTL_SEC:
                    return True
            conn.execute("SELECT 1;")
            if self.is_postgres:
                info = getattr(conn, "info", None)
                if info is not None and getattr(info, "transaction_status", 0) == 2:  # INTRANS from SELECT 1
                    conn.rollback()
                self._local.last_verified_at = time.monotonic()
            return True
        except Exception:
            if self.is_postgres:
                self._local.last_verified_at = 0.0
            return False

    def get_connection(self) -> Any:
        """Return a healthy thread-local database connection, reconnecting automatically if needed."""
        conn: Optional[Any] = getattr(self._local, "conn", None)
        if not self._is_connection_usable(conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = self._create_connection()
            self._local.conn = conn
            if self.is_postgres:
                self._local.last_verified_at = time.monotonic()
        elif self.is_sqlite:
            conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def close_connection(self) -> None:
        """Close the current thread's database connection if open."""
        conn: Optional[Any] = getattr(self._local, "conn", None)
        self._local.last_verified_at = 0.0
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                logger.debug("Error while closing %s connection: %s", self.dialect, exc)
            finally:
                self._local.conn = None

    def checkpoint(self) -> None:
        """Run a WAL checkpoint on SQLite; safe no-op on PostgreSQL."""
        if self.is_sqlite:
            with self.transaction() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """
        Context manager for atomic read/write transactions.
        Commits on success, rolls back cleanly on any exception.
        """
        conn = self.get_connection()
        exposed_conn = _PostgresConnectionProxy(conn) if self.is_postgres else conn
        try:
            yield exposed_conn
            conn.commit()
            if self.is_postgres:
                self._local.last_verified_at = time.monotonic()
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_exc:
                logger.warning("Failed to roll back transaction cleanly: %s", rb_exc)
                self.close_connection()
            raise

    def _execute_cursor(
        self,
        conn: Any,
        query: str,
        params: Union[Sequence[Any], Dict[str, Any]] = (),
    ) -> Any:
        has_params = bool(params) if isinstance(params, (list, tuple, dict)) else bool(params)
        if self.is_postgres:
            sql = _adapt_sql_for_postgres(query, has_params=has_params)
            return conn.execute(sql, params) if has_params else conn.execute(query)
        return conn.execute(query, params)

    def _run_with_retry(
        self,
        operation: Callable[[Any], T],
        fallback: T,
        is_write: bool = False,
        raise_on_error: bool = False,
    ) -> T:
        """
        Execute a database operation with automatic retry on transient lock/connection errors,
        transaction rollback on failure, and safe fallback value return.
        """
        last_error: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                conn = self.get_connection()
                result = operation(conn)
                if is_write:
                    conn.commit()
                elif self.is_postgres:
                    # End implicit read-only transaction cleanly so connection doesn't sit 'idle in transaction'
                    info = getattr(conn, "info", None)
                    if info is not None and getattr(info, "transaction_status", 0) == 2:
                        conn.commit()
                if self.is_postgres:
                    self._local.last_verified_at = time.monotonic()
                return result
            except sqlite3.OperationalError as exc:
                last_error = exc
                self._safe_rollback()
                msg = str(exc).lower()
                is_locked = "locked" in msg or "busy" in msg
                if is_locked and attempt < self.max_retries:
                    backoff = 0.05 * (2 ** (attempt - 1))
                    logger.warning(
                        "SQLite busy/locked (attempt %d/%d), retrying in %.2fs: %s",
                        attempt,
                        self.max_retries,
                        backoff,
                        exc,
                    )
                    time.sleep(backoff)
                    continue
                if not is_locked:
                    self.close_connection()
                break
            except Exception as exc:
                last_error = exc
                self._safe_rollback()
                if self.is_postgres:
                    msg = str(exc).lower()
                    is_transient = any(
                        tok in msg
                        for tok in (
                            "deadlock detected",
                            "could not serialize",
                            "connection is closed",
                            "server closed the connection",
                            "consuming input failed",
                            "terminating connection",
                            "connection timeout",
                            "connection reset",
                            "broken pipe",
                            "eof detected",
                            "failed to resolve host",
                            "getaddrinfo",
                            "could not translate host name",
                            "name or service not known",
                            "temporary failure in name resolution",
                            "network is unreachable",
                            "connection refused",
                            "ssl syscall error",
                        )
                    )
                    if is_transient and attempt < self.max_retries:
                        self.close_connection()
                        backoff = 0.25 * (2 ** (attempt - 1))
                        logger.warning(
                            "PostgreSQL transient error (attempt %d/%d), retrying in %.2fs: %s",
                            attempt,
                            self.max_retries,
                            backoff,
                            exc,
                        )
                        time.sleep(backoff)
                        continue
                break

        logger.error("Database operation failed on %s: %s", self.target_label, last_error)
        if raise_on_error and last_error is not None:
            raise last_error
        return fallback

    def _safe_rollback(self) -> None:
        conn: Optional[Any] = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                self.close_connection()

    def initialize_schema(self) -> bool:
        """Create the 6 DRL architecture tables, migrate missing columns, and create indexes."""
        if self.is_postgres:
            def _init_pg(conn: Any) -> bool:
                existing_tables = {
                    row["table_name"]
                    for row in conn.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE';"
                    ).fetchall()
                }
                for table, cols in EXPECTED_NEW_COLUMNS_POSTGRES.items():
                    if table in existing_tables:
                        existing_cols = {
                            row["column_name"]
                            for row in conn.execute(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_schema = current_schema() AND table_name = %s;",
                                (table,),
                            ).fetchall()
                        }
                        for col_name, col_def in cols:
                            if col_name not in existing_cols:
                                conn.execute(
                                    f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col_name} {col_def};"
                                )
                for stmt in SCHEMA_STATEMENTS_POSTGRES:
                    conn.execute(stmt)
                if "events" in existing_tables:
                    cat_col = conn.execute(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'events' AND column_name = 'category';"
                    ).fetchone()
                    if cat_col and str(cat_col.get("data_type") or "").lower() in ("integer", "smallint", "bigint"):
                        cat_checks = conn.execute(
                            "SELECT conname, pg_get_constraintdef(oid) AS condef "
                            "FROM pg_constraint "
                            "WHERE conrelid = 'events'::regclass AND contype = 'c';"
                        ).fetchall()
                        for chk in cat_checks:
                            if "category" in str(chk.get("condef") or ""):
                                conn.execute(
                                    f"ALTER TABLE events DROP CONSTRAINT IF EXISTS \"{chk['conname']}\";"
                                )
                        conn.execute(
                            "ALTER TABLE events ALTER COLUMN category TYPE TEXT USING category::TEXT;"
                        )
                if "event_subscription" in existing_tables:
                    status_checks = conn.execute(
                        "SELECT conname, pg_get_constraintdef(oid) AS condef "
                        "FROM pg_constraint "
                        "WHERE conrelid = 'event_subscription'::regclass AND contype = 'c';"
                    ).fetchall()
                    needs_status_upgrade = False
                    for chk in status_checks:
                        condef = str(chk.get("condef") or "")
                        if "status" in condef and "missed" not in condef:
                            conn.execute(
                                f"ALTER TABLE event_subscription DROP CONSTRAINT IF EXISTS \"{chk['conname']}\";"
                            )
                            needs_status_upgrade = True
                    if needs_status_upgrade:
                        conn.execute(
                            "ALTER TABLE event_subscription "
                            "ADD CONSTRAINT event_subscription_status_check "
                            "CHECK (status IS NULL OR status IN ('interested', 'registered', 'in_progress', 'done', 'missed'));"
                        )
                    # Upgrade PK from (user_id, event_id) to (user_id, event_id, role) if needed
                    pk_cols_pg = [
                        r["column_name"]
                        for r in conn.execute(
                            """
                            SELECT kcu.column_name
                            FROM information_schema.table_constraints tc
                            JOIN information_schema.key_column_usage kcu
                              ON tc.constraint_name = kcu.constraint_name
                             AND tc.table_schema = kcu.table_schema
                            WHERE tc.table_schema = current_schema()
                              AND tc.table_name = 'event_subscription'
                              AND tc.constraint_type = 'PRIMARY KEY'
                            ORDER BY kcu.ordinal_position;
                            """
                        ).fetchall()
                    ]
                    if pk_cols_pg and "role" not in pk_cols_pg:
                        conn.execute(
                            "UPDATE event_subscription SET role = 'participant' WHERE role IS NULL OR TRIM(role) = '';"
                        )
                        conn.execute(
                            "ALTER TABLE event_subscription ALTER COLUMN role SET DEFAULT 'participant';"
                        )
                        conn.execute(
                            "ALTER TABLE event_subscription ALTER COLUMN role SET NOT NULL;"
                        )
                        pk_con = conn.execute(
                            "SELECT conname FROM pg_constraint "
                            "WHERE conrelid = 'event_subscription'::regclass AND contype = 'p';"
                        ).fetchone()
                        if pk_con and pk_con.get("conname"):
                            conn.execute(
                                f"ALTER TABLE event_subscription DROP CONSTRAINT IF EXISTS \"{pk_con['conname']}\";"
                            )
                        conn.execute(
                            "ALTER TABLE event_subscription ADD PRIMARY KEY (user_id, event_id, role);"
                        )
                # Backfill event_subscription.semester from events dates + users.program
                ev_pg_cols = {
                    row["column_name"]
                    for row in conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'events';"
                    ).fetchall()
                }
                if "event_start_datetime" in ev_pg_cols:
                    sub_rows = conn.execute(
                        """
                        SELECT es.user_id, es.event_id, u.program,
                               e.event_start_datetime, e.reg_end_datetime, e.reg_start_datetime,
                               e.event_end_datetime, e.created_at
                        FROM event_subscription es
                        JOIN events e ON e.event_id = es.event_id
                        LEFT JOIN users u ON u.user_id = es.user_id
                        WHERE es.semester IS NULL OR TRIM(es.semester) = '';
                        """
                    ).fetchall()
                    for sr in sub_rows:
                        sem_val = infer_event_semester(dict(sr), program=sr.get("program"))
                        if sem_val:
                            conn.execute(
                                "UPDATE event_subscription SET semester = %s WHERE user_id = %s AND event_id = %s;",
                                (sem_val, sr["user_id"], sr["event_id"]),
                            )
                # Drop legacy events.semester column now that semester lives in event_subscription
                if "semester" in ev_pg_cols:
                    conn.execute("DROP INDEX IF EXISTS idx_events_semester;")
                    conn.execute("ALTER TABLE events DROP COLUMN IF EXISTS semester;")
                self._schema_ready = True
                return True

            return self._run_with_retry(_init_pg, fallback=False, is_write=True, raise_on_error=True)

        def _init_sqlite(conn: sqlite3.Connection) -> bool:
            existing_tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            }
            for table, cols in EXPECTED_NEW_COLUMNS_SQLITE.items():
                if table in existing_tables:
                    existing_cols = {
                        row["name"] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()
                    }
                    for col_name, col_def in cols:
                        if col_name not in existing_cols:
                            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def};")
            if "event_subscription" in existing_tables:
                ddl_row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'event_subscription';"
                ).fetchone()
                ddl_sql = str(ddl_row["sql"] or "") if ddl_row else ""
                es_pk_cols = [
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(event_subscription);").fetchall()
                    if int(row["pk"] or 0) > 0
                ]
                needs_es_rebuild = bool(ddl_sql and ("'missed'" not in ddl_sql or "role" not in es_pk_cols))
                if needs_es_rebuild:
                    conn.commit()
                    conn.execute("PRAGMA foreign_keys = OFF;")
                    conn.executescript(
                        """
                        BEGIN TRANSACTION;
                        CREATE TABLE event_subscription_new (
                            user_id TEXT NOT NULL,
                            event_id INTEGER NOT NULL,
                            gain REAL CHECK (gain IS NULL OR (gain >= 0.0 AND gain <= 1.0)),
                            fit REAL CHECK (fit IS NULL OR (fit >= 0.0 AND fit <= 1.0)),
                            interested REAL CHECK (interested IS NULL OR (interested >= 0.0 AND interested <= 1.0)),
                            urgency REAL CHECK (urgency IS NULL OR (urgency >= 0.0 AND urgency <= 1.0)),
                            role TEXT NOT NULL DEFAULT 'participant' CHECK (role IN ('participant', 'host', 'collaborator')),
                            status TEXT CHECK (status IS NULL OR status IN ('interested', 'registered', 'in_progress', 'done', 'missed')),
                            credit INTEGER,
                            penalty_credit INTEGER NOT NULL DEFAULT 0 CHECK (penalty_credit <= 0),
                            other_awards TEXT,
                            semester TEXT,
                            PRIMARY KEY (user_id, event_id, role),
                            FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
                            FOREIGN KEY (event_id) REFERENCES events (event_id) ON DELETE CASCADE ON UPDATE CASCADE
                        );
                        INSERT INTO event_subscription_new (
                            user_id, event_id, gain, fit, interested, urgency, role, status, credit, penalty_credit, other_awards, semester
                        )
                        SELECT
                            user_id, event_id, gain, fit, interested, urgency,
                            COALESCE(NULLIF(TRIM(role), ''), 'participant'),
                            status, credit, COALESCE(penalty_credit, 0), other_awards, semester
                        FROM event_subscription;
                        DROP TABLE event_subscription;
                        ALTER TABLE event_subscription_new RENAME TO event_subscription;
                        COMMIT;
                        """
                    )
                    conn.execute("PRAGMA foreign_keys = ON;")
            conn.executescript(SCHEMA_SQL_SQLITE)
            conn.execute("PRAGMA foreign_keys = ON;")
            # Backfill event_subscription.semester from events dates + users.program
            ev_cols = {row["name"] for row in conn.execute("PRAGMA table_info(events);").fetchall()}
            if "event_start_datetime" in ev_cols:
                sub_rows = conn.execute(
                    """
                    SELECT es.user_id, es.event_id, u.program,
                           e.event_start_datetime, e.reg_end_datetime, e.reg_start_datetime,
                           e.event_end_datetime, e.created_at
                    FROM event_subscription es
                    JOIN events e ON e.event_id = es.event_id
                    LEFT JOIN users u ON u.user_id = es.user_id
                    WHERE es.semester IS NULL OR TRIM(es.semester) = '';
                    """
                ).fetchall()
                for sr in sub_rows:
                    sr_dict = dict(sr)
                    sem_val = infer_event_semester(sr_dict, program=sr_dict.get("program"))
                    if sem_val:
                        conn.execute(
                            "UPDATE event_subscription SET semester = ? WHERE user_id = ? AND event_id = ?;",
                            (sem_val, sr_dict["user_id"], sr_dict["event_id"]),
                        )
            # Drop legacy events.semester column now that semester lives in event_subscription
            if "semester" in ev_cols:
                conn.execute("DROP INDEX IF EXISTS idx_events_semester;")
                conn.execute("ALTER TABLE events DROP COLUMN semester;")
            self._schema_ready = True
            return True

        return self._run_with_retry(_init_sqlite, fallback=False, is_write=True, raise_on_error=True)

    def sync_identity_sequences(self, tables: Optional[Sequence[str]] = None) -> None:
        """
        Synchronize PostgreSQL IDENTITY sequences to `MAX(pk)` after inserting rows with explicit IDs.
        Safe no-op on SQLite.
        """
        if not self.is_postgres:
            return
        target_tables = list(tables) if tables is not None else list(IDENTITY_PK_TABLES.keys())

        def _sync(conn: Any) -> None:
            for tbl in target_tables:
                pk_col = IDENTITY_PK_TABLES.get(tbl)
                if not pk_col:
                    continue
                conn.execute(
                    f"""
                    SELECT setval(
                        pg_get_serial_sequence(%s, %s),
                        GREATEST(COALESCE((SELECT MAX({pk_col}) FROM {tbl}), 1), 1),
                        (SELECT COUNT(*) > 0 FROM {tbl})
                    );
                    """,
                    (tbl, pk_col),
                )

        self._run_with_retry(_sync, fallback=None, is_write=True, raise_on_error=False)

    @classmethod
    def _resolve_json_fields(
        cls,
        table: Optional[str] = None,
        json_list_fields: Sequence[str] = (),
    ) -> Tuple[str, ...]:
        if json_list_fields:
            return tuple(json_list_fields)
        if table:
            return TABLE_JSON_LIST_FIELDS.get(table, ())
        return ()

    @staticmethod
    def _row_to_dict(
        row: Any,
        json_list_fields: Sequence[str] = (),
    ) -> Dict[str, Any]:
        data = dict(row)
        for field in json_list_fields:
            if field in data:
                data[field] = decode_json_list(data[field])
        for bfield in BOOLEAN_FIELDS:
            if bfield in data and data[bfield] is not None:
                data[bfield] = bool(data[bfield])
        return data

    @staticmethod
    def _first_column_value(row: Any) -> Any:
        if isinstance(row, dict):
            return next(iter(row.values())) if row else None
        return row[0]

    # ------------------------------------------------------------------
    # Core Query & Execution Methods (with Safe Error Fallbacks)
    # ------------------------------------------------------------------

    def fetch_one(
        self,
        query: str,
        params: Union[Sequence[Any], Dict[str, Any]] = (),
        fallback: Optional[Dict[str, Any]] = None,
        json_list_fields: Sequence[str] = (),
        table: Optional[str] = None,
        raise_on_error: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Execute a SELECT query and return the first row as a dict, or `fallback`."""
        fields = self._resolve_json_fields(table=table, json_list_fields=json_list_fields)

        def _op(conn: Any) -> Optional[Dict[str, Any]]:
            cur = self._execute_cursor(conn, query, params)
            row = cur.fetchone()
            cur.close()
            if row is None:
                return fallback
            return self._row_to_dict(row, json_list_fields=fields)

        return self._run_with_retry(
            _op, fallback=fallback, is_write=False, raise_on_error=raise_on_error
        )

    def fetch_all(
        self,
        query: str,
        params: Union[Sequence[Any], Dict[str, Any]] = (),
        fallback: Optional[List[Dict[str, Any]]] = None,
        json_list_fields: Sequence[str] = (),
        table: Optional[str] = None,
        raise_on_error: bool = False,
    ) -> List[Dict[str, Any]]:
        """Execute a SELECT query and return all rows as a list of dicts, or `fallback` (defaults to `[]`)."""
        safe_fallback: List[Dict[str, Any]] = [] if fallback is None else fallback
        fields = self._resolve_json_fields(table=table, json_list_fields=json_list_fields)

        def _op(conn: Any) -> List[Dict[str, Any]]:
            cur = self._execute_cursor(conn, query, params)
            rows = cur.fetchall()
            cur.close()
            return [self._row_to_dict(r, json_list_fields=fields) for r in rows]

        return self._run_with_retry(
            _op, fallback=safe_fallback, is_write=False, raise_on_error=raise_on_error
        )

    def fetch_scalar(
        self,
        query: str,
        params: Union[Sequence[Any], Dict[str, Any]] = (),
        fallback: Any = None,
        raise_on_error: bool = False,
    ) -> Any:
        """Execute a SELECT query and return the first column of the first row, or `fallback`."""
        def _op(conn: Any) -> Any:
            cur = self._execute_cursor(conn, query, params)
            row = cur.fetchone()
            cur.close()
            return self._first_column_value(row) if row is not None else fallback

        return self._run_with_retry(
            _op, fallback=fallback, is_write=False, raise_on_error=raise_on_error
        )

    def execute_write(
        self,
        query: str,
        params: Union[Sequence[Any], Dict[str, Any]] = (),
        return_lastrowid: bool = False,
        fallback: Optional[Any] = None,
        raise_on_error: bool = False,
    ) -> Optional[Any]:
        """
        Execute an INSERT/UPDATE/DELETE statement atomically.
        Returns generated primary key / `lastrowid` when `return_lastrowid=True`,
        otherwise `cursor.rowcount`, or `fallback` on failure.
        """
        def _op(conn: Any) -> Optional[Any]:
            effective_query = query
            if self.is_postgres and return_lastrowid and "returning " not in query.lower():
                m = _INSERT_TABLE_RE.match(query)
                if m:
                    tbl = m.group(1).lower()
                    pk_col = IDENTITY_PK_TABLES.get(tbl)
                    if pk_col:
                        effective_query = query.rstrip().rstrip(";") + f" RETURNING {pk_col}"

            cur = self._execute_cursor(conn, effective_query, params)
            if return_lastrowid:
                if self.is_postgres:
                    if getattr(cur, "description", None):
                        row = cur.fetchone()
                        out = self._first_column_value(row) if row is not None else cur.rowcount
                    else:
                        out = cur.rowcount
                else:
                    out = cur.lastrowid
            else:
                out = cur.rowcount
            cur.close()
            return out

        return self._run_with_retry(
            _op, fallback=fallback, is_write=True, raise_on_error=raise_on_error
        )

    def execute_many(
        self,
        query: str,
        seq_of_params: Iterable[Union[Sequence[Any], Dict[str, Any]]],
        fallback: int = 0,
        raise_on_error: bool = False,
    ) -> int:
        """Execute a batch INSERT/UPDATE/DELETE statement atomically and return affected row count."""
        params_list = list(seq_of_params)
        if not params_list:
            return 0

        def _op(conn: Any) -> int:
            effective_query = _adapt_sql_for_postgres(query, has_params=True) if self.is_postgres else query
            cur = conn.cursor()
            cur.executemany(effective_query, params_list)
            count = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else len(params_list)
            cur.close()
            return count

        return self._run_with_retry(
            _op, fallback=fallback, is_write=True, raise_on_error=raise_on_error
        )

    # ------------------------------------------------------------------
    # Table-Aware Convenience Helpers for System Modules
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_table(table: str) -> str:
        if table not in ALLOWED_TABLES:
            raise ValueError(f"Unsupported DRL table {table!r}. Expected one of {sorted(ALLOWED_TABLES)}.")
        return table

    @staticmethod
    def _validate_identifier(identifier: str) -> str:
        if not identifier or not identifier.replace("_", "").isalnum():
            raise ValueError(f"Unsafe SQL identifier: {identifier!r}")
        return identifier

    def _prepare_payload(self, table: str, data: Dict[str, Any], is_insert: bool = False) -> Dict[str, Any]:
        payload = dict(data)
        json_fields = TABLE_JSON_LIST_FIELDS.get(table, ())
        for field in json_fields:
            if field in payload and not isinstance(payload[field], str):
                payload[field] = encode_json_list(payload[field])

        for bfield in BOOLEAN_FIELDS:
            if bfield in payload and payload[bfield] is not None:
                payload[bfield] = bool(payload[bfield]) if self.is_postgres else int(bool(payload[bfield]))

        now_str = now_iso_utc7()
        if table == "events":
            if is_insert:
                payload["created_at"] = to_iso_utc7(payload.get("created_at")) or now_str
            payload["updated_at"] = to_iso_utc7(payload.get("updated_at")) or now_str
            if "category" in payload and payload["category"] is not None:
                cat_s = str(payload["category"]).strip()
                payload["category"] = cat_s if cat_s else None
            # `semester` is now per-user in `event_subscription`, not stored in `events`
            payload.pop("semester", None)
            for dt_col in (
                "reg_start_datetime",
                "reg_end_datetime",
                "event_start_datetime",
                "event_end_datetime",
            ):
                if dt_col in payload and payload[dt_col] is not None:
                    payload[dt_col] = to_iso_utc7(payload[dt_col])
        elif table == "users":
            if "program" in payload:
                payload["program"] = normalize_program(payload["program"])
        elif table == "event_subscription":
            if is_insert:
                role_s = str(payload.get("role") or "").strip().lower()
                payload["role"] = role_s if role_s in ("participant", "host", "collaborator") else "participant"
            elif "role" in payload:
                role_s = str(payload.get("role") or "").strip().lower()
                payload["role"] = role_s if role_s in ("participant", "host", "collaborator") else "participant"
            if "semester" in payload and payload["semester"] is not None:
                sem_s = str(payload["semester"]).strip()
                payload["semester"] = sem_s if sem_s else None
            elif is_insert and payload.get("user_id") is not None and payload.get("event_id") is not None:
                ev_row = self.fetch_one(
                    "SELECT event_start_datetime, reg_end_datetime, reg_start_datetime, event_end_datetime, created_at "
                    "FROM events WHERE event_id = ?;",
                    (int(payload["event_id"]),),
                )
                u_row = self.fetch_one(
                    "SELECT program FROM users WHERE user_id = ?;",
                    (str(payload["user_id"]),),
                )
                payload["semester"] = infer_event_semester(
                    ev_row,
                    program=normalize_program((u_row or {}).get("program")),
                )
        elif table == "notifications":
            if is_insert:
                payload["created_at"] = to_iso_utc7(payload.get("created_at")) or now_str
            elif "created_at" in payload and payload["created_at"] is not None:
                payload["created_at"] = to_iso_utc7(payload["created_at"])

        return payload

    def insert_record(
        self,
        table: str,
        data: Dict[str, Any],
        or_replace: bool = False,
        fallback: Any = None,
        raise_on_error: bool = False,
    ) -> Any:
        """
        Insert a record into one of the DRL tables, handling UTC+7 timestamps and JSON list fields.
        Returns primary key value (or tuple for `event_subscription`), or `fallback` on failure.
        """
        self._validate_table(table)
        payload = self._prepare_payload(table, data, is_insert=True)
        if not payload:
            return fallback

        cols = [self._validate_identifier(k) for k in payload.keys()]
        values = [payload[c] for c in cols]

        if self.is_postgres:
            pk_cols = TABLE_PRIMARY_KEYS[table]
            placeholders = ", ".join(["%s"] * len(cols))
            conflict_sql = ""
            if or_replace:
                non_pk_cols = [c for c in cols if c not in pk_cols]
                if non_pk_cols:
                    updates_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in non_pk_cols)
                    conflict_sql = f" ON CONFLICT ({', '.join(pk_cols)}) DO UPDATE SET {updates_clause}"
                else:
                    conflict_sql = f" ON CONFLICT ({', '.join(pk_cols)}) DO NOTHING"

            returning_cols = ", ".join(pk_cols)
            sql = (
                f"INSERT INTO {table} ({', '.join(cols)}) "
                f"VALUES ({placeholders}){conflict_sql} RETURNING {returning_cols}"
            )

            def _pg_insert(conn: Any) -> Any:
                cur = conn.execute(sql, values)
                row = cur.fetchone()
                cur.close()
                ident_pk = IDENTITY_PK_TABLES.get(table)
                if ident_pk and ident_pk in payload and payload[ident_pk] is not None:
                    conn.execute(
                        f"""
                        SELECT setval(
                            pg_get_serial_sequence(%s, %s),
                            GREATEST(COALESCE((SELECT MAX({ident_pk}) FROM {table}), 1), 1),
                            (SELECT COUNT(*) > 0 FROM {table})
                        );
                        """,
                        (table, ident_pk),
                    )
                if row is None:
                    if len(pk_cols) == 1 and pk_cols[0] in payload:
                        return payload[pk_cols[0]]
                    if len(pk_cols) == 2 and all(k in payload for k in pk_cols):
                        return (payload[pk_cols[0]], payload[pk_cols[1]])
                    return None
                if len(pk_cols) == 1:
                    return row[pk_cols[0]]
                return tuple(row[k] for k in pk_cols)

            return self._run_with_retry(
                _pg_insert, fallback=fallback, is_write=True, raise_on_error=raise_on_error
            )

        placeholders = ", ".join(["?"] * len(cols))
        verb = "INSERT OR REPLACE INTO" if or_replace else "INSERT INTO"
        sql = f"{verb} {table} ({', '.join(cols)}) VALUES ({placeholders})"

        lastrowid = self.execute_write(
            sql,
            values,
            return_lastrowid=True,
            fallback=None,
            raise_on_error=raise_on_error,
        )
        if lastrowid is None:
            return fallback
        if table == "users" and "user_id" in payload:
            return payload["user_id"]
        if table == "rubric" and "school_id" in payload:
            return payload["school_id"]
        if table == "event_subscription" and "user_id" in payload and "event_id" in payload:
            return (payload["user_id"], payload["event_id"])
        return lastrowid

    def update_records(
        self,
        table: str,
        updates: Dict[str, Any],
        where: Dict[str, Any],
        fallback: int = 0,
        raise_on_error: bool = False,
    ) -> int:
        """
        Update matching rows in one of the DRL tables.
        Automatically refreshes `updated_at` on `events` if not explicitly provided.
        """
        self._validate_table(table)
        if not updates or not where:
            return fallback

        payload = self._prepare_payload(table, updates, is_insert=False)
        set_cols = [self._validate_identifier(k) for k in payload.keys()]
        where_cols = [self._validate_identifier(k) for k in where.keys()]
        ph = "%s" if self.is_postgres else "?"

        set_clause = ", ".join(f"{c} = {ph}" for c in set_cols)
        where_clause = " AND ".join(f"{c} = {ph}" for c in where_cols)
        sql = f"UPDATE {table} SET {set_clause} WHERE {where_clause}"
        where_vals = [
            (bool(where[c]) if self.is_postgres else int(bool(where[c])))
            if c in BOOLEAN_FIELDS and where[c] is not None
            else where[c]
            for c in where_cols
        ]
        params = [payload[c] for c in set_cols] + where_vals

        res = self.execute_write(
            sql,
            params,
            return_lastrowid=False,
            fallback=fallback,
            raise_on_error=raise_on_error,
        )
        return fallback if res is None else int(res)

    def delete_records(
        self,
        table: str,
        where: Dict[str, Any],
        fallback: int = 0,
        raise_on_error: bool = False,
    ) -> int:
        """Delete matching rows in one of the DRL tables and return deleted row count."""
        self._validate_table(table)
        if not where:
            return fallback
        where_cols = [self._validate_identifier(k) for k in where.keys()]
        ph = "%s" if self.is_postgres else "?"
        where_clause = " AND ".join(f"{c} = {ph}" for c in where_cols)
        sql = f"DELETE FROM {table} WHERE {where_clause}"
        params = [
            (bool(where[c]) if self.is_postgres else int(bool(where[c])))
            if c in BOOLEAN_FIELDS and where[c] is not None
            else where[c]
            for c in where_cols
        ]
        res = self.execute_write(
            sql,
            params,
            return_lastrowid=False,
            fallback=fallback,
            raise_on_error=raise_on_error,
        )
        return fallback if res is None else int(res)

    def recalculate_user_subscription_semesters(
        self,
        user_id: str,
        program: Optional[str] = None,
    ) -> int:
        """Recompute `event_subscription.semester` for all subscriptions of `user_id` using their `program`."""
        uid = str(user_id or "").strip()
        if not uid:
            return 0
        if program is None:
            u_row = self.fetch_one("SELECT program FROM users WHERE user_id = ?;", (uid,), table="users")
            eff_program = normalize_program((u_row or {}).get("program"))
        else:
            eff_program = normalize_program(program)

        rows = self.fetch_all(
            """
            SELECT es.event_id, es.semester AS current_semester,
                   e.event_start_datetime, e.reg_end_datetime, e.reg_start_datetime,
                   e.event_end_datetime, e.created_at
            FROM event_subscription es
            JOIN events e ON e.event_id = es.event_id
            WHERE es.user_id = ?;
            """,
            (uid,),
        )
        if not rows:
            return 0

        updated = 0
        ph = "%s" if self.is_postgres else "?"
        with self.transaction() as conn:
            for r in rows:
                new_sem = infer_event_semester(r, program=eff_program)
                if new_sem != r.get("current_semester"):
                    conn.execute(
                        f"UPDATE event_subscription SET semester = {ph} WHERE user_id = {ph} AND event_id = {ph};",
                        (new_sem, uid, int(r["event_id"])),
                    )
                    updated += 1
        return updated

    def recalculate_event_subscription_semesters_for_event(self, event_id: int) -> int:
        """Recompute `event_subscription.semester` for all subscribers of `event_id` after event dates change."""
        eid = int(event_id)
        rows = self.fetch_all(
            """
            SELECT es.user_id, es.semester AS current_semester, u.program,
                   e.event_start_datetime, e.reg_end_datetime, e.reg_start_datetime,
                   e.event_end_datetime, e.created_at
            FROM event_subscription es
            JOIN events e ON e.event_id = es.event_id
            LEFT JOIN users u ON u.user_id = es.user_id
            WHERE es.event_id = ?;
            """,
            (eid,),
        )
        if not rows:
            return 0

        updated = 0
        ph = "%s" if self.is_postgres else "?"
        with self.transaction() as conn:
            for r in rows:
                new_sem = infer_event_semester(r, program=r.get("program"))
                if new_sem != r.get("current_semester"):
                    conn.execute(
                        f"UPDATE event_subscription SET semester = {ph} WHERE user_id = {ph} AND event_id = {ph};",
                        (new_sem, str(r["user_id"]), eid),
                    )
                    updated += 1
        return updated

    # ------------------------------------------------------------------
    # Introspection & Health Diagnostics
    # ------------------------------------------------------------------

    def health_check(self) -> Dict[str, Any]:
        """Verify connection, foreign key enforcement, and existence of all 6 required tables."""
        tables = self.get_table_names()
        if self.is_postgres:
            fk_enabled = bool(self.fetch_scalar("SELECT 1;", fallback=0))
        else:
            fk_enabled = bool(self.fetch_scalar("PRAGMA foreign_keys;", fallback=0))
        missing = sorted(ALLOWED_TABLES - set(tables))
        return {
            "ok": len(missing) == 0 and fk_enabled,
            "dialect": self.dialect,
            "db_target": self.target_label,
            "db_path": str(self.db_path),
            "foreign_keys": fk_enabled,
            "tables": tables,
            "missing_tables": missing,
            "checked_at": now_iso_utc7(),
        }

    def get_table_names(self) -> List[str]:
        """Return user-defined table names in the DRL database."""
        if self.is_postgres:
            rows = self.fetch_all(
                "SELECT table_name AS name FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
                "ORDER BY table_name;"
            )
            return [str(r["name"]) for r in rows if r["name"] in ALLOWED_TABLES or not str(r["name"]).startswith("pg_")]

        rows = self.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        return [str(r["name"]) for r in rows]

    def get_table_schema(self, table: str) -> List[Dict[str, Any]]:
        """
        Return column metadata for a given DRL table in `PRAGMA table_info`-compatible format
        (`cid`, `name`, `type`, `notnull`, `dflt_value`, `pk`).
        """
        self._validate_table(table)
        if self.is_postgres:
            pk_cols = set(TABLE_PRIMARY_KEYS.get(table, ()))
            rows = self.fetch_all(
                """
                SELECT
                    ordinal_position - 1 AS cid,
                    column_name AS name,
                    UPPER(data_type) AS type,
                    CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull,
                    column_default AS dflt_value
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = %s
                ORDER BY ordinal_position ASC;
                """,
                (table,),
            )
            for idx, r in enumerate(rows):
                r["pk"] = (idx + 1) if r["name"] in pk_cols else 0
            return rows

        return self.fetch_all(f"PRAGMA table_info({table});")


def get_drl_db(
    db_path: Optional[Union[str, Path]] = None,
    db_url: Optional[str] = None,
) -> DRLDatabaseManager:
    """Module-level convenience accessor for the singleton `DRLDatabaseManager`."""
    return DRLDatabaseManager.get_instance(db_path=db_path, db_url=db_url)


if __name__ == "__main__":
    db = get_drl_db()
    status = db.health_check()
    print(json.dumps(status, indent=2, ensure_ascii=False))
