"""Read-only SQLite WAL-safe snapshot, schema audit, and scraped query cohort extraction."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.integrity import sha256_file
from src.classification.embeddings.event_text_builder import (
    check_event_classifiable,
    extract_activity_format_tokens,
)
from src.db_event_adapter import db_row_to_classification_event


def create_frozen_sqlite_snapshot(
    *,
    source_db_path: Path,
    run_dir: Path,
) -> Dict[str, Any]:
    """Create a frozen single-file SQLite snapshot WITHOUT opening the live database with SQLite.

    Copies `drl_database.db`, `-wal`, and `-shm` (if present) using binary file reads (`shutil.copy2`)
    into `<run_dir>/database_snapshot/raw_copy/`, then runs `sqlite3.Connection.backup()` strictly on
    the copied files into `<run_dir>/database_snapshot/frozen_snapshot.db`. This consolidates all
    WAL-committed transactions while leaving live DB/WAL/SHM files 100% byte-for-byte untouched.
    """
    src_db = Path(source_db_path).resolve()
    if not src_db.is_file():
        raise FileNotFoundError(f"Configured SQLite database not found: {src_db}")

    snap_dir = run_dir / "database_snapshot"
    raw_copy_dir = snap_dir / "raw_copy"
    raw_copy_dir.mkdir(parents=True, exist_ok=True)

    source_files_info: Dict[str, Dict[str, Any]] = {}
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(src_db) + suffix)
        key = src_db.name + suffix
        if candidate.is_file():
            source_files_info[key] = {
                "path": str(candidate),
                "exists": True,
                "size_bytes": int(candidate.stat().st_size),
                "sha256": sha256_file(candidate),
            }
            shutil.copy2(candidate, raw_copy_dir / key)
        else:
            source_files_info[key] = {
                "path": str(candidate),
                "exists": False,
                "size_bytes": None,
                "sha256": None,
            }

    copied_db_path = raw_copy_dir / src_db.name
    frozen_db_path = snap_dir / "frozen_snapshot.db"
    if frozen_db_path.exists():
        frozen_db_path.unlink()

    src_conn = sqlite3.connect(str(copied_db_path))
    dst_conn = sqlite3.connect(str(frozen_db_path))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    # Inspect consolidated table counts directly on frozen_snapshot.db
    ro_conn = sqlite3.connect(f"file:{frozen_db_path.as_posix()}?mode=ro", uri=True)
    try:
        tables = [
            str(r[0])
            for r in ro_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        table_counts = {
            t: int(ro_conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in tables
        }
    finally:
        ro_conn.close()

    manifest = {
        "schema_version": "db-shadow-snapshot-manifest-v1",
        "snapshot_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "database_engine": "sqlite3",
        "source_database_path": str(src_db),
        "snapshot_method": "binary_copy_with_wal_shm_then_sqlite_backup_on_copy",
        "live_db_opened_by_sqlite": False,
        "source_files": source_files_info,
        "frozen_snapshot_path": str(frozen_db_path),
        "frozen_snapshot_size_bytes": int(frozen_db_path.stat().st_size),
        "frozen_snapshot_sha256": sha256_file(frozen_db_path),
        "tables": tables,
        "table_row_counts": table_counts,
    }
    manifest_path = run_dir / "database_snapshot_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def audit_database_schema(
    *,
    frozen_db_path: Path,
    run_dir: Path,
    snapshot_manifest: Dict[str, Any],
) -> Dict[str, Any]:
    """Inspect all tables, columns, foreign keys, missingness, and provenance on frozen_snapshot.db."""
    conn = sqlite3.connect(f"file:{frozen_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = [
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        schema_info: Dict[str, Any] = {}
        for t in tables:
            cols = [
                {
                    "name": str(c["name"]),
                    "type": str(c["type"]),
                    "notnull": bool(c["notnull"]),
                    "pk": bool(c["pk"]),
                    "default": c["dflt_value"],
                }
                for c in conn.execute(f'PRAGMA table_info("{t}")').fetchall()
            ]
            fks = [
                {
                    "from": str(fk["from"]),
                    "table": str(fk["table"]),
                    "to": str(fk["to"]),
                }
                for fk in conn.execute(f'PRAGMA foreign_key_list("{t}")').fetchall()
            ]
            cnt = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            schema_info[t] = {"row_count": cnt, "columns": cols, "foreign_keys": fks}

        event_rows = (
            [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY event_id ASC").fetchall()]
            if "events" in tables
            else []
        )
    finally:
        conn.close()

    total_events = len(event_rows)
    col_missing_rates: Dict[str, Dict[str, Any]] = {}
    if total_events > 0:
        for col_name in event_rows[0].keys():
            non_empty = sum(
                1
                for r in event_rows
                if r.get(col_name) is not None and str(r.get(col_name)).strip() not in ("", "[]", "{}")
            )
            col_missing_rates[col_name] = {
                "non_empty": non_empty,
                "missing": total_events - non_empty,
                "fill_rate": non_empty / float(total_events),
            }

    sources_vc: Dict[str, int] = {}
    cancelled_cnt = 0
    category_populated = 0
    post_url_seen: Dict[str, int] = {}
    title_seen: Dict[str, int] = {}
    for r in event_rows:
        src = str(r.get("sources") or "").strip() or "(empty)"
        sources_vc[src] = sources_vc.get(src, 0) + 1
        if bool(r.get("is_cancelled", False)):
            cancelled_cnt += 1
        if r.get("category") is not None:
            category_populated += 1
        pu = str(r.get("post_url") or "").strip()
        if pu:
            post_url_seen[pu] = post_url_seen.get(pu, 0) + 1
        tt = str(r.get("title") or "").strip().lower()
        if tt:
            title_seen[tt] = title_seen.get(tt, 0) + 1

    dup_post_urls = {k: v for k, v in post_url_seen.items() if v > 1}
    dup_titles = {k: v for k, v in title_seen.items() if v > 1}

    lines = [
        "# Database Schema Audit (Read-Only Snapshot)",
        "",
        f"- **Source Database:** `{snapshot_manifest['source_database_path']}`",
        f"- **Snapshot Path:** `{snapshot_manifest['frozen_snapshot_path']}`",
        f"- **Frozen Snapshot SHA-256:** `{snapshot_manifest['frozen_snapshot_sha256']}`",
        f"- **Snapshot Method:** `{snapshot_manifest['snapshot_method']}` (live DB never opened by SQLite)",
        f"- **Snapshot UTC:** `{snapshot_manifest['snapshot_timestamp_utc']}`",
        "",
        "## 1. Tables & Relationships",
        "",
        "| Table | Row Count | Columns | Foreign Keys |",
        "|---|---:|---:|---|",
    ]
    for t, info in schema_info.items():
        fk_txt = ", ".join(f"{fk['from']} -> {fk['table']}.{fk['to']}" for fk in info["foreign_keys"]) or "None"
        lines.append(f"| `{t}` | {info['row_count']} | {len(info['columns'])} | {fk_txt} |")

    lines.extend(["", "## 2. `events` Table Column Schema & Completeness", ""])
    lines.append("| Column | SQLite Type | Non-Empty | Missing | Fill Rate | Role / Semantics |")
    lines.append("|---|---|---:|---:|---:|---|")
    role_hints = {
        "event_id": "Primary key (canonical record_id = `db_<event_id>`)",
        "title": "Event title (used in V1, V2, V3)",
        "description": "Scraped event description (used in V2, V3)",
        "format": "JSON array of format tags (semantic tokens used in V3 after filtering delivery-only tokens)",
        "sources": "Channel provenance + organizer text (parsed via `db_row_to_classification_event`)",
        "post_url": "Original announcement URL",
        "registration_url": "Registration form URL",
        "event_start_datetime": "Event start timestamp (ISO-8601 UTC+7)",
        "created_at": "Scrape/insert timestamp",
        "updated_at": "Last update timestamp",
        "is_cancelled": "Active filter (`is_cancelled = 0` for eligible events)",
        "category": "UNCERTAIN / MODEL-GENERATED: prior pipeline write-back (1..5), NOT school-verified gold labels!",
        "min_credit": "Credit column (currently 0 populated; not a verified label)",
    }
    if "events" in schema_info:
        for col in schema_info["events"]["columns"]:
            cname = col["name"]
            m = col_missing_rates.get(cname, {"non_empty": 0, "missing": total_events, "fill_rate": 0.0})
            hint = role_hints.get(cname, "Scraped metadata column")
            lines.append(
                f"| `{cname}` | `{col['type']}` | {m['non_empty']} | {m['missing']} | {m['fill_rate']:.1%} | {hint} |"
            )

    lines.extend(
        [
            "",
            "## 3. Provenance, Duplication & Filtering Decisions",
            f"- **Total `events` rows inspected:** {total_events}",
            f"- **Cancelled (`is_cancelled = 1`):** {cancelled_cnt}",
            f"- **Duplicate exact lowercased titles in DB:** {len(dup_titles)}",
            f"- **Duplicate non-empty `post_url` in DB:** {len(dup_post_urls)}",
            f"- **Existing `events.category` populated:** {category_populated}/{total_events} (treated strictly as prior model output; NEVER used as gold ground truth or query input)",
            "- **Filtering rule applied:** Existing project rules (`is_cancelled == 0` + production `check_event_classifiable` requiring non-empty usable title/description).",
            "- **Top Scraped Sources (`sources`):**",
        ]
    )
    for src, cnt in sorted(sources_vc.items(), key=lambda kv: (-kv[1], kv[0]))[:10]:
        lines.append(f"  - `{src}`: {cnt}")

    out_path = run_dir / "database_schema_audit.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "total_events": total_events,
        "cancelled_count": cancelled_cnt,
        "duplicate_titles_count": len(dup_titles),
        "duplicate_post_urls_count": len(dup_post_urls),
        "category_populated_count": category_populated,
        "schema_audit_path": str(out_path),
    }


def extract_database_query_cohort(
    *,
    frozen_db_path: Path,
    run_dir: Path,
    exclude_cancelled: bool = True,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Extract all DB event records from frozen_snapshot.db and separate eligible shadow queries."""
    conn = sqlite3.connect(f"file:{frozen_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        raw_rows = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY event_id ASC").fetchall()]
    finally:
        conn.close()

    cohort_rows: List[Dict[str, Any]] = []
    for raw in raw_rows:
        mapped = db_row_to_classification_event(raw)
        is_cancelled = bool(mapped.get("is_cancelled", False))
        ok_cls, skip_reason = check_event_classifiable(mapped)

        eligible = True
        excl_reason = ""
        if exclude_cancelled and is_cancelled:
            eligible = False
            excl_reason = "is_cancelled=1"
        elif not ok_cls:
            eligible = False
            excl_reason = str(skip_reason or "not_classifiable")
        elif not str(mapped.get("title") or "").strip():
            eligible = False
            excl_reason = "missing_title"

        raw_fmts = mapped.get("format") or []
        sem_fmts = extract_activity_format_tokens(mapped)
        cohort_rows.append(
            {
                "record_id": str(mapped["post_id"]),
                "event_id": int(mapped["event_id"]),
                "eligible_for_shadow": bool(eligible),
                "exclusion_reason": excl_reason,
                "title": str(mapped.get("title") or ""),
                "description": str(mapped.get("description") or ""),
                "format_raw_json": json.dumps(raw_fmts, ensure_ascii=False),
                "format_semantic_json": json.dumps(sem_fmts, ensure_ascii=False),
                "organizer": str(mapped.get("organizer") or ""),
                "sources": str(mapped.get("sources") or ""),
                "post_url": str(mapped.get("post_url") or ""),
                "registration_url": str(mapped.get("registration_url") or ""),
                "event_start_datetime": str(mapped.get("start_datetime") or ""),
                "created_at": str(mapped.get("created_at") or ""),
                "updated_at": str(mapped.get("updated_at") or ""),
                "is_cancelled": is_cancelled,
                "prior_db_category_not_gold": (
                    str(mapped.get("db_category")) if mapped.get("db_category") is not None else ""
                ),
            }
        )

    all_df = pd.DataFrame(cohort_rows)
    out_csv = run_dir / "database_query_cohort.csv"
    all_df.to_csv(out_csv, index=False, encoding="utf-8-sig")
    eligible_df = all_df[all_df["eligible_for_shadow"]].copy().reset_index(drop=True)
    return all_df, eligible_df
