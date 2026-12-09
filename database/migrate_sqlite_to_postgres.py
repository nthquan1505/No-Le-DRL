"""
Idempotent migration & extension utility to copy or append DRL tables from SQLite
(`drl_database.db` or `testing_data/sample_events.db`) into a target PostgreSQL database (Neon DB).

Usage:
    # Preview source SQLite counts without connecting to PostgreSQL:
    python -m database.migrate_sqlite_to_postgres --sqlite testing_data/sample_events.db --dry-run

    # Extend Neon DB (append ONLY new fanpages & events without overwriting existing IDs):
    python -m database.migrate_sqlite_to_postgres --sqlite testing_data/sample_events.db --extend

    # Full PK-upsert mirror from local drl_database.db:
    python -m database.migrate_sqlite_to_postgres
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import DRL_DATABASE_URL, DRL_DB_PATH, ensure_default_sqlite_seeded  # noqa: E402
from database.drl_db_manager import (  # noqa: E402
    DRLDatabaseManager,
    TABLE_PRIMARY_KEYS,
    _is_postgres_url,
)

# Foreign-key safe migration order
MIGRATION_ORDER: Tuple[str, ...] = (
    "rubric",
    "fanpages",
    "users",
    "events",
    "event_subscription",
    "notifications",
)

OPTIONAL_TABLES: Tuple[str, ...] = (
    "rec_user_profile",
    "rec_behavior_log",
)


def _norm_url(raw: Any) -> str:
    return str(raw or "").strip().rstrip("/").lower()


def _extend_fanpages_and_events(
    dst_db: DRLDatabaseManager,
    source_rows: Dict[str, List[Dict[str, Any]]],
    clear_category: bool = False,
) -> Dict[str, int]:
    """Append new `fanpages` and `events` into `dst_db` without overwriting existing rows or IDs."""
    stats = {
        "fanpages_inserted": 0,
        "fanpages_skipped_existing": 0,
        "events_inserted": 0,
        "events_skipped_existing": 0,
        "parent_links_remapped": 0,
    }

    # 1. Extend `fanpages` deduplicated by `facebook_url`
    existing_fps = dst_db.fetch_all("SELECT * FROM fanpages;", table="fanpages", raise_on_error=True)
    fp_by_url: Dict[str, Dict[str, Any]] = {
        _norm_url(r.get("facebook_url")): r for r in existing_fps if _norm_url(r.get("facebook_url"))
    }

    for fp_row in source_rows.get("fanpages", []):
        u_key = _norm_url(fp_row.get("facebook_url"))
        if u_key and u_key in fp_by_url:
            stats["fanpages_skipped_existing"] += 1
            existing_fp = fp_by_url[u_key]
            if not (existing_fp.get("fanpage_name") or "").strip() and (fp_row.get("fanpage_name") or "").strip():
                dst_db.update_records(
                    "fanpages",
                    {"fanpage_name": fp_row["fanpage_name"]},
                    {"fanpage_id": int(existing_fp["fanpage_id"])},
                )
            continue

        payload = {k: v for k, v in fp_row.items() if k != "fanpage_id"}
        new_fp_id = dst_db.insert_record("fanpages", payload, raise_on_error=True)
        stats["fanpages_inserted"] += 1
        if u_key and new_fp_id is not None:
            fp_by_url[u_key] = {**payload, "fanpage_id": int(new_fp_id)}

    # 2. Extend `events` deduplicated by `post_url` (or normalized `title` + date if `post_url` is absent)
    existing_events = dst_db.fetch_all(
        "SELECT event_id, title, post_url, event_start_datetime FROM events;",
        table="events",
        raise_on_error=True,
    )
    ev_id_by_post_url: Dict[str, int] = {}
    ev_id_by_title_date: Dict[Tuple[str, str], int] = {}
    for er in existing_events:
        eid = int(er["event_id"])
        pu = _norm_url(er.get("post_url"))
        if pu:
            ev_id_by_post_url[pu] = eid
        t_key = str(er.get("title") or "").strip().lower()
        d_key = str(er.get("event_start_datetime") or "")[:10]
        if t_key:
            ev_id_by_title_date[(t_key, d_key)] = eid

    old_to_new_event_id: Dict[int, int] = {}
    pending_parent_links: List[Tuple[int, int]] = []

    for ev_row in source_rows.get("events", []):
        old_eid = int(ev_row["event_id"])
        pu = _norm_url(ev_row.get("post_url"))
        t_key = str(ev_row.get("title") or "").strip().lower()
        d_key = str(ev_row.get("event_start_datetime") or "")[:10]

        matched_existing_id: Optional[int] = None
        if pu and pu in ev_id_by_post_url:
            matched_existing_id = ev_id_by_post_url[pu]
        elif not pu and t_key and (t_key, d_key) in ev_id_by_title_date:
            matched_existing_id = ev_id_by_title_date[(t_key, d_key)]

        if matched_existing_id is not None:
            old_to_new_event_id[old_eid] = matched_existing_id
            stats["events_skipped_existing"] += 1
            continue

        old_parent = ev_row.get("parent_event_id")
        payload = {k: v for k, v in ev_row.items() if k != "event_id"}
        payload["parent_event_id"] = None
        if clear_category:
            payload["category"] = None

        new_eid = int(dst_db.insert_record("events", payload, raise_on_error=True))
        old_to_new_event_id[old_eid] = new_eid
        stats["events_inserted"] += 1

        if pu:
            ev_id_by_post_url[pu] = new_eid
        if t_key:
            ev_id_by_title_date[(t_key, d_key)] = new_eid
        if old_parent is not None:
            pending_parent_links.append((new_eid, int(old_parent)))

    # 3. Remap `parent_event_id` across newly inserted sub-events
    for new_child_id, old_parent_id in pending_parent_links:
        mapped_parent = old_to_new_event_id.get(old_parent_id)
        if mapped_parent is not None and mapped_parent != new_child_id:
            dst_db.update_records(
                "events",
                {"parent_event_id": mapped_parent},
                {"event_id": new_child_id},
            )
            stats["parent_links_remapped"] += 1

    dst_db.sync_identity_sequences()
    return stats


def migrate_sqlite_to_postgres(
    sqlite_path: Path,
    pg_url: Optional[str] = None,
    dry_run: bool = False,
    extend: bool = False,
    clear_category: bool = False,
) -> Dict[str, Any]:
    ensure_default_sqlite_seeded(sqlite_path)
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")

    DRLDatabaseManager.reset_instance()
    src_db = DRLDatabaseManager(db_path=sqlite_path)

    source_rows = {}
    for table in MIGRATION_ORDER:
        pk_order = ", ".join(TABLE_PRIMARY_KEYS[table])
        rows = src_db.fetch_all(
            f"SELECT * FROM {table} ORDER BY {pk_order} ASC;",
            table=table,
            raise_on_error=True,
        )
        source_rows[table] = rows

    for table in OPTIONAL_TABLES:
        exists_row = src_db.fetch_one(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?;",
            params=(table,),
        )
        if exists_row:
            pk_order = ", ".join(TABLE_PRIMARY_KEYS[table])
            source_rows[table] = src_db.fetch_all(
                f"SELECT * FROM {table} ORDER BY {pk_order} ASC;",
                table=table,
                raise_on_error=True,
            )
        else:
            source_rows[table] = []

    src_db.close_connection()
    DRLDatabaseManager.reset_instance()

    source_counts = {tbl: len(rows) for tbl, rows in source_rows.items()}
    if dry_run:
        return {
            "dry_run": True,
            "mode": "extend" if extend else "upsert_mirror",
            "source_sqlite": str(sqlite_path),
            "source_counts": source_counts,
        }

    target_url = (pg_url or os.environ.get("DRL_DATABASE_URL") or DRL_DATABASE_URL or "").strip()
    if not _is_postgres_url(target_url):
        raise ValueError(
            "Target PostgreSQL URL is not set or not a `postgresql://` URL. "
            "Set `DRL_DATABASE_URL=postgresql://user:pass@host:5432/dbname` in `.env` "
            "or pass `--pg-url`."
        )

    dst_db = DRLDatabaseManager(db_url=target_url)
    migrated_counts: Dict[str, int] = {}
    extend_stats: Optional[Dict[str, int]] = None
    target_counts: Dict[str, int] = {}

    try:
        if extend:
            extend_stats = _extend_fanpages_and_events(
                dst_db,
                source_rows,
                clear_category=clear_category,
            )
            migrated_counts = {
                "fanpages": extend_stats["fanpages_inserted"],
                "events": extend_stats["events_inserted"],
            }
        else:
            for table in (*MIGRATION_ORDER, *OPTIONAL_TABLES):
                rows = source_rows[table]
                if table == "events":
                    rows = sorted(
                        rows,
                        key=lambda r: (
                            r.get("parent_event_id") is not None,
                            int(r.get("event_id") or 0),
                        ),
                    )
                count = 0
                for row in rows:
                    row_to_write = {**row, "category": None} if (clear_category and table == "events") else row
                    dst_db.insert_record(table, row_to_write, or_replace=True, raise_on_error=True)
                    count += 1
                migrated_counts[table] = count

            dst_db.sync_identity_sequences()

        for table in (*MIGRATION_ORDER, *OPTIONAL_TABLES):
            target_counts[table] = int(
                dst_db.fetch_scalar(f"SELECT COUNT(*) FROM {table};", fallback=0, raise_on_error=True)
            )
        target_label = dst_db.target_label
    finally:
        dst_db.close_connection()
        DRLDatabaseManager.reset_instance()

    result: Dict[str, Any] = {
        "dry_run": False,
        "mode": "extend" if extend else "upsert_mirror",
        "source_sqlite": str(sqlite_path),
        "target_postgres": target_label,
        "source_counts": source_counts,
        "migrated_counts": migrated_counts,
        "target_counts_after": target_counts,
    }
    if extend_stats is not None:
        result["extend_details"] = extend_stats
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate or extend DRL tables from local SQLite (`drl_database.db` / `sample_events.db`) to PostgreSQL (Neon)."
    )
    parser.add_argument(
        "--sqlite",
        type=Path,
        default=Path(DRL_DB_PATH),
        help="Path to source SQLite database file (default: drl_database.db).",
    )
    parser.add_argument(
        "--pg-url",
        type=str,
        default=None,
        help="Target PostgreSQL connection URL (defaults to DRL_DATABASE_URL in .env).",
    )
    parser.add_argument(
        "--extend",
        action="store_true",
        help="Non-destructively append new `fanpages` and `events` without overwriting existing IDs in Neon DB.",
    )
    parser.add_argument(
        "--clear-category",
        action="store_true",
        help="Force `events.category = NULL` on uploaded rows.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect source SQLite row counts without connecting to PostgreSQL.",
    )
    args = parser.parse_args()

    summary = migrate_sqlite_to_postgres(
        sqlite_path=args.sqlite,
        pg_url=args.pg_url,
        dry_run=args.dry_run,
        extend=args.extend,
        clear_category=args.clear_category,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
