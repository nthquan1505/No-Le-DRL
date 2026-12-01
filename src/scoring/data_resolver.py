"""Read-only event, classification, and participation data resolvers for DRL scoring.

IMPORTANT:
- Never modifies `drl_database.db`, `outputs/classification_events.json`, or any
  production classification record.
- Never invokes the Classification Module or reclassifies events.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Protocol, Union, runtime_checkable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CLASSIFICATION_JSON = PROJECT_ROOT / "outputs" / "classification_events.json"
DEFAULT_DB_PATH = PROJECT_ROOT / "drl_database.db"


@dataclass(frozen=True)
class ResolvedEventRecord:
    """Resolved read-only view of an event, its stored classification, and optional participation."""

    event_id: str
    numeric_event_id: Optional[int]
    event: Dict[str, Any]
    classification: Optional[Dict[str, Any]]
    participation: Optional[Dict[str, Any]] = None
    source: str = "unknown"
    metadata: Dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class EventRepository(Protocol):
    """Repository interface used by `RuleBasedEventScorer` to fetch stored event data."""

    def get_event_record(
        self,
        event_id: Union[str, int],
        *,
        user_id: Optional[str] = None,
    ) -> Optional[ResolvedEventRecord]:
        """Resolve an event and its stored classification without reclassifying."""


def _extract_numeric_event_id(event_id: Union[str, int]) -> Optional[int]:
    if isinstance(event_id, int) and not isinstance(event_id, bool):
        return event_id
    s = str(event_id).strip()
    if s.isdigit():
        return int(s)
    if s.lower().startswith("db_") and s[3:].isdigit():
        return int(s[3:])
    return None


def _decode_json_field(val: Any) -> Any:
    if isinstance(val, str):
        s = val.strip()
        if s.startswith("[") or s.startswith("{"):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                return val
    return val


class InMemoryEventRepository:
    """In-memory repository ideal for unit/integration tests and web-service injection."""

    def __init__(
        self,
        events: Optional[Iterable[Mapping[str, Any]]] = None,
        *,
        participations: Optional[Dict[tuple[str, str], Mapping[str, Any]]] = None,
    ) -> None:
        self._by_key: Dict[str, Dict[str, Any]] = {}
        self._participations: Dict[tuple[str, str], Dict[str, Any]] = {}
        if events:
            for item in events:
                self.add_event(item)
        if participations:
            for (uid, eid), rec in participations.items():
                self._participations[(str(uid), str(eid))] = dict(rec)

    def add_event(self, record: Mapping[str, Any]) -> None:
        rec = dict(record)
        eid = rec.get("event_id")
        pid = rec.get("post_id")
        if eid is not None:
            self._by_key[str(eid).strip()] = rec
        if pid is not None and str(pid).strip():
            self._by_key[str(pid).strip()] = rec

    def add_participation(self, user_id: str, event_id: Union[str, int], record: Mapping[str, Any]) -> None:
        self._participations[(str(user_id), str(event_id).strip())] = dict(record)

    def get_event_record(
        self,
        event_id: Union[str, int],
        *,
        user_id: Optional[str] = None,
    ) -> Optional[ResolvedEventRecord]:
        key = str(event_id).strip()
        rec = self._by_key.get(key)
        if rec is None:
            num = _extract_numeric_event_id(key)
            if num is not None:
                rec = self._by_key.get(str(num)) or self._by_key.get(f"db_{num}")
        if rec is None:
            return None

        cls_obj = rec.get("classification")
        classification = dict(cls_obj) if isinstance(cls_obj, Mapping) else None
        extra_meta = dict(rec.get("metadata") or {}) if isinstance(rec.get("metadata"), Mapping) else {}

        part: Optional[Dict[str, Any]] = None
        if user_id is not None:
            part = self._participations.get((str(user_id), key))
            if part is None and rec.get("event_id") is not None:
                part = self._participations.get((str(user_id), str(rec["event_id"])))

        canonical_eid = str(rec.get("event_id") if rec.get("event_id") is not None else key)
        return ResolvedEventRecord(
            event_id=canonical_eid,
            numeric_event_id=_extract_numeric_event_id(canonical_eid),
            event=rec,
            classification=classification,
            participation=dict(part) if part is not None else None,
            source="in_memory",
            metadata=extra_meta,
        )


_POSTGRES_URL_PREFIXES = (
    "postgresql://",
    "postgres://",
    "postgresql+psycopg://",
    "postgresql+psycopg2://",
)


class DefaultEventRepository:
    """Read-only repository backed by `outputs/classification_events.json` and `drl_database.db` / PostgreSQL."""

    def __init__(
        self,
        *,
        classification_json_path: Optional[Path] = None,
        db_path: Optional[Path] = None,
        db: Optional[Any] = None,
    ) -> None:
        self.classification_json_path = (
            Path(classification_json_path)
            if classification_json_path is not None
            else DEFAULT_CLASSIFICATION_JSON
        )
        self.db = db
        self._explicit_db_path = db_path is not None
        if db_path is not None:
            self.db_path = Path(db_path)
        elif DEFAULT_DB_PATH.is_file():
            self.db_path = DEFAULT_DB_PATH
        else:
            seed_fallback = PROJECT_ROOT / "data" / "drl_database.seed.db"
            self.db_path = seed_fallback if seed_fallback.is_file() else DEFAULT_DB_PATH
        self._cache_mtime: Optional[float] = None
        self._cls_by_key: Dict[str, Dict[str, Any]] = {}

    def _ensure_classification_cache(self) -> None:
        if not self.classification_json_path.is_file():
            self._cls_by_key = {}
            self._cache_mtime = None
            return
        mtime = self.classification_json_path.stat().st_mtime
        if self._cache_mtime == mtime and self._cls_by_key:
            return
        raw = json.loads(self.classification_json_path.read_text(encoding="utf-8"))
        by_key: Dict[str, Dict[str, Any]] = {}
        if isinstance(raw, list):
            for rec in raw:
                if not isinstance(rec, dict):
                    continue
                if rec.get("event_id") is not None:
                    by_key[str(rec["event_id"]).strip()] = rec
                pid = str(rec.get("post_id") or "").strip()
                if pid:
                    by_key[pid] = rec
        self._cls_by_key = by_key
        self._cache_mtime = mtime

    def get_cached_classification(self, event_id: Union[str, int]) -> Optional[Dict[str, Any]]:
        """Return cached record from `classification_events.json` without querying SQLite/PostgreSQL."""
        self._ensure_classification_cache()
        key = str(event_id).strip()
        rec = self._cls_by_key.get(key)
        if rec is None:
            num_id = _extract_numeric_event_id(key)
            if num_id is not None:
                rec = self._cls_by_key.get(str(num_id)) or self._cls_by_key.get(f"db_{num_id}")
        return dict(rec) if isinstance(rec, Mapping) else None

    def _query_db_readonly(
        self,
        numeric_event_id: Optional[int],
        *,
        user_id: Optional[str] = None,
    ) -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        if numeric_event_id is None:
            return None, None

        active_db = self.db
        if active_db is None and not self._explicit_db_path:
            env_url = os.environ.get("DRL_DATABASE_URL", "").strip().lower()
            if env_url.startswith(_POSTGRES_URL_PREFIXES):
                from database.drl_db_manager import get_drl_db

                active_db = get_drl_db()

        if active_db is not None:
            try:
                ev_row = active_db.fetch_one(
                    "SELECT * FROM events WHERE event_id = ?;",
                    params=(int(numeric_event_id),),
                    table="events",
                    fallback=None,
                )
                event_dict: Optional[Dict[str, Any]] = None
                if ev_row is not None:
                    event_dict = {k: _decode_json_field(v) for k, v in dict(ev_row).items()}
                    if "category" in event_dict:
                        event_dict["db_category"] = event_dict["category"]

                part_dict: Optional[Dict[str, Any]] = None
                if user_id is not None:
                    sub_row = active_db.fetch_one(
                        "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                        params=(str(user_id), int(numeric_event_id)),
                        table="event_subscription",
                        fallback=None,
                    )
                    if sub_row is not None:
                        part_dict = dict(sub_row)
                return event_dict, part_dict
            except Exception:
                return None, None

        if not self.db_path.is_file():
            return None, None

        uri = f"file:{self.db_path.as_posix()}?mode=ro"
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(uri, uri=True)
            conn.row_factory = sqlite3.Row
            ev_row = conn.execute(
                "SELECT * FROM events WHERE event_id = ?;",
                (int(numeric_event_id),),
            ).fetchone()
            event_dict: Optional[Dict[str, Any]] = None
            if ev_row is not None:
                event_dict = {k: _decode_json_field(ev_row[k]) for k in ev_row.keys()}
                # Normalize DB major-group column into db_category to avoid collision with topical list
                if "category" in event_dict:
                    event_dict["db_category"] = event_dict["category"]

            part_dict: Optional[Dict[str, Any]] = None
            if user_id is not None:
                sub_row = conn.execute(
                    "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                    (str(user_id), int(numeric_event_id)),
                ).fetchone()
                if sub_row is not None:
                    part_dict = {k: sub_row[k] for k in sub_row.keys()}

            return event_dict, part_dict
        except sqlite3.Error:
            return None, None
        finally:
            if conn is not None:
                conn.close()

    def get_event_record(
        self,
        event_id: Union[str, int],
        *,
        user_id: Optional[str] = None,
    ) -> Optional[ResolvedEventRecord]:
        self._ensure_classification_cache()
        key = str(event_id).strip()
        num_id = _extract_numeric_event_id(key)

        cls_rec = self._cls_by_key.get(key)
        if cls_rec is None and num_id is not None:
            cls_rec = self._cls_by_key.get(str(num_id)) or self._cls_by_key.get(f"db_{num_id}")

        db_event, db_part = self._query_db_readonly(num_id, user_id=user_id)

        if cls_rec is None and db_event is None:
            return None

        merged: Dict[str, Any] = {}
        if db_event is not None:
            merged.update(db_event)
        if cls_rec is not None:
            merged.update(cls_rec)

        cls_obj = merged.get("classification")
        classification = dict(cls_obj) if isinstance(cls_obj, Mapping) else None
        extra_meta = (
            dict(merged.get("metadata") or {}) if isinstance(merged.get("metadata"), Mapping) else {}
        )
        canonical_eid = str(
            merged.get("event_id") if merged.get("event_id") is not None else key
        )
        source_label = (
            "classification_json+database"
            if (cls_rec is not None and db_event is not None)
            else ("classification_json" if cls_rec is not None else "database")
        )
        return ResolvedEventRecord(
            event_id=canonical_eid,
            numeric_event_id=_extract_numeric_event_id(canonical_eid),
            event=merged,
            classification=classification,
            participation=db_part,
            source=source_label,
            metadata=extra_meta,
        )
