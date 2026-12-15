"""Admin session & management controller (`/api/admin/*`)."""
import asyncio
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from typing import Any, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response

from config import DRL_DB_PATH, FEEDS_DIR, LOCAL_TIMEZONE, SCROLL_COUNT
from database.drl_db_manager import (
    BOOLEAN_FIELDS,
    SCHEMA_SQL_SQLITE,
    TABLE_JSON_LIST_FIELDS,
    TABLE_PRIMARY_KEYS,
    encode_json_list,
    now_iso_utc7,
)
from events import analyze_fanpage_posts, purge_fanpage_events, reclassify_all_events, sync_all_event_folders
from scraper import is_facebook_post_url, scrape_fanpage
from src.backend.recommendation_controller import invalidate_prototype_event_cache
from src.backend.runtime import manager, process_single_post_url, trigger_unified_scrape
from src.model import (
    AddFanpageRequest,
    AdminLoginRequest,
    ClassifyRequest,
    ImportCrawlRequest,
    RefetchExtractRequest,
    UpdateFanpageRequest,
    add_fanpage,
    count_fanpage_events_file,
    delete_event_by_id,
    end_admin_session,
    ensure_local_tz,
    get_all_events,
    init_db,
    is_admin_authenticated,
    is_admin_configured,
    list_all_event_subscriptions,
    list_fanpages,
    list_users,
    remove_fanpage,
    require_admin_session,
    save_posts,
    start_admin_session,
    update_fanpage,
    update_fanpage_metadata,
    verify_admin_token_value,
)

router = APIRouter(tags=["admin"])


def require_admin(request: Request, x_admin_token: str = Header(default="")) -> None:
    require_admin_session(request, x_admin_token=x_admin_token)

_SCRAPE_PROGRESS: dict = {
    "running": False,
    "total": 0,
    "completed": 0,
    "percent": 0,
    "current_fanpage": "",
    "stage": "idle",
    "posts_fetched": 0,
    "new_posts": 0,
    "events_found": 0,
    "errors": 0,
    "message": "",
    "updated_at": None,
}
_RUBRIC_CRITERIA_CACHE: Optional[dict] = None
_FANPAGES_CACHE_TTL_SECONDS: float = 30.0
_FANPAGES_CACHE_DATA: Optional[List[dict]] = None
_FANPAGES_CACHE_AT: float = 0.0


def invalidate_fanpages_cache() -> None:
    """Clear the cached `/api/admin/fanpages` response."""
    global _FANPAGES_CACHE_DATA, _FANPAGES_CACHE_AT
    _FANPAGES_CACHE_DATA = None
    _FANPAGES_CACHE_AT = 0.0


def _update_scrape_progress(**kwargs: Any) -> dict:
    _SCRAPE_PROGRESS.update(kwargs)
    _SCRAPE_PROGRESS["updated_at"] = now_iso_utc7()
    return dict(_SCRAPE_PROGRESS)


@router.get("/api/admin/scrape-status", dependencies=[Depends(require_admin)])
def admin_get_scrape_status():
    """Return current scraper progress for the admin progress bar (#10)."""
    return dict(_SCRAPE_PROGRESS)


@router.get("/api/admin/rubric-criteria", dependencies=[Depends(require_admin)])
def admin_get_rubric_criteria():
    """Return detailed DRL rubric criteria from `data/raw/rubric.yaml` for manual classification (#11)."""
    global _RUBRIC_CRITERIA_CACHE
    if _RUBRIC_CRITERIA_CACHE is not None:
        return _RUBRIC_CRITERIA_CACHE

    import yaml
    from config import BASE_DIR

    rubric_path = BASE_DIR / "data" / "raw" / "rubric.yaml"
    groups_map = {
        "1": {"group": "1", "title": "Mục 1 · Ý thức học tập", "items": []},
        "2": {"group": "2", "title": "Mục 2 · Chấp hành nội quy, quy chế", "items": []},
        "3": {"group": "3", "title": "Mục 3 · Hoạt động chính trị, xã hội", "items": []},
        "4": {"group": "4", "title": "Mục 4 · Ý thức công dân, cộng đồng", "items": []},
        "5": {"group": "5", "title": "Mục 5 · Công tác lớp, đoàn thể", "items": []},
    }
    if rubric_path.is_file():
        raw = yaml.safe_load(rubric_path.read_text(encoding="utf-8")) or {}
        raw_items = raw.get("items") or {}
        item_iter = raw_items.values() if isinstance(raw_items, dict) else raw_items
        for item in item_iter:
            if not isinstance(item, dict):
                continue
            ref = str(item.get("ref") or "").strip()
            if not ref or ref[0] not in groups_map:
                continue
            pts_val: Optional[int] = None
            pts_raw = item.get("points")
            if isinstance(pts_raw, dict):
                for role_key in ("participant", "tham_gia", "default", "student"):
                    if role_key in pts_raw:
                        v = pts_raw[role_key]
                        if isinstance(v, (int, float)):
                            pts_val = int(v)
                            break
                        if isinstance(v, dict) and v:
                            nums = [int(x) for x in v.values() if isinstance(x, (int, float))]
                            if nums:
                                pts_val = min(nums)
                                break
                if pts_val is None:
                    for v in pts_raw.values():
                        if isinstance(v, (int, float)):
                            pts_val = int(v)
                            break
                        if isinstance(v, dict) and v:
                            nums = [int(x) for x in v.values() if isinstance(x, (int, float))]
                            if nums:
                                pts_val = min(nums)
                                break
            elif isinstance(pts_raw, (int, float)):
                pts_val = int(pts_raw)

            groups_map[ref[0]]["items"].append(
                {
                    "ref": ref,
                    "name": str(item.get("name") or item.get("title") or f"Mục {ref}").strip(),
                    "event_matchable": bool(item.get("event_matchable", True)),
                    "scope_note": str(item.get("scope_note") or "").strip(),
                    "default_points": pts_val,
                }
            )
    _RUBRIC_CRITERIA_CACHE = {"groups": list(groups_map.values())}
    return _RUBRIC_CRITERIA_CACHE


@router.get("/api/admin/inbox/pending", dependencies=[Depends(require_admin)])
def admin_list_pending_inbox_events():
    """List events extracted from received emails awaiting admin moderation (#9)."""
    from database import get_drl_db

    db = get_drl_db()
    rows = db.fetch_all(
        "SELECT * FROM events WHERE LOWER(TRIM(COALESCE(moderation_status, 'approved'))) = 'pending' ORDER BY event_id DESC;",
        table="events",
    )
    return {"count": len(rows), "events": rows}


@router.post("/api/admin/events/{event_id}/moderate", dependencies=[Depends(require_admin)])
async def admin_moderate_event(event_id: int, body: dict = Body(default_factory=dict)):
    """Approve or reject a pending inbox event (#9)."""
    action = str(body.get("action") or "").strip().lower()
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'.")
    new_status = "approved" if action == "approve" else "rejected"

    def _apply_mod() -> dict:
        from database import get_drl_db

        db = get_drl_db()
        row = db.fetch_one("SELECT event_id, title FROM events WHERE event_id = ?;", (int(event_id),), table="events")
        if not row:
            raise HTTPException(status_code=404, detail="Event not found.")
        now_ts = now_iso_utc7()
        db.execute_write(
            "UPDATE events SET moderation_status = ?, updated_at = ? WHERE event_id = ?;",
            (new_status, now_ts, int(event_id)),
        )
        return {"ok": True, "event_id": int(event_id), "title": row.get("title"), "moderation_status": new_status}

    result = await asyncio.to_thread(_apply_mod)
    invalidate_prototype_event_cache(event_id)
    invalidate_fanpages_cache()
    await asyncio.to_thread(sync_all_event_folders)
    await manager.broadcast_to_all(
        {
            "event": "status",
            "message": f"Đã {'duyệt' if action == 'approve' else 'từ chối'} sự kiện #{event_id}: {result.get('title') or ''}",
            "refresh_tree": True,
        }
    )
    return result


@router.get("/api/admin/session")
def admin_session_status(request: Request):
    """Check whether server ADMIN_TOKEN is configured and if the current cookie/session is authenticated."""
    return {
        "configured": is_admin_configured(),
        "authenticated": is_admin_authenticated(request),
    }


@router.post("/api/admin/login")
def admin_login(body: AdminLoginRequest, response: Response):
    """Authenticate an admin session via ADMIN_TOKEN and set an HTTP-only session cookie."""
    if not is_admin_configured():
        raise HTTPException(status_code=503, detail="Admin is disabled: ADMIN_TOKEN is not configured on the server.")
    if not verify_admin_token_value(body.token):
        raise HTTPException(status_code=401, detail="Invalid admin token.")
    start_admin_session(response)
    return {"ok": True, "role": "admin", "authenticated": True}


@router.post("/api/admin/logout")
def admin_logout(response: Response):
    """Clear the admin session cookie."""
    end_admin_session(response)
    return {"ok": True, "authenticated": False}


_SNAPSHOT_EXPORT_TABLES: Tuple[str, ...] = (
    "rubric",
    "fanpages",
    "users",
    "events",
    "event_subscription",
    "notifications",
    "rec_user_profile",
    "rec_behavior_log",
    "user_pet_state",
)


def _serialize_sqlite_cell(
    table: str,
    col: str,
    val: Any,
    *,
    notnull: bool = False,
    dflt_value: Any = None,
) -> Any:
    if val is None:
        if not notnull:
            return None
        if dflt_value is not None:
            raw_def = str(dflt_value).strip()
            if len(raw_def) >= 2 and raw_def[0] == "'" and raw_def[-1] == "'":
                return raw_def[1:-1]
            try:
                return int(raw_def)
            except ValueError:
                return raw_def
        if col in TABLE_JSON_LIST_FIELDS.get(table, ()):
            return "[]"
        if col in BOOLEAN_FIELDS:
            return 0
        if col.endswith("_at"):
            return now_iso_utc7()
        return ""
    if col in TABLE_JSON_LIST_FIELDS.get(table, ()) and not isinstance(val, str):
        return encode_json_list(val)
    if col in BOOLEAN_FIELDS:
        return 1 if bool(val) else 0
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, datetime):
        return val.isoformat()
    return val


def _create_drl_db_snapshot_bytes() -> bytes:
    """Export a consistent `.db` SQLite snapshot from active PostgreSQL (Neon) or local SQLite."""
    src_db = init_db()
    fd, tmp_str = tempfile.mkstemp(prefix="drl_snapshot_", suffix=".db")
    os.close(fd)
    tmp_path = Path(tmp_str)
    try:
        if src_db.is_postgres:
            with closing(sqlite3.connect(str(tmp_path))) as dst_conn:
                dst_conn.executescript(SCHEMA_SQL_SQLITE)
                dst_conn.execute("PRAGMA foreign_keys = OFF;")
                for table in _SNAPSHOT_EXPORT_TABLES:
                    col_rows = dst_conn.execute(f"PRAGMA table_info({table});").fetchall()
                    col_specs = [(str(r[1]), bool(r[3]), r[4]) for r in col_rows]
                    if not col_specs:
                        continue
                    sqlite_cols = [c[0] for c in col_specs]
                    pk_order = ", ".join(TABLE_PRIMARY_KEYS.get(table, (sqlite_cols[0],)))
                    try:
                        rows = src_db.fetch_all(
                            f"SELECT * FROM {table} ORDER BY {pk_order} ASC;",
                            table=table,
                            raise_on_error=True,
                        )
                    except Exception:
                        continue
                    if not rows:
                        continue
                    placeholders = ", ".join("?" for _ in sqlite_cols)
                    col_list_sql = ", ".join(sqlite_cols)
                    insert_sql = f"INSERT OR REPLACE INTO {table} ({col_list_sql}) VALUES ({placeholders});"
                    batch_params = [
                        tuple(
                            _serialize_sqlite_cell(table, c_name, row.get(c_name), notnull=c_nn, dflt_value=c_def)
                            for c_name, c_nn, c_def in col_specs
                        )
                        for row in rows
                    ]
                    dst_conn.executemany(insert_sql, batch_params)
                dst_conn.execute("PRAGMA foreign_keys = ON;")
                dst_conn.commit()
            return tmp_path.read_bytes()

        sqlite_src_path = Path(src_db.db_path) if getattr(src_db, "db_path", None) else Path(DRL_DB_PATH)
        if not sqlite_src_path.is_file():
            raise FileNotFoundError("drl_database.db does not exist on the server.")
        with closing(sqlite3.connect(str(sqlite_src_path))) as src_conn, closing(
            sqlite3.connect(str(tmp_path))
        ) as dst_conn:
            src_conn.backup(dst_conn)
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


@router.get("/api/admin/download-drl-db", dependencies=[Depends(require_admin)])
@router.get("/api/admin/download-webapp-db", dependencies=[Depends(require_admin)])
async def admin_download_drl_db():
    """Download a consistent snapshot of the current `drl_database.db` SQLite database."""
    try:
        db_bytes = await asyncio.to_thread(_create_drl_db_snapshot_bytes)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to snapshot drl_database.db: {exc}") from exc

    return Response(
        content=db_bytes,
        media_type="application/vnd.sqlite3",
        headers={
            "Content-Disposition": 'attachment; filename="drl_database.db"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/admin/verify", dependencies=[Depends(require_admin)])
def admin_verify_token():
    """Verify admin session or X-Admin-Token."""
    return {"ok": True}


@router.post("/api/admin/classify", dependencies=[Depends(require_admin)])
async def admin_classify_events(body: Optional[ClassifyRequest] = None):
    """Run the classification module on all, selected, or unclassified (`category IS NULL`) events."""
    event_ids = body.event_ids if body else None
    only_unclassified = bool(body.only_unclassified) if body else False
    result = await asyncio.to_thread(
        reclassify_all_events,
        event_ids,
        only_unclassified=only_unclassified,
    )
    await asyncio.to_thread(sync_all_event_folders)
    return {"status": "ok", **result}


@router.get(
    "/api/admin/events/{event_id}/classification-review",
    dependencies=[Depends(require_admin)],
)
def admin_get_event_classification_review(event_id: int):
    """Return fresh classifier suggestions for an event without exposing them publicly."""
    from database import get_drl_db
    from src.db_event_adapter import compute_events_fingerprint, db_row_to_classification_event

    db = get_drl_db()
    row = db.fetch_one(
        "SELECT * FROM events WHERE event_id = ?;",
        (int(event_id),),
        table="events",
        fallback=None,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Event not found.")

    raw_review = row.get("classification_review_json")
    if not raw_review:
        return {"status": None, "suggested_candidates": [], "review_reasons": [], "stale": False}
    try:
        review = json.loads(raw_review)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="Stored classification review data is invalid.") from exc
    if not isinstance(review, dict):
        raise HTTPException(status_code=500, detail="Stored classification review data is invalid.")
    candidates = review.get("suggested_candidates", [])
    reasons = review.get("review_reasons", [])
    if (
        not isinstance(candidates, list)
        or not all(isinstance(candidate, dict) for candidate in candidates)
        or not isinstance(reasons, list)
    ):
        raise HTTPException(status_code=500, detail="Stored classification review data is invalid.")

    current_fingerprint = compute_events_fingerprint([db_row_to_classification_event(row)])
    stale = review.get("source_fingerprint") != current_fingerprint
    return {
        "status": "STALE" if stale else review.get("status"),
        "suggested_candidates": [] if stale else candidates,
        "review_reasons": [] if stale else reasons,
        "stale": stale,
    }


@router.get("/api/admin/users", dependencies=[Depends(require_admin)])
def admin_list_users():
    """List registered client users with event subscription counts and total credits."""
    users = list_users()
    return {"count": len(users), "users": users}


@router.get("/api/admin/subscriptions", dependencies=[Depends(require_admin)])
def admin_list_subscriptions(limit: int = Query(200, ge=1, le=1000)):
    """List event subscriptions across all users."""
    subs = list_all_event_subscriptions(limit=limit)
    return {"count": len(subs), "subscriptions": subs}


@router.post("/api/admin/scrape", dependencies=[Depends(require_admin)])
async def admin_trigger_scrape(target: Optional[str] = Query(None, description="Optional fanpage slug/ID/URL")):
    """Unified scrape trigger for admin."""
    return await trigger_unified_scrape(target_slug_or_id=target)


def _match_fanpage_rows(all_rows, target: str):
    """Match active (fanpage, count) rows by ID, slug, exact URL, or URL substring."""
    cleaned = (target or "").strip()
    if not cleaned or cleaned.lower() == "all":
        return list(all_rows)
    exact_rows = [
        (fp, cnt)
        for fp, cnt in all_rows
        if str(fp.id) == cleaned
        or fp.slug.lower() == cleaned.lower()
        or fp.url.lower().rstrip("/") == cleaned.lower().rstrip("/")
    ]
    if exact_rows:
        return exact_rows
    return [
        (fp, cnt)
        for fp, cnt in all_rows
        if not cleaned.isdigit() and cleaned.lower() in fp.url.lower()
    ]


def _resolve_fanpage_limit(body: RefetchExtractRequest, fp) -> int:
    """Resolve per-fanpage post limit override (clamped to 1..50), falling back to body.limit."""
    overrides = body.fanpage_limits or {}
    raw_val = overrides.get(str(fp.id))
    if raw_val is None:
        raw_val = overrides.get(fp.slug)
    if raw_val is None and fp.slug:
        slug_lower = fp.slug.lower()
        for k, v in overrides.items():
            if str(k).strip().lower() == slug_lower:
                raw_val = v
                break
    if raw_val is None:
        return body.limit
    try:
        return max(1, min(50, int(raw_val)))
    except (TypeError, ValueError):
        return body.limit


@router.post("/api/admin/refetch-extract", dependencies=[Depends(require_admin)])
async def admin_refetch_and_extract(body: RefetchExtractRequest):
    """Refetch the N latest posts from one, multiple, or all fanpages and refeed to Event Extractor."""
    all_rows = list_fanpages(active_only=True)
    if body.fanpages is not None:
        targets = [str(t).strip() for t in body.fanpages if str(t).strip()]
        if not targets:
            raise HTTPException(status_code=400, detail="No fanpages selected for scraping.")
        rows = []
        seen_ids = set()
        for t in targets:
            for fp, cnt in _match_fanpage_rows(all_rows, t):
                if fp.id not in seen_ids:
                    seen_ids.add(fp.id)
                    rows.append((fp, cnt))
        if not rows:
            raise HTTPException(status_code=404, detail=f"No active fanpages matching {targets}.")
    else:
        target = (body.fanpage or "all").strip()
        rows = _match_fanpage_rows(all_rows, target)
        if not rows:
            raise HTTPException(status_code=404, detail=f"No active fanpage matching '{target}'.")

    total_fetched = 0
    total_new = 0
    total_events = 0
    total_llm = 0
    total_updated = 0
    total_errors = 0
    error_details: List[str] = []

    async with manager.scrape_lock:
        total_fps = len(rows)
        prog = _update_scrape_progress(
            running=True,
            total=total_fps,
            completed=0,
            percent=0,
            current_fanpage="",
            stage="starting",
            posts_fetched=0,
            new_posts=0,
            events_found=0,
            errors=0,
            message=f"Bắt đầu thu thập bài viết cho {total_fps} fanpage...",
        )
        await manager.broadcast_to_all({"event": "scrape_progress", **prog})
        await manager.broadcast_to_all(
            {
                "event": "status",
                "message": f"Refetching latest posts for {total_fps} fanpage(s)...",
            }
        )
        for idx, (fp, _) in enumerate(rows):
            fp_label = fp.name or fp.slug
            fp_limit = _resolve_fanpage_limit(body, fp)
            scroll_count = max(SCROLL_COUNT, min(12, (fp_limit // 3) + 2))
            prog = _update_scrape_progress(
                current_fanpage=fp_label,
                stage="scraping",
                percent=int((idx / max(1, total_fps)) * 100),
                message=f"[{idx + 1}/{total_fps}] Đang thu thập tối đa {fp_limit} bài viết từ {fp_label}...",
            )
            await manager.broadcast_to_all({"event": "scrape_progress", **prog})
            try:
                page_title, scraped_items = await scrape_fanpage(fp.url, scroll_count=scroll_count)
                latest_items = scraped_items[:fp_limit]
                total_fetched += len(latest_items)

                resolved_name = update_fanpage_metadata(fp.id, name=page_title)
                if resolved_name:
                    fp.name = resolved_name

                new_posts = save_posts(fp.id, latest_items)
                total_new += len(new_posts)

                prog = _update_scrape_progress(
                    stage="extracting",
                    posts_fetched=total_fetched,
                    new_posts=total_new,
                    percent=min(99, int(((idx + 0.5) / max(1, total_fps)) * 100)),
                    message=f"[{idx + 1}/{total_fps}] Đang trích xuất sự kiện từ {fp.name or fp.slug}...",
                )
                await manager.broadcast_to_all({"event": "scrape_progress", **prog})

                ev_stats = await asyncio.to_thread(
                    analyze_fanpage_posts,
                    fp.id,
                    limit=fp_limit,
                    force_recheck=body.force_recheck,
                    scraped_items=latest_items,
                )
                total_events += int(ev_stats.get("events", 0))
                total_llm += int(ev_stats.get("llm_calls", 0))
                total_updated += int(ev_stats.get("updated", 0))
                ev_err_count = int(ev_stats.get("errors", 0))
                total_errors += ev_err_count
                if ev_err_count > 0:
                    error_details.append(f"{fp.slug}: {ev_err_count} LLM/extraction error(s)")

                if new_posts:
                    await manager.on_new_posts_scraped(fp, new_posts)
                if ev_stats.get("updated_events"):
                    await manager.on_events_updated(fp, ev_stats["updated_events"])
            except Exception as exc:
                total_errors += 1
                error_details.append(f"{fp.slug}: {exc}")
                print(f"[admin] Error refetching {fp.url}: {exc}")

            prog = _update_scrape_progress(
                completed=idx + 1,
                posts_fetched=total_fetched,
                new_posts=total_new,
                events_found=total_events,
                errors=total_errors,
                percent=min(98, int(((idx + 1) / max(1, total_fps)) * 100)),
                message=f"Đã xử lý {idx + 1}/{total_fps} fanpage ({total_events} sự kiện).",
            )
            await manager.broadcast_to_all({"event": "scrape_progress", **prog})

            if idx < total_fps - 1:
                await asyncio.sleep(2.5)

        prog = _update_scrape_progress(stage="syncing", percent=99, message="Đang đồng bộ thư mục sự kiện...")
        await manager.broadcast_to_all({"event": "scrape_progress", **prog})
        await asyncio.to_thread(sync_all_event_folders)
        invalidate_fanpages_cache()

    msg = (
        f"Refetched {total_fetched} latest post(s) across {len(rows)} fanpage(s): "
        f"+{total_new} new post(s), {total_llm} LLM call(s), {total_events} event(s) found"
        + (f", {total_updated} updated" if total_updated else "")
        + (f", {total_errors} error(s)" if total_errors else "")
        + "."
        + (f" Details: {' | '.join(error_details)}" if error_details else "")
    )
    prog = _update_scrape_progress(
        running=False,
        completed=len(rows),
        percent=100,
        stage="done",
        message=msg,
    )
    await manager.broadcast_to_all({"event": "scrape_progress", **prog})
    await manager.broadcast_to_all({"event": "status", "message": msg, "refresh_tree": True})

    return {
        "status": "ok",
        "fanpages_processed": len(rows),
        "posts_fetched": total_fetched,
        "new_posts": total_new,
        "llm_calls": total_llm,
        "events_found": total_events,
        "updated": total_updated,
        "errors": total_errors,
        "error_details": error_details,
        "message": msg,
    }


@router.post("/api/admin/import-crawl", dependencies=[Depends(require_admin)])
async def admin_import_crawl(body: ImportCrawlRequest):
    """Receive scraped fanpage posts pushed from external crawlers and run unified extraction."""
    total_new_posts = 0
    total_events = 0
    fanpages_synced = 0

    for fp_payload in body.fanpages:
        try:
            fp, _ = add_fanpage(fp_payload.url, fp_payload.name)
        except ValueError:
            continue

        resolved_name = update_fanpage_metadata(fp.id, name=fp_payload.name)
        if resolved_name:
            fp.name = resolved_name

        scraped_items = []
        for p in fp_payload.posts:
            pub_dt = None
            if p.published_at:
                try:
                    pub_dt = ensure_local_tz(datetime.fromisoformat(p.published_at.replace("Z", "+00:00")))
                except Exception:
                    pub_dt = None
            scraped_items.append(
                {
                    "post_id": p.post_id,
                    "post_url": p.post_url,
                    "content": p.content,
                    "media_urls": p.media_urls,
                    "published_at": pub_dt,
                }
            )

        new_posts = save_posts(fp.id, scraped_items)
        total_new_posts += len(new_posts)

        ev_stats = await asyncio.to_thread(
            analyze_fanpage_posts,
            fp.id,
            limit=body.extract_limit,
            force_recheck=body.force_recheck,
            scraped_items=scraped_items,
        )
        total_events += int(ev_stats.get("events", 0))
        fanpages_synced += 1

        if new_posts:
            await manager.on_new_posts_scraped(fp, new_posts)
        if ev_stats.get("updated_events"):
            await manager.on_events_updated(fp, ev_stats["updated_events"])

    await asyncio.to_thread(sync_all_event_folders)
    await manager.broadcast_to_all(
        {
            "event": "status",
            "message": f"Synced scheduled crawl: {fanpages_synced} fanpage(s), {total_new_posts} new post(s).",
            "refresh_tree": True,
        }
    )
    return {
        "status": "ok",
        "fanpages_synced": fanpages_synced,
        "new_posts": total_new_posts,
        "events_found": total_events,
    }


def _parse_event_dt(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not str(raw).strip():
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LOCAL_TIMEZONE)
        return dt.astimezone(LOCAL_TIMEZONE)
    except Exception:
        return None


def _count_ongoing_events_for_fanpage(fp, active_events, now_dt: datetime) -> int:
    fp_slug = (fp.slug or "").lower()
    fp_name = (fp.name or "").lower()
    count = 0
    for ev in active_events:
        if ev.is_cancelled:
            continue
        src_low = (ev.sources or "").lower()
        purl_low = (ev.post_url or "").lower()
        matched = (
            (fp_slug and (fp_slug in src_low or fp_slug in purl_low))
            or (fp_name and fp_name in src_low)
        )
        if not matched:
            continue
        effective_close = (
            _parse_event_dt(ev.reg_end_datetime)
            or _parse_event_dt(ev.event_end_datetime)
            or _parse_event_dt(ev.event_start_datetime)
        )
        if effective_close is None or effective_close >= now_dt:
            count += 1
    return count


@router.get("/api/admin/fanpages", dependencies=[Depends(require_admin)])
def admin_list_fanpages(force: bool = Query(False, description="Bypass cache and reload from DB")):
    global _FANPAGES_CACHE_DATA, _FANPAGES_CACHE_AT
    now_mono = time.monotonic()
    if (
        not force
        and _FANPAGES_CACHE_DATA is not None
        and (now_mono - _FANPAGES_CACHE_AT) < _FANPAGES_CACHE_TTL_SECONDS
    ):
        return _FANPAGES_CACHE_DATA

    active_events = get_all_events(limit=2000)
    now_dt = datetime.now(LOCAL_TIMEZONE)
    payload = [
        {
            **fp.to_dict(),
            "post_count": count,
            "event_count": count_fanpage_events_file(fp.slug),
            "ongoing_event_count": _count_ongoing_events_for_fanpage(fp, active_events, now_dt),
        }
        for fp, count in list_fanpages(active_only=False)
    ]
    _FANPAGES_CACHE_DATA = payload
    _FANPAGES_CACHE_AT = now_mono
    return payload


@router.post("/api/admin/extract-post", dependencies=[Depends(require_admin)])
async def admin_extract_post(body: AddFanpageRequest):
    """Fetch a single Facebook post URL, feed it to the extractor, and add its fanpage if it is an event."""
    res = await process_single_post_url(body.url)
    invalidate_fanpages_cache()
    return res


@router.post("/api/admin/fanpages", dependencies=[Depends(require_admin)])
async def admin_add_fanpage(body: AddFanpageRequest):
    if is_facebook_post_url(body.url):
        res = await process_single_post_url(body.url)
        invalidate_fanpages_cache()
        return {
            "created": bool(res.get("fanpage_added")),
            "scrape_mode": "single_post_extract",
            **res,
        }

    try:
        fp, created = add_fanpage(body.url, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    scrape_mode = "already_tracked"
    message = "Fanpage already tracked."
    if created:
        invalidate_fanpages_cache()
        res = await trigger_unified_scrape(fp.slug)
        scrape_mode = res.get("mode", "queued_for_actions")
        message = f"Added. {res.get('message', '')}".strip()
        await manager.broadcast_to_all(
            {"event": "status", "message": f"Added fanpage: {fp.name or fp.slug}", "refresh_tree": True}
        )

    return {"created": created, "scrape_mode": scrape_mode, "message": message, "fanpage": fp.to_dict()}


@router.patch("/api/admin/fanpages/{fanpage_id}", dependencies=[Depends(require_admin)])
@router.put("/api/admin/fanpages/{fanpage_id}", dependencies=[Depends(require_admin)])
async def admin_update_fanpage(fanpage_id: int, body: UpdateFanpageRequest):
    try:
        updated = update_fanpage(fanpage_id, name=body.name, url=body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Fanpage not found.")
    invalidate_fanpages_cache()
    await manager.broadcast_to_all(
        {"event": "status", "message": f"Updated fanpage: {updated.name or updated.slug}", "refresh_tree": True}
    )
    return {"fanpage": updated.to_dict()}


@router.patch("/api/admin/events/{event_id}", dependencies=[Depends(require_admin)])
async def admin_update_event_classification(
    event_id: int,
    body: dict = Body(default_factory=dict),
):
    """Manually update an event's rubric `category`, `min_credit`, `is_mandatory`, `penalty_credit`, or eligibility."""
    has_category = "category" in body
    raw_cat = body.get("category")
    cat_str = str(raw_cat).strip() if raw_cat is not None else ""
    if not has_category or not cat_str or cat_str.lower() == "null":
        new_category: Optional[str] = None
    else:
        import re as _re
        if not _re.match(r"^[1-5](?:\.\d+)?$", cat_str):
            raise HTTPException(
                status_code=400,
                detail="Invalid category. Expected '1'..'5', criterion code like '1.6', or null.",
            )
        new_category = cat_str

    raw_credit = body.get("min_credit")
    explicit_credit: Optional[int] = None
    if raw_credit is not None and str(raw_credit).strip() != "":
        try:
            explicit_credit = max(0, int(raw_credit))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="min_credit must be a non-negative integer.")

    has_is_mandatory = "is_mandatory" in body and body.get("is_mandatory") is not None
    explicit_mandatory: Optional[bool] = bool(body.get("is_mandatory")) if has_is_mandatory else None

    has_penalty_credit = "penalty_credit" in body
    explicit_penalty: Optional[int] = None
    if has_penalty_credit:
        raw_pen = body.get("penalty_credit")
        if raw_pen is None or str(raw_pen).strip() == "":
            explicit_penalty = 0
        elif isinstance(raw_pen, bool):
            raise HTTPException(status_code=400, detail="penalty_credit must be an integer between -100 and 0.")
        else:
            try:
                explicit_penalty = int(raw_pen)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="penalty_credit must be an integer between -100 and 0.")
            if explicit_penalty > 0 or explicit_penalty < -100:
                raise HTTPException(status_code=400, detail="penalty_credit must be between -100 and 0.")

    from src.extraction.eligibility import ALLOWED_FACULTIES, ALLOWED_SCHOOLS, normalize_faculty_token, normalize_school_token

    has_eligible_schools = "eligible_schools" in body
    explicit_schools: Optional[List[str]] = None
    if has_eligible_schools:
        raw_schools = body.get("eligible_schools")
        if raw_schools is None:
            explicit_schools = []
        elif not isinstance(raw_schools, list):
            raise HTTPException(status_code=400, detail="eligible_schools must be a list of school codes.")
        else:
            explicit_schools = []
            for item in raw_schools:
                tok = str(item or "").strip()
                if not tok:
                    continue
                norm = normalize_school_token(tok)
                if not norm or norm not in ALLOWED_SCHOOLS:
                    raise HTTPException(status_code=400, detail=f"Unknown school code: {tok}")
                if norm not in explicit_schools:
                    explicit_schools.append(norm)

    has_eligible_faculties = "eligible_faculties" in body
    explicit_faculties: Optional[List[str]] = None
    if has_eligible_faculties:
        raw_faculties = body.get("eligible_faculties")
        if raw_faculties is None:
            explicit_faculties = []
        elif not isinstance(raw_faculties, list):
            raise HTTPException(status_code=400, detail="eligible_faculties must be a list of faculty names.")
        else:
            explicit_faculties = []
            for item in raw_faculties:
                tok = str(item or "").strip()
                if not tok:
                    continue
                norm = normalize_faculty_token(tok)
                if not norm or norm not in ALLOWED_FACULTIES:
                    raise HTTPException(status_code=400, detail=f"Unknown faculty name: {tok}")
                if norm not in explicit_faculties:
                    explicit_faculties.append(norm)

    def _apply() -> dict:
        from database import decode_json_list, get_drl_db
        from src.credit_calculation.credit_calculator import CreditCalculator

        db = get_drl_db()
        row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
        if not row:
            raise HTTPException(status_code=404, detail="Event not found.")

        effective_category = new_category if has_category else row.get("category")
        if effective_category is None:
            new_credit: Optional[int] = explicit_credit
        elif explicit_credit is not None:
            new_credit = explicit_credit
        elif has_category:
            calc = CreditCalculator(db=db)
            ev_for_calc = {**row, "category": effective_category}
            new_credit = int(calc.credit_calc(ev_for_calc, role="participant"))
        else:
            new_credit = row.get("min_credit")

        new_penalty = explicit_penalty if explicit_penalty is not None else min(0, int(row.get("penalty_credit") or 0))
        new_mandatory = (
            explicit_mandatory
            if explicit_mandatory is not None
            else (bool(row.get("is_mandatory", False)) or new_penalty < 0)
        )
        if new_penalty < 0:
            new_mandatory = True

        new_schools = (
            explicit_schools
            if has_eligible_schools and explicit_schools is not None
            else decode_json_list(row.get("eligible_schools"), [])
        )
        new_faculties = (
            explicit_faculties
            if has_eligible_faculties and explicit_faculties is not None
            else decode_json_list(row.get("eligible_faculties"), [])
        )

        now_ts = now_iso_utc7()
        update_fields: dict = {
            "is_mandatory": bool(new_mandatory),
            "penalty_credit": new_penalty,
            "updated_at": now_ts,
        }
        if has_category:
            update_fields["category"] = new_category
            update_fields["min_credit"] = new_credit
            if new_category is not None:
                update_fields["classification_review_json"] = None
        elif explicit_credit is not None:
            update_fields["min_credit"] = new_credit
        if has_eligible_schools:
            update_fields["eligible_schools"] = new_schools
        if has_eligible_faculties:
            update_fields["eligible_faculties"] = new_faculties

        db.update_records(
            "events",
            update_fields,
            {"event_id": int(event_id)},
        )
        return {
            "ok": True,
            "event_id": int(event_id),
            "category": effective_category,
            "min_credit": new_credit,
            "is_mandatory": new_mandatory,
            "penalty_credit": new_penalty,
            "eligible_schools": new_schools,
            "eligible_faculties": new_faculties,
            "updated_at": now_ts,
        }

    result = await asyncio.to_thread(_apply)
    invalidate_prototype_event_cache(event_id)
    invalidate_fanpages_cache()
    await asyncio.to_thread(sync_all_event_folders)
    await manager.broadcast_to_all(
        {
            "event": "status",
            "message": f"Updated classification for event #{event_id} -> {result['category']} (+{result['min_credit'] or 0} ĐRL)",
            "refresh_tree": True,
        }
    )
    return result


@router.delete("/api/admin/events/{event_id}", dependencies=[Depends(require_admin)])
async def admin_delete_event(event_id: int):
    """Delete an extracted post/event by ID and refresh distributed feeds & recommendation caches."""
    deleted = await asyncio.to_thread(delete_event_by_id, event_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Event not found.")
    invalidate_prototype_event_cache(event_id)
    invalidate_fanpages_cache()
    await asyncio.to_thread(sync_all_event_folders)
    await manager.broadcast_to_all(
        {
            "event": "status",
            "message": f"Deleted post/event #{event_id}: {deleted.title}",
            "refresh_tree": True,
        }
    )
    return {"ok": True, "deleted": deleted.to_dict()}


@router.delete("/api/admin/fanpages", dependencies=[Depends(require_admin)])
async def admin_remove_fanpage(identifier: str = Query(..., description="Fanpage id, slug or URL")):
    removed = remove_fanpage(identifier)
    if not removed:
        raise HTTPException(status_code=404, detail="Fanpage not found.")
    (FEEDS_DIR / f"{removed.slug}.xml").unlink(missing_ok=True)
    purge_fanpage_events(removed.id, removed.slug, fanpage_name=removed.name)
    invalidate_fanpages_cache()
    await manager.broadcast_to_all(
        {"event": "status", "message": f"Removed fanpage: {removed.name or removed.slug}", "refresh_tree": True}
    )
    return {"removed": removed.to_dict()}
