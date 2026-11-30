"""SQLite Behavior & Profile State Store for P4/P8 Recommendation Engine.

Manages two standalone tables (`rec_user_profile`, `rec_behavior_log`) directly
via stdlib `sqlite3`, without modifying `database/drl_db_manager.py` or adding
foreign keys to `users` (D-P8-6).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union
from zoneinfo import ZoneInfo

from src.recommendation.user_profile import (
    VALID_BEHAVIOR_ACTIONS,
    UserProfileState,
)

try:
    UTC7_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    UTC7_TIMEZONE = timezone(timedelta(hours=7))


def _now_iso_utc7() -> str:
    """Return current timestamp formatted as ISO-8601 in UTC+7."""
    return datetime.now(UTC7_TIMEZONE).isoformat()


def compute_declared_signature(
    weight_preset: str,
    interest_chips: Sequence[str] = (),
    free_text: Optional[str] = None,
) -> str:
    """Compute SHA-1 hex signature of cold-start onboarding declaration (D-P8-11)."""
    cleaned_chips = sorted(
        dict.fromkeys(str(c).strip() for c in (interest_chips or ()) if str(c).strip())
    )
    sig_payload = {
        "weight_preset": str(weight_preset).strip(),
        "interest_chips": cleaned_chips,
        "free_text": str(free_text or "").strip(),
    }
    return hashlib.sha1(
        json.dumps(sig_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


_SCHEMA_SQL = """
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

CREATE INDEX IF NOT EXISTS idx_rec_behavior_log_user_time
    ON rec_behavior_log (user_id, created_at);
"""


class RecProfileStore:
    """SQLite store persisting P4 `UserProfileState` and user behavior logs."""

    def __init__(self, db_path: Union[Path, str]) -> None:
        self._raw_db_path = str(db_path)
        self.db_path = Path(db_path)
        if self._raw_db_path != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._raw_db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    def load_state(self, user_id: str) -> Optional[Tuple[UserProfileState, str]]:
        """Load persisted `(UserProfileState, declared_signature)` for `user_id`, or `None`."""
        uid = str(user_id).strip()
        if not uid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json, declared_signature FROM rec_user_profile WHERE user_id = ?",
                (uid,),
            ).fetchone()
        if row is None:
            return None
        data = json.loads(row["state_json"])
        return UserProfileState.from_dict(data), str(row["declared_signature"])

    def save_state(self, state: UserProfileState, declared_signature: str) -> None:
        """Upsert `UserProfileState` and its `declared_signature` into `rec_user_profile`."""
        uid = str(state.profile.user_id).strip()
        if not uid:
            raise ValueError("state.profile.user_id must be a non-empty string.")
        sig = str(declared_signature).strip()
        if not sig:
            raise ValueError("declared_signature must be a non-empty string.")

        now_iso = _now_iso_utc7()
        state_json = json.dumps(state.to_dict(), ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rec_user_profile (
                    user_id, state_json, declared_signature, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    declared_signature = excluded.declared_signature,
                    updated_at = excluded.updated_at
                """,
                (uid, state_json, sig, now_iso, now_iso),
            )

    def append_behavior(
        self,
        *,
        user_id: str,
        event_id: str,
        action: str,
        dismiss_reason: Optional[str],
        score_components: Optional[Dict[str, float]],
        weights_before: Dict[str, float],
        weights_after: Dict[str, float],
    ) -> int:
        """Append one behavior log record and return its integer `log_id`."""
        uid = str(user_id).strip()
        if not uid:
            raise ValueError("user_id must be a non-empty string.")
        eid = str(event_id).strip()
        if not eid:
            raise ValueError("event_id must be a non-empty string.")
        act = str(action).strip()
        if act not in VALID_BEHAVIOR_ACTIONS:
            raise ValueError(
                f"Unsupported behavior action '{act}'. Must be one of {VALID_BEHAVIOR_ACTIONS}"
            )

        now_iso = _now_iso_utc7()
        score_json = (
            json.dumps(score_components, ensure_ascii=False)
            if score_components is not None
            else None
        )
        before_json = json.dumps(weights_before, ensure_ascii=False)
        after_json = json.dumps(weights_after, ensure_ascii=False)
        reason_clean = str(dismiss_reason).strip() if dismiss_reason else None

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO rec_behavior_log (
                    user_id, event_id, action, dismiss_reason,
                    score_components_json, weights_before_json, weights_after_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    eid,
                    act,
                    reason_clean,
                    score_json,
                    before_json,
                    after_json,
                    now_iso,
                ),
            )
            assert cur.lastrowid is not None
            return int(cur.lastrowid)

    def list_behaviors(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        """List recent behavior log entries for `user_id` (newest first)."""
        uid = str(user_id).strip()
        lim = max(0, int(limit))
        if not uid or lim == 0:
            return []

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT log_id, user_id, event_id, action, dismiss_reason,
                       score_components_json, weights_before_json, weights_after_json,
                       created_at
                FROM rec_behavior_log
                WHERE user_id = ?
                ORDER BY created_at DESC, log_id DESC
                LIMIT ?
                """,
                (uid, lim),
            ).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            results.append(
                {
                    "log_id": int(row["log_id"]),
                    "user_id": str(row["user_id"]),
                    "event_id": str(row["event_id"]),
                    "action": str(row["action"]),
                    "dismiss_reason": row["dismiss_reason"],
                    "score_components": (
                        json.loads(row["score_components_json"])
                        if row["score_components_json"] is not None
                        else None
                    ),
                    "weights_before": json.loads(row["weights_before_json"]),
                    "weights_after": json.loads(row["weights_after_json"]),
                    "created_at": str(row["created_at"]),
                }
            )
        return results
