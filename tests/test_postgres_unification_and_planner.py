"""Unified verification tests for PostgreSQL support, RecProfileStore, DefaultEventRepository, and P7 Weekly Planner."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

import numpy as np

from database.drl_db_manager import (
    ALLOWED_TABLES,
    IDENTITY_PK_TABLES,
    SCHEMA_SQL_SQLITE,
    SCHEMA_STATEMENTS_POSTGRES,
    TABLE_PRIMARY_KEYS,
    DRLDatabaseManager,
)
from src.credit_calculation.credit_calculator import CreditCalculator
from src.recommendation.pipeline import load_recommendation_config, run_weekly_planner
from src.recommendation.profile_store import RecProfileStore, compute_declared_signature
from src.recommendation.user_profile import OnboardingInput, UserProfileManager
from src.scoring.data_resolver import DefaultEventRepository
from tests.test_planner import _seed_temp_drl_db
from tests.test_recommendation_p5_p6 import _DeterministicStubEmbedder


class _PgOverSqliteCursor:
    """Fake psycopg v3 dict_row cursor backed by SQLite while preserving PostgreSQL SQL."""

    def __init__(
        self,
        *,
        rows: Optional[List[Dict[str, Any]]] = None,
        rowcount: int = 0,
        lastrowid: Optional[int] = None,
        description: Optional[List[Tuple[str]]] = None,
    ) -> None:
        self._rows: List[Dict[str, Any]] = list(rows or [])
        self.rowcount = rowcount
        self.lastrowid = lastrowid
        self.description = description

    def fetchone(self) -> Optional[Dict[str, Any]]:
        return self._rows.pop(0) if self._rows else None

    def fetchall(self) -> List[Dict[str, Any]]:
        out = list(self._rows)
        self._rows.clear()
        return out

    def close(self) -> None:
        self._rows.clear()


class _PgOverSqliteConnection:
    """Fake psycopg v3 connection delegating queries to an isolated SQLite DB."""

    def __init__(self, sqlite_path: Path, sql_log: List[str]) -> None:
        self._sqlite_path = sqlite_path
        self._sql_log = sql_log
        self._conn = sqlite3.connect(str(sqlite_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.closed = False
        self.broken = False
        self.info = None

    def execute(self, sql: str, params: Any = None) -> _PgOverSqliteCursor:
        self._sql_log.append(sql)
        upper = sql.strip().upper()
        # PostgreSQL catalog / DDL probes during schema initialization
        if (
            upper.startswith(("CREATE TABLE", "CREATE INDEX", "ALTER TABLE", "SELECT SETVAL"))
            or "INFORMATION_SCHEMA." in upper
            or "PG_CONSTRAINT" in upper
        ):
            return _PgOverSqliteCursor(rows=[], rowcount=0)

        adapted = sql.replace("%s", "?")
        returning_match = re.search(
            r"\bRETURNING\s+([a-zA-Z0-9_]+)\s*;?\s*$",
            adapted,
            flags=re.IGNORECASE,
        )
        if returning_match:
            ret_col = returning_match.group(1)
            adapted_no_ret = re.sub(
                r"\bRETURNING\s+[a-zA-Z0-9_]+\s*;?\s*$",
                ";",
                adapted,
                flags=re.IGNORECASE,
            )
            cur = self._conn.execute(adapted_no_ret, params or ())
            return _PgOverSqliteCursor(
                rows=[{ret_col: int(cur.lastrowid)}],
                rowcount=cur.rowcount,
                lastrowid=cur.lastrowid,
                description=[(ret_col,)],
            )

        cur = self._conn.execute(adapted, params or ())
        desc = [(d[0],) for d in cur.description] if cur.description else None
        dict_rows = [dict(r) for r in cur.fetchall()] if cur.description else []
        return _PgOverSqliteCursor(
            rows=dict_rows,
            rowcount=cur.rowcount,
            lastrowid=cur.lastrowid,
            description=desc,
        )

    def cursor(self) -> _PgOverSqliteCursor:
        return _PgOverSqliteCursor()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self.closed = True
        self._conn.close()


def _make_isolated_sqlite_db(sqlite_path: Path) -> DRLDatabaseManager:
    class _IsolatedSqliteDBManager(DRLDatabaseManager):
        _instance: Optional[DRLDatabaseManager] = None

    return _IsolatedSqliteDBManager(db_path=sqlite_path)


def _make_mocked_postgres_db(sqlite_path: Path) -> Tuple[DRLDatabaseManager, List[str]]:
    sql_log: List[str] = []

    def _connect(*_args: Any, **_kwargs: Any) -> _PgOverSqliteConnection:
        return _PgOverSqliteConnection(sqlite_path, sql_log)

    fake_psycopg = MagicMock()
    fake_psycopg.connect.side_effect = _connect
    fake_dict_row = MagicMock()

    class _MockedPostgresDBManager(DRLDatabaseManager):
        _instance: Optional[DRLDatabaseManager] = None

        @staticmethod
        def _import_psycopg() -> Tuple[Any, Any]:
            return fake_psycopg, fake_dict_row

    mgr = _MockedPostgresDBManager(db_url="postgresql://drl:drl@localhost:5432/drl_test")
    return mgr, sql_log


def test_postgres_schema_includes_rec_tables_without_foreign_keys() -> None:
    assert "rec_user_profile" in ALLOWED_TABLES
    assert "rec_behavior_log" in ALLOWED_TABLES
    assert TABLE_PRIMARY_KEYS["rec_user_profile"] == ("user_id",)
    assert TABLE_PRIMARY_KEYS["rec_behavior_log"] == ("log_id",)
    assert IDENTITY_PK_TABLES["rec_behavior_log"] == "log_id"

    rec_pg_ddl = [
        stmt
        for stmt in SCHEMA_STATEMENTS_POSTGRES
        if "rec_user_profile" in stmt or "rec_behavior_log" in stmt
    ]
    assert len(rec_pg_ddl) >= 3
    joined = "\n".join(rec_pg_ddl)
    assert "CREATE TABLE IF NOT EXISTS rec_user_profile" in joined
    assert "CREATE TABLE IF NOT EXISTS rec_behavior_log" in joined
    assert "log_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" in joined
    assert "idx_rec_behavior_log_user_time" in joined
    assert "FOREIGN KEY" not in joined.upper()
    assert "REFERENCES" not in joined.upper()

    assert "CREATE TABLE IF NOT EXISTS rec_user_profile" in SCHEMA_SQL_SQLITE
    assert "CREATE TABLE IF NOT EXISTS rec_behavior_log" in SCHEMA_SQL_SQLITE


def test_rec_profile_store_crud_with_mocked_postgres_and_sqlite_managers(tmp_path: Path) -> None:
    embedder = _DeterministicStubEmbedder()
    manager = UserProfileManager(embedder=embedder)
    state = manager.create_cold_start_profile(
        OnboardingInput(
            user_id="sv_pg_01",
            interest_chips=["ai_tech"],
            free_text="AI workshop",
            weight_preset="balanced",
            target_total=80.0,
        )
    )
    sig = compute_declared_signature("balanced", ["ai_tech"], "AI workshop")

    # 1. Mocked PostgreSQL DRLDatabaseManager path
    pg_backing = tmp_path / "pg_backing.db"
    conn = sqlite3.connect(str(pg_backing))
    conn.executescript(SCHEMA_SQL_SQLITE)
    conn.commit()
    conn.close()

    pg_mgr, sql_log = _make_mocked_postgres_db(pg_backing)
    pg_store = RecProfileStore(db=pg_mgr)
    assert pg_store.is_postgres is True

    pg_store.save_state(state, sig)
    loaded = pg_store.load_state("sv_pg_01")
    assert loaded is not None
    loaded_state, loaded_sig = loaded
    assert loaded_state.profile.user_id == "sv_pg_01"
    assert loaded_sig == sig

    log_id_1 = pg_store.append_behavior(
        user_id="sv_pg_01",
        event_id="db_101",
        action="save",
        dismiss_reason=None,
        score_components={"gain": 0.9},
        weights_before={"w_G": 0.4},
        weights_after={"w_G": 0.42},
    )
    log_id_2 = pg_store.append_behavior(
        user_id="sv_pg_01",
        event_id="db_102",
        action="dismiss",
        dismiss_reason="time_conflict",
        score_components=None,
        weights_before={"w_G": 0.42},
        weights_after={"w_G": 0.40},
    )
    assert log_id_1 == 1
    assert log_id_2 == 2
    behaviors = pg_store.list_behaviors("sv_pg_01", limit=10)
    assert [b["log_id"] for b in behaviors] == [2, 1]
    assert behaviors[0]["dismiss_reason"] == "time_conflict"

    assert any("ON CONFLICT (user_id) DO UPDATE" in s for s in sql_log)
    assert any("RETURNING log_id" in s for s in sql_log)
    assert any("%s" in s for s in sql_log)

    # 2. SQLite DRLDatabaseManager path
    sq_mgr = _make_isolated_sqlite_db(tmp_path / "sq_mgr.db")
    sq_store = RecProfileStore(db=sq_mgr)
    assert sq_store.is_postgres is False
    sq_store.save_state(state, sig)
    sq_loaded = sq_store.load_state("sv_pg_01")
    assert sq_loaded is not None and sq_loaded[1] == sig
    sq_log_id = sq_store.append_behavior(
        user_id="sv_pg_01",
        event_id="db_101",
        action="click",
        dismiss_reason=None,
        score_components=None,
        weights_before={"w_G": 0.4},
        weights_after={"w_G": 0.4},
    )
    assert sq_log_id >= 1
    assert len(sq_store.list_behaviors("sv_pg_01")) == 1


def test_default_event_repository_and_credit_calculator_with_mocked_postgres(tmp_path: Path) -> None:
    db_path = tmp_path / "repo_pg.db"
    _seed_temp_drl_db(db_path)

    pg_mgr, sql_log = _make_mocked_postgres_db(db_path)
    repo = DefaultEventRepository(
        classification_json_path=tmp_path / "missing_cls.json",
        db=pg_mgr,
    )
    rec = repo.get_event_record("db_102", user_id="sv_plan_01")
    assert rec is not None
    assert rec.numeric_event_id == 102
    assert rec.source == "database"
    assert rec.participation is not None
    assert rec.participation["status"] == "registered"
    assert any("FROM events WHERE event_id = %s" in s for s in sql_log)
    assert any("FROM event_subscription WHERE user_id = %s AND event_id = %s" in s for s in sql_log)

    calc = CreditCalculator(db=pg_mgr)
    assert calc._is_default_production_db() is True


def test_run_weekly_planner_unifies_db_user_ics_schedule_and_credit_calculator_sqlite_and_pg(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "unified_planner.db"
    candidates = _seed_temp_drl_db(db_path)
    embedder = _DeterministicStubEmbedder()
    sample_embeddings = np.vstack([np.asarray(c.event_vec, dtype=np.float32) for c in candidates])

    # Customize rubric/user group_caps > YAML default (40 for C1 vs YAML 30) and credits=32 to verify no clipping
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "UPDATE rubric SET max_credit = ? WHERE school_id = 1;",
        (json.dumps([40, 20, 25, 25, 30]),),
    )
    conn.execute(
        "UPDATE users SET weights = ?, credits = ? WHERE user_id = 'sv_plan_01';",
        (json.dumps([0.45, 0.20, 0.20, 0.15]), json.dumps([32, 15, 10, 10, 0])),
    )
    conn.commit()
    conn.close()

    # Busy .ics window overlapping candidate 101 (Mon 2026-11-16 14:00-16:00+07:00)
    busy_ics_text = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//NoLeDRL//Test//EN",
            "BEGIN:VEVENT",
            "UID:busy-mon-1@nole.test",
            "DTSTART:20261116T140000+0700",
            "DTEND:20261116T160000+0700",
            "SUMMARY:Lab bat buoc",
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )

    rec_config = load_recommendation_config()
    payload = {
        "use_db_user": True,
        "user_id": "sv_plan_01",
        "reference_now": "2026-11-16T08:00:00+07:00",
        "schedule": {
            "preset_id": "light_schedule",
            "ics_text": busy_ics_text,
        },
        "planner": {
            "week_start": "2026-11-16",
            "max_events_k": 4,
            "max_budget_vnd": 60000,
        },
    }

    sq_mgr = _make_isolated_sqlite_db(db_path)
    pg_mgr, pg_sql_log = _make_mocked_postgres_db(db_path)

    for label, db_mgr in (("sqlite", sq_mgr), ("postgres", pg_mgr)):
        calc = CreditCalculator(db=db_mgr)
        out = run_weekly_planner(
            payload,
            candidates=candidates,
            sample_embeddings=sample_embeddings,
            embedder=embedder,
            credit_provider=calc,
            config=rec_config,
            db=db_mgr,
            db_path=db_path,
        )

        # D-P7P-16: planner response must not leak MMR/P8 keys
        assert "selected_events" not in out
        assert "explanation" not in out
        assert "why_not_summary" not in out

        # Unified Module 4 (.ics) & Module 6 (CreditCalculator) diagnostics
        assert out["module6_provider"] == "CreditCalculator"
        assert out["demo_module4_state"]["engine"] == "src.schedule.ScheduleEngine"
        assert out["demo_module4_state"]["calendar_status"] == "local"
        assert out["demo_module4_state"]["busy_intervals_count"] >= 1
        assert isinstance(out["demo_module4_state"]["flexible_intervals_count"], int)

        # Hydrated DB rubric custom group cap (C1=40) and non-clipped projected score (>= 32)
        assert out["module6_state"]["group_caps"]["C1"] == 40.0
        assert out["planner_result"]["metrics_total"]["projected_by_group"]["C1"] >= 32.0

        pr = out["planner_result"]
        core_by_id = {str(item["event_id"]): item for item in pr["core_events"]}
        all_planned_ids = (
            set(core_by_id.keys())
            | {str(item["event_id"]) for item in pr["optional_events"]}
            | {str(item["event_id"]) for item in pr["flexible_events"]}
        )

        # Registered subscription 102 must be pinned in core_events
        assert "db_102" in core_by_id
        assert core_by_id["db_102"]["tier"] == "pinned"

        # Event 101 conflicts with busy .ics Mon 14:00-16:00 -> dropped, NOT planned
        assert "db_101" not in all_planned_ids
        dropped_ids = {str(d["event_id"]): d for d in out["dropped_events"]}
        assert "db_101" in dropped_ids

        if label == "postgres":
            assert any("FROM users WHERE user_id = %s" in s for s in pg_sql_log)
            assert any("FROM rubric WHERE school_id = %s" in s for s in pg_sql_log)
            assert any("FROM event_subscription WHERE user_id = %s" in s for s in pg_sql_log)
