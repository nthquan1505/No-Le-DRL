"""Scraper-to-Extractor & Email Inbox orchestration bridge backed by `drl_database.db`.

Routes all Facebook fanpage post batches, single-post URL extractions, and client email
inbox submissions strictly through `src.extraction.pipeline.ExtractionPipeline` and
`DRLDatabaseManager` (`drl_database.db`), emitting `SIGNAL_EXTRACTION_COMPLETED` for
downstream `[CLF]` and `[CRD]` listeners.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any, Dict, List, Mapping, Optional, Sequence

from config import FEEDS_DIR, LOCAL_TIMEZONE
from database import (
    EmailMessage,
    EventRecord,
    Fanpage,
    append_inbox_message_log,
    ensure_local_tz,
    get_all_events,
    get_drl_db,
    get_event_by_id,
    get_inbox_messages,
    get_posts_for_fanpage,
    init_db,
    list_fanpages,
    local_now_iso,
)
from src.extraction.pipeline import get_extraction_pipeline


def _shallow_email_signature(subject: str, sender: str, content: str) -> str:
    """Compute a normalized shallow signature to reject duplicate forwarded emails before LLM extraction."""
    norm_sub = re.sub(r"^(?:\s*(?:fw|fwd|re)\s*:\s*)+", "", (subject or "").strip(), flags=re.IGNORECASE)
    norm_sub = re.sub(r"\s+", " ", norm_sub).strip().lower()
    norm_body = re.sub(r"\s+", " ", (content or "").strip()).lower()[:1200]
    norm_sender = (sender or "").strip().lower()
    return hashlib.sha256(f"{norm_sub}|{norm_sender}|{norm_body}".encode("utf-8")).hexdigest()[:24]


def sync_all_event_folders(_unused_session: Any = None) -> Dict[str, int]:
    """Export active `drl_database.db` events into distributed `feeds/**/*.json` folders."""
    init_db()
    now_iso = local_now_iso()
    all_records = get_all_events(limit=2000)
    all_events_list = [ev.to_dict() for ev in all_records]

    # 1. Unified feed (`feeds/all/events.json`)
    all_path = FEEDS_DIR / "all" / "events.json"
    all_path.parent.mkdir(parents=True, exist_ok=True)
    all_path.write_text(
        json.dumps(
            {
                "folder": "all",
                "description": "Deduplicated & classified events from drl_database.db",
                "updated_at": now_iso,
                "count": len(all_events_list),
                "events": all_events_list,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 2. Per-fanpage feeds (`feeds/fanpages/<slug>/events.json`)
    for fp, _ in list_fanpages(active_only=False):
        fp_events = [ev.to_dict() for ev in get_all_events(fanpage_id=fp.fanpage_id, limit=500)]
        fp_path = FEEDS_DIR / "fanpages" / fp.slug / "events.json"
        fp_path.parent.mkdir(parents=True, exist_ok=True)
        fp_path.write_text(
            json.dumps(
                {
                    "folder": f"fanpages/{fp.slug}",
                    "fanpage": fp.to_dict(),
                    "updated_at": now_iso,
                    "count": len(fp_events),
                    "events": fp_events,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    # 3. Email-sourced events (`feeds/emails/events.json`)
    email_events_list = [ev.to_dict() for ev in get_all_events(source_type="email", limit=500)]
    email_path = FEEDS_DIR / "emails" / "events.json"
    email_path.parent.mkdir(parents=True, exist_ok=True)
    email_path.write_text(
        json.dumps(
            {
                "folder": "emails",
                "description": "Events extracted from forwarded client emails",
                "updated_at": now_iso,
                "count": len(email_events_list),
                "events": email_events_list,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    inbox_msgs = get_inbox_messages(limit=200)
    return {
        "all_events": len(all_events_list),
        "email_events": len(email_events_list),
        "inbox_messages": len(inbox_msgs),
    }


def ingest_email_message(
    content: str,
    subject: str = "",
    client_id: str = "anonymous",
    message_id: Optional[str] = None,
    sender: Optional[str] = None,
    received_at: Optional[str] = None,
    media_urls: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Perform shallow email pre-deduplication and run `[EXT]` into `drl_database.db`."""
    init_db()
    clean_client = (client_id or "anonymous").strip() or "anonymous"
    clean_subject = (subject or "").strip()
    clean_content = (content or "").strip()
    clean_sender = (sender or "").strip() or None
    media = [u.strip() for u in (media_urls or []) if u and str(u).strip()]

    rec_dt = datetime.now(LOCAL_TIMEZONE)
    if received_at:
        parsed = ensure_local_tz(received_at)
        if parsed is not None:
            rec_dt = parsed

    shallow_sig = _shallow_email_signature(clean_subject, clean_sender or "", clean_content)
    clean_msg_id = str(message_id).strip() if (message_id and str(message_id).strip()) else f"email_{shallow_sig}"

    # Shallow pre-deduplication across message_id and normalized subject+sender+body signature
    for prev in get_inbox_messages(limit=200):
        prev_sig = _shallow_email_signature(prev.subject, prev.sender or "", prev.content)
        if prev.message_id == clean_msg_id or prev_sig == shallow_sig:
            ev_rec = get_event_by_id(prev.event_id) if prev.event_id else None
            return {
                "status": "duplicate",
                "reason": "shallow_email_dedup_matched",
                "is_event": prev.is_event,
                "is_duplicate": True,
                "is_updated": False,
                "changes": {},
                "event_id": prev.event_id,
                "event": ev_rec.to_dict() if ev_rec else None,
                "inbox_message": prev.to_dict(),
            }

    pipeline = get_extraction_pipeline()
    res = pipeline.extract_email(
        content=clean_content,
        subject=clean_subject,
        sender=clean_sender or clean_client,
        message_id=clean_msg_id,
        received_at=rec_dt.isoformat(),
        images_url=media,
        skip_seen=True,
    )

    is_event = res.action in ("created", "updated", "duplicate", "cancelled") and res.event_id is not None
    ev_rec = get_event_by_id(int(res.event_id)) if res.event_id is not None else None
    ev_dict = ev_rec.to_dict() if ev_rec else None
    changes = {f: "updated" for f in (res.changed_fields or [])}

    msg_row = EmailMessage(
        message_id=clean_msg_id,
        client_id=clean_client,
        subject=clean_subject,
        sender=clean_sender,
        content=clean_content,
        media_urls_json=json.dumps(media, ensure_ascii=False),
        received_at=rec_dt,
        ingested_at=datetime.now(LOCAL_TIMEZONE),
        status=res.action,
        is_event=is_event,
        event_id=res.event_id,
        changes_json=json.dumps(changes, ensure_ascii=False),
        analysis_json=json.dumps(ev_dict or {}, ensure_ascii=False),
    )
    append_inbox_message_log(msg_row)
    sync_all_event_folders()

    return {
        "status": res.action,
        "is_event": is_event,
        "is_duplicate": res.action in ("duplicate", "skipped_seen"),
        "is_updated": res.action in ("updated", "cancelled"),
        "changes": changes,
        "event_id": res.event_id,
        "event": ev_dict,
        "inbox_message": msg_row.to_dict(),
    }


def analyze_fanpage_posts(
    fanpage_id: int,
    limit: Optional[int] = None,
    force_recheck: bool = False,
    scraped_items: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Feed scraped posts of a fanpage into `ExtractionPipeline` (`drl_database.db`)."""
    db = init_db()
    stats: Dict[str, Any] = {
        "analyzed": 0,
        "llm_calls": 0,
        "events": 0,
        "updated": 0,
        "duplicates": 0,
        "errors": 0,
        "updated_events": [],
    }
    fp_row = db.fetch_one("SELECT * FROM fanpages WHERE fanpage_id = ?;", (int(fanpage_id),), table="fanpages")
    if not fp_row:
        return stats
    fp = Fanpage.from_db_row(fp_row)

    if scraped_items is not None:
        posts_payload = list(scraped_items[:limit] if (limit and limit > 0) else scraped_items)
    else:
        cached_posts = get_posts_for_fanpage(fp.fanpage_id, limit=limit or 50)
        posts_payload = [p.to_dict() for p in cached_posts]

    if not posts_payload:
        return stats

    pipeline = get_extraction_pipeline()
    summary = pipeline.extract_scraped_posts(
        posts=posts_payload,
        fanpage_name=fp.fanpage_name or fp.slug,
        fanpage_id=fp.fanpage_id,
        skip_seen=not force_recheck,
    )

    updated_events: List[Dict[str, Any]] = []
    for item_res in summary.results:
        if item_res.action in ("updated", "cancelled") and item_res.event_id is not None:
            ev_rec = get_event_by_id(int(item_res.event_id))
            if ev_rec:
                updated_events.append(
                    {
                        "event": ev_rec.to_dict(),
                        "changes": {f: "updated" for f in (item_res.changed_fields or [])},
                    }
                )

    stats.update(
        {
            "analyzed": summary.total_items - summary.skipped_seen,
            "llm_calls": 1 if summary.llm_candidates > 0 else 0,
            "events": summary.created,
            "updated": summary.updated + summary.cancelled,
            "duplicates": summary.duplicates + summary.skipped_seen,
            "errors": summary.errors,
            "updated_events": updated_events,
        }
    )
    sync_all_event_folders()
    return stats


def purge_fanpage_events(fanpage_id: int, slug: str, fanpage_name: Optional[str] = None) -> None:
    """Clean up feed folders and soft-cancel events belonging exclusively to a removed fanpage."""
    db = init_db()
    slug_low = (slug or "").strip().lower()
    if slug_low:
        for row in db.fetch_all("SELECT event_id, sources FROM events WHERE is_cancelled = FALSE;", table="events"):
            src = str(row.get("sources") or "").lower()
            if slug_low in src and "|" not in src.replace("organizer:", ""):
                db.update_records("events", {"is_cancelled": True}, {"event_id": int(row["event_id"])})
    shutil.rmtree(FEEDS_DIR / slug, ignore_errors=True)
    shutil.rmtree(FEEDS_DIR / "fanpages" / slug, ignore_errors=True)
    sync_all_event_folders()


async def extract_single_post_url(post_url: str) -> Dict[str, Any]:
    """Scrape a single Facebook post URL and run `ExtractionPipeline` into `drl_database.db`."""
    init_db()
    pipeline = get_extraction_pipeline()
    res = await pipeline.extract_single_facebook_url(post_url)
    if not res.get("ok"):
        return {
            "status": "error",
            "is_event": False,
            "fanpage_added": False,
            "fanpage": None,
            "fanpage_url": None,
            "event": None,
            "detail": res.get("detail") or res.get("reason") or "Failed to extract post URL.",
        }

    action = str(res.get("action") or "ignored")
    is_event = action in ("created", "updated", "duplicate", "cancelled") and res.get("event_id") is not None
    ev_rec = get_event_by_id(int(res["event_id"])) if res.get("event_id") is not None else None
    fp_obj: Optional[Fanpage] = None
    if res.get("fanpage_id") is not None:
        fp_row = get_drl_db().fetch_one(
            "SELECT * FROM fanpages WHERE fanpage_id = ?;",
            (int(res["fanpage_id"]),),
            table="fanpages",
        )
        if fp_row:
            fp_obj = Fanpage.from_db_row(fp_row)

    sync_all_event_folders()
    return {
        "status": action if is_event else "not_event",
        "is_event": is_event,
        "fanpage_added": False,
        "fanpage": fp_obj.to_dict() if fp_obj else None,
        "fanpage_url": fp_obj.facebook_url if fp_obj else None,
        "changes": {},
        "event": ev_rec.to_dict() if ev_rec else None,
        "detail": res.get("reason") or "",
    }
