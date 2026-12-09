"""Server-side email inbox service backed by `ExtractionPipeline` and `drl_database.db`.

Pure-Python service layer (zero FastAPI / SQLAlchemy dependencies) providing:
  - Constant-time `X-Ingest-Token` verification (`verify_ingest_token`)
  - Remote filter config distribution (`get_public_filter_config`, stripping local secrets)
  - Hash-first deduplication store (`check_known_email_hashes`, `record_seen_email_hashes`)
  - Single-batch email extraction into `drl_database.db` (`ingest_email_batch_to_drl`)
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import requests

from config import LOCAL_TIMEZONE
from database import EmailMessage, EventRecord, append_inbox_message_log, ensure_local_tz

from .contracts import RawIngestionItem
from .pipeline import ExtractionPipeline, get_extraction_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EMAIL_INGESTION_DIR = PROJECT_ROOT / "email_ingestion"
DEFAULT_FILTER_CONFIG_PATH = EMAIL_INGESTION_DIR / "filter_config.json"
DEFAULT_EMAIL_SEEN_HASHES_PATH = PROJECT_ROOT / "data" / "email_seen_hashes.json"

LOCAL_ONLY_FILTER_CONFIG_KEYS = frozenset(
    {"ingest_api_key", "ingest_endpoint", "client_id", "auto_sync_config"}
)
MAX_SEEN_HASHES = 10_000

_HASH_STORE_LOCK = threading.Lock()


def verify_ingest_token(candidate: str, expected: Optional[str] = None) -> bool:
    """Validate `X-Ingest-Token` against `INGEST_API_KEY` using constant-time comparison."""
    exp = (expected if expected is not None else os.environ.get("INGEST_API_KEY", "")).strip()
    cand = (candidate or "").strip()
    if not exp or not cand:
        return False
    return hmac.compare_digest(cand.encode("utf-8"), exp.encode("utf-8"))


def get_public_filter_config(
    client_version: Optional[int] = None,
    config_path: Path = DEFAULT_FILTER_CONFIG_PATH,
) -> Dict[str, Any]:
    """Return remote filter config for email ingestion clients with local secrets removed."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Email filter config not found: {config_path}")

    raw_data = json.loads(config_path.read_text(encoding="utf-8"))
    server_version = int(raw_data.get("version", 0))

    if client_version is not None and server_version <= int(client_version):
        return {"up_to_date": True, "version": server_version}

    public_cfg = {k: v for k, v in raw_data.items() if k not in LOCAL_ONLY_FILTER_CONFIG_KEYS}
    public_cfg["up_to_date"] = False
    return public_cfg


def _read_hash_list_unlocked(store_path: Path) -> List[str]:
    if not store_path.is_file():
        return []
    try:
        data = json.loads(store_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except Exception:
        pass
    return []


def load_seen_email_hashes(store_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH) -> List[str]:
    with _HASH_STORE_LOCK:
        return _read_hash_list_unlocked(store_path)


def check_known_email_hashes(
    hashes: Sequence[str],
    store_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH,
) -> Dict[str, Any]:
    """Return subset of `hashes` already seen by the server so bodies need not be uploaded."""
    cleaned: List[str] = []
    seen_req: set[str] = set()
    for h in hashes or []:
        hs = str(h or "").strip()
        if hs and hs not in seen_req:
            seen_req.add(hs)
            cleaned.append(hs)

    known_set = set(load_seen_email_hashes(store_path=store_path))
    known = [h for h in cleaned if h in known_set]
    return {"known": known, "total_checked": len(cleaned)}


def record_seen_email_hashes(
    hashes: Sequence[str],
    store_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH,
    max_hashes: int = MAX_SEEN_HASHES,
) -> int:
    """Append newly processed hashes atomically, preserving order and bounding history size."""
    incoming = [str(h or "").strip() for h in (hashes or []) if str(h or "").strip()]
    if not incoming:
        return 0

    with _HASH_STORE_LOCK:
        existing = _read_hash_list_unlocked(store_path)
        existing_set = set(existing)
        added = 0
        for h in incoming:
            if h not in existing_set:
                existing.append(h)
                existing_set.add(h)
                added += 1

        if added == 0:
            return 0

        trimmed = existing[-max_hashes:] if max_hashes > 0 else existing
        store_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".email_hashes_", suffix=".tmp", dir=str(store_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(json.dumps(trimmed, ensure_ascii=False, indent=2) + "\n")
            os.replace(tmp_name, store_path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return added


def ingest_email_batch_to_drl(
    emails: Sequence[Mapping[str, Any]],
    *,
    caller_client_id: Optional[str] = None,
    pipeline: Optional[ExtractionPipeline] = None,
    seen_hashes_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH,
    skip_seen: bool = True,
    inbox_log_path: Optional[Path] = None,
    log_to_inbox: Optional[bool] = None,
) -> Dict[str, Any]:
    """Run one batched `ExtractionPipeline.extract_items()` pass on submitted emails into `drl_database.db`."""
    active_pipeline = pipeline if pipeline is not None else get_extraction_pipeline()
    should_log_inbox = log_to_inbox if log_to_inbox is not None else (pipeline is None or inbox_log_path is not None)

    raw_items: List[RawIngestionItem] = []
    submitted_hashes: List[Optional[str]] = []
    item_meta: List[Dict[str, Any]] = []

    for entry in emails or []:
        content = str(entry.get("content") or "").strip()
        if not content:
            continue

        effective_client = (
            caller_client_id
            or str(entry.get("client_id") or "anonymous").strip()
            or "anonymous"
        )
        raw_sender = str(entry.get("sender") or "").strip()
        sender = raw_sender or effective_client
        client_hash = str(entry.get("content_hash") or "").strip() or None
        msg_id = str(entry.get("message_id") or "").strip() or client_hash or None
        media = [str(u).strip() for u in (entry.get("media_urls") or entry.get("images_url") or []) if str(u).strip()]
        subject = str(entry.get("subject") or "").strip()
        received_raw = entry.get("received_at")

        raw_item = RawIngestionItem.from_email(
            content=content,
            subject=subject,
            sender=sender,
            message_id=msg_id,
            received_at=received_raw,
            images_url=media,
        )
        raw_items.append(raw_item)
        submitted_hashes.append(client_hash)
        item_meta.append(
            {
                "client_id": effective_client,
                "sender": raw_sender or effective_client,
                "subject": subject,
                "content": content,
                "media": media,
                "received_at": received_raw,
            }
        )

    if not raw_items:
        return {
            "processed": 0,
            "created": 0,
            "updated": 0,
            "cancelled": 0,
            "duplicates": 0,
            "ignored": 0,
            "skipped_seen": 0,
            "errors": 0,
            "results": [],
        }

    summary = active_pipeline.extract_items(raw_items, skip_seen=skip_seen)

    formatted_results: List[Dict[str, Any]] = []
    hashes_to_record: List[str] = []

    for raw_item, client_hash, meta, res in zip(raw_items, submitted_hashes, item_meta, summary.results):
        ev_row: Optional[Dict[str, Any]] = None
        if res.event_id is not None:
            if res.action == "created":
                active_pipeline.db.execute_write(
                    "UPDATE events SET moderation_status = 'pending' WHERE event_id = ?;",
                    (int(res.event_id),),
                )
            ev_row = active_pipeline.db.fetch_one(
                "SELECT * FROM events WHERE event_id = ?;",
                (res.event_id,),
                table="events",
            )

        is_event = res.classification != "not_event"
        if res.action != "error":
            if client_hash:
                hashes_to_record.append(client_hash)
            hashes_to_record.append(raw_item.content_hash)

        inbox_msg_dict: Optional[Dict[str, Any]] = None
        if should_log_inbox and res.action != "skipped_seen":
            rec_dt = ensure_local_tz(meta["received_at"]) or datetime.now(LOCAL_TIMEZONE)
            ev_dict = EventRecord.from_db_row(ev_row).to_dict() if ev_row else {}
            changes = {f: "updated" for f in (res.changed_fields or [])}
            msg_row = EmailMessage(
                message_id=str(res.source_id or raw_item.source_id),
                client_id=meta["client_id"],
                subject=meta["subject"],
                sender=meta["sender"],
                content=meta["content"],
                media_urls_json=json.dumps(meta["media"], ensure_ascii=False),
                received_at=rec_dt,
                ingested_at=datetime.now(LOCAL_TIMEZONE),
                status=res.action,
                is_event=is_event and res.event_id is not None,
                event_id=res.event_id,
                changes_json=json.dumps(changes, ensure_ascii=False),
                analysis_json=json.dumps(ev_dict, ensure_ascii=False),
            )
            append_inbox_message_log(msg_row, log_path=inbox_log_path)
            inbox_msg_dict = msg_row.to_dict()

        formatted_results.append(
            {
                "source_id": res.source_id,
                "status": res.action,
                "action": res.action,
                "classification": res.classification,
                "extraction_method": res.extraction_method,
                "reason": res.reason,
                "is_event": is_event,
                "is_duplicate": res.action == "duplicate",
                "is_updated": res.action == "updated",
                "is_cancelled": res.action == "cancelled",
                "changed_fields": list(res.changed_fields),
                "notifications_created": res.notifications_created,
                "event_id": res.event_id,
                "event": ev_row,
                "inbox_message": inbox_msg_dict,
                "content_hash": client_hash or raw_item.content_hash,
                "error": res.error,
            }
        )

    if hashes_to_record:
        record_seen_email_hashes(hashes_to_record, store_path=seen_hashes_path)

    return {
        "processed": len(formatted_results),
        "created": summary.created,
        "updated": summary.updated,
        "cancelled": summary.cancelled,
        "duplicates": summary.duplicates,
        "ignored": summary.prefilter_rejected + summary.ignored_not_event,
        "skipped_seen": summary.skipped_seen,
        "errors": summary.errors,
        "results": formatted_results,
    }


def sync_gmail_via_access_token(
    access_token: str,
    *,
    client_id: str,
    config_path: Path = DEFAULT_FILTER_CONFIG_PATH,
    pipeline: Optional[ExtractionPipeline] = None,
    seen_hashes_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH,
    http_get: Optional[Callable[..., Any]] = None,
    max_results: Optional[int] = None,
    inbox_log_path: Optional[Path] = None,
    log_to_inbox: Optional[bool] = None,
) -> Dict[str, Any]:
    """Fetch Gmail messages via user OAuth token, filter in-memory, and ingest unseen DRL events."""
    if str(EMAIL_INGESTION_DIR) not in sys.path:
        sys.path.insert(0, str(EMAIL_INGESTION_DIR))

    from gmail.gmail import build_gmail_query, get_body, get_image_attachment_ids, get_media_urls  # noqa: E402
    from privacy_filter import (  # noqa: E402
        append_qr_links_to_text,
        decode_qr_from_bytes,
        format_for_server,
        has_registration_link,
        load_filter_config,
        passes_privacy_and_keyword_gate,
    )

    cfg = load_filter_config(str(config_path))
    query = build_gmail_query(
        allowed_senders=cfg.get("allowed_senders", []),
        keywords=cfg.get("keywords", []),
        excluded_keywords=cfg.get("excluded_keywords", []),
        newer_than_days=cfg.get("newer_than_days", 14),
    )
    limit = int(max_results if max_results is not None else cfg.get("max_results", 20))
    getter = http_get or requests.get
    headers = {"Authorization": f"Bearer {access_token}"}

    list_resp = getter(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
        headers=headers,
        params={"q": query, "maxResults": limit},
        timeout=20,
    )
    list_resp.raise_for_status()
    message_refs = list_resp.json().get("messages") or []

    verified_payloads: List[Dict[str, Any]] = []
    for ref in message_refs:
        msg_id = str(ref.get("id") or "").strip()
        if not msg_id:
            continue
        msg_resp = getter(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}",
            headers=headers,
            params={"format": "full"},
            timeout=20,
        )
        msg_resp.raise_for_status()
        msg = msg_resp.json()
        payload = msg.get("payload") or {}
        hdrs = {str(h.get("name") or "").lower(): str(h.get("value") or "") for h in (payload.get("headers") or [])}
        sender = hdrs.get("from", "")
        subject = hdrs.get("subject", "")
        date_str = hdrs.get("date", "")
        body_text = get_body(payload) or str(msg.get("snippet") or "")

        passed, _, matched_kw = passes_privacy_and_keyword_gate(
            from_addr=sender,
            subject=subject,
            body_text=body_text,
            config=cfg,
        )
        if not passed:
            continue

        att_ids = get_image_attachment_ids(payload)
        if att_ids and not has_registration_link(body_text):
            qr_links: List[str] = []
            for att_id in att_ids[:3]:
                try:
                    att_resp = getter(
                        f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}/attachments/{att_id}",
                        headers=headers,
                        timeout=20,
                    )
                    if getattr(att_resp, "ok", False):
                        raw_b64 = att_resp.json().get("data")
                        if raw_b64:
                            img_bytes = base64.urlsafe_b64decode(raw_b64)
                            link = decode_qr_from_bytes(img_bytes)
                            if link and link not in qr_links:
                                qr_links.append(link)
                except Exception:
                    continue
            if qr_links:
                body_text = append_qr_links_to_text(body_text, qr_links)

        verified = format_for_server(
            source="gmail",
            msg_id=msg_id,
            from_str=sender,
            subject=subject,
            date_str=date_str,
            body_text=body_text,
            matched_keywords=matched_kw,
            media_urls=get_media_urls(payload),
        )
        verified_payloads.append(
            {
                "client_id": client_id,
                "message_id": verified["message_id"],
                "content_hash": verified["content_hash"],
                "source": "gmail",
                "subject": verified["subject"],
                "sender": verified["from"],
                "received_at": verified["date"],
                "content": verified["text"],
                "media_urls": verified["media_urls"],
            }
        )

    known_hashes: set[str] = set()
    if verified_payloads:
        chk = check_known_email_hashes(
            [p["content_hash"] for p in verified_payloads],
            store_path=seen_hashes_path,
        )
        known_hashes = set(chk.get("known") or [])

    unseen = [p for p in verified_payloads if p["content_hash"] not in known_hashes]
    batch_res = ingest_email_batch_to_drl(
        unseen,
        caller_client_id=client_id,
        pipeline=pipeline,
        seen_hashes_path=seen_hashes_path,
        inbox_log_path=inbox_log_path,
        log_to_inbox=log_to_inbox,
    )
    return {
        "fetched": len(message_refs),
        "verified": len(verified_payloads),
        "unseen": len(unseen),
        **batch_res,
    }


def _collapse_outlook_sender_domains(allowed_senders: Sequence[str]) -> List[str]:
    """Collapse subdomains/addresses into minimal root domains for Graph $search KQL."""
    raw = [str(s or "").strip().lower() for s in (allowed_senders or []) if str(s or "").strip()]
    domains = sorted({s.split("@", 1)[1] if "@" in s else s for s in raw}, key=len)
    roots: List[str] = []
    for d in domains:
        if not any(d == r or d.endswith("." + r) for r in roots):
            roots.append(d)
    return roots


def _build_outlook_graph_query(allowed_senders: Sequence[str], newer_than_days: int = 14) -> str:
    """Build Microsoft Graph $search KQL with sender roots + received>=cutoff."""
    clauses: List[str] = []
    roots = _collapse_outlook_sender_domains(allowed_senders)
    if roots:
        if len(roots) == 1:
            clauses.append(f"from:{roots[0]}")
        else:
            sender_terms = " OR ".join(f"from:{r}" for r in roots[:5])
            clauses.append(f"({sender_terms})")

    if newer_than_days and int(newer_than_days) > 0:
        cutoff_date = (datetime.now(timezone.utc) - timedelta(days=int(newer_than_days))).strftime("%Y-%m-%d")
        clauses.append(f"received>={cutoff_date}")

    if not clauses:
        return ""
    return f'"{" AND ".join(clauses)}"'


def sync_outlook_via_access_token(
    access_token: str,
    *,
    client_id: str,
    config_path: Path = DEFAULT_FILTER_CONFIG_PATH,
    pipeline: Optional[ExtractionPipeline] = None,
    seen_hashes_path: Path = DEFAULT_EMAIL_SEEN_HASHES_PATH,
    http_get: Optional[Callable[..., Any]] = None,
    max_results: Optional[int] = None,
    inbox_log_path: Optional[Path] = None,
    log_to_inbox: Optional[bool] = None,
) -> Dict[str, Any]:
    """Fetch Outlook Graph messages with an OAuth access token, filter in-memory, and ingest unseen DRL events."""
    if str(EMAIL_INGESTION_DIR) not in sys.path:
        sys.path.insert(0, str(EMAIL_INGESTION_DIR))

    from privacy_filter import (  # noqa: E402
        append_qr_links_to_text,
        decode_qr_from_bytes,
        extract_html_media_urls,
        format_for_server,
        has_registration_link,
        load_filter_config,
        passes_privacy_and_keyword_gate,
        strip_html,
    )

    cfg = load_filter_config(str(config_path))
    query = _build_outlook_graph_query(
        allowed_senders=cfg.get("allowed_senders", []),
        newer_than_days=cfg.get("newer_than_days", 14),
    )
    limit = int(max_results if max_results is not None else cfg.get("max_results", 20))
    effective_top = min(max(limit, 50), 100)
    getter = http_get or requests.get
    headers = {
        "Authorization": f"Bearer {access_token}",
        "ConsistencyLevel": "eventual",
    }
    params: Dict[str, Any] = {
        "$top": effective_top,
        "$select": "id,subject,from,receivedDateTime,bodyPreview,body,hasAttachments",
    }
    if query:
        params["$search"] = query

    list_resp = getter(
        "https://graph.microsoft.com/v1.0/me/messages",
        headers=headers,
        params=params,
        timeout=30,
    )
    if getattr(list_resp, "status_code", None) == 400 and query and " AND " in query:
        inner = query.strip('"')
        date_clauses = [p.strip() for p in inner.split(" AND ") if p.strip().startswith("received>=")]
        if date_clauses:
            params["$search"] = f'"{date_clauses[0]}"'
        else:
            params.pop("$search", None)
        list_resp = getter(
            "https://graph.microsoft.com/v1.0/me/messages",
            headers=headers,
            params=params,
            timeout=30,
        )
    list_resp.raise_for_status()
    messages = list_resp.json().get("value") or []

    verified_payloads: List[Dict[str, Any]] = []
    for msg in messages:
        msg_id = str(msg.get("id") or "").strip()
        sender_info = (msg.get("from") or {}).get("emailAddress") or {}
        sender_addr = str(sender_info.get("address") or "").strip()
        sender_name = str(sender_info.get("name") or "").strip()
        sender = f"{sender_name} <{sender_addr}>" if sender_name else sender_addr

        subject = str(msg.get("subject") or "")
        date_str = str(msg.get("receivedDateTime") or "")
        body_obj = msg.get("body") or {}
        raw_content = str(body_obj.get("content") or msg.get("bodyPreview") or "")
        is_html = str(body_obj.get("contentType") or "").lower() == "html"
        body_text = strip_html(raw_content) if is_html else raw_content
        media_urls = extract_html_media_urls(raw_content) if is_html else []
        has_img_att = bool(msg.get("hasAttachments")) or ("cid:" in raw_content.lower())

        passed, _, matched_kw = passes_privacy_and_keyword_gate(
            from_addr=sender,
            subject=subject,
            body_text=body_text,
            config=cfg,
        )
        if not passed:
            continue

        if msg_id and has_img_att and not has_registration_link(body_text):
            try:
                att_resp = getter(
                    f"https://graph.microsoft.com/v1.0/me/messages/{msg_id}/attachments",
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=30,
                )
                if getattr(att_resp, "ok", False):
                    qr_links: List[str] = []
                    for att in (att_resp.json().get("value") or []):
                        if att.get("@odata.type") != "#microsoft.graph.fileAttachment":
                            continue
                        ctype = str(att.get("contentType") or "").lower()
                        name = str(att.get("name") or "").lower()
                        b64 = att.get("contentBytes")
                        if not b64 or not (ctype.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".webp"))):
                            continue
                        try:
                            raw_bytes = base64.urlsafe_b64decode(b64) if "-" in b64 or "_" in b64 else base64.b64decode(b64)
                            if raw_bytes and len(raw_bytes) <= 10 * 1024 * 1024:
                                link = decode_qr_from_bytes(raw_bytes)
                                if link and link not in qr_links:
                                    qr_links.append(link)
                                    if len(qr_links) >= 3:
                                        break
                        except Exception:
                            continue
                    if qr_links:
                        body_text = append_qr_links_to_text(body_text, qr_links)
            except Exception:
                pass

        verified = format_for_server(
            source="outlook",
            msg_id=msg_id,
            from_str=sender,
            subject=subject,
            date_str=date_str,
            body_text=body_text,
            matched_keywords=matched_kw,
            media_urls=media_urls,
        )
        verified_payloads.append(
            {
                "client_id": client_id,
                "message_id": verified["message_id"],
                "content_hash": verified["content_hash"],
                "source": "outlook",
                "subject": verified["subject"],
                "sender": verified["from"],
                "received_at": verified["date"],
                "content": verified["text"],
                "media_urls": verified["media_urls"],
            }
        )

    known_hashes: set[str] = set()
    if verified_payloads:
        chk = check_known_email_hashes(
            [p["content_hash"] for p in verified_payloads],
            store_path=seen_hashes_path,
        )
        known_hashes = set(chk.get("known") or [])

    unseen = [p for p in verified_payloads if p["content_hash"] not in known_hashes]
    batch_res = ingest_email_batch_to_drl(
        unseen,
        caller_client_id=client_id,
        pipeline=pipeline,
        seen_hashes_path=seen_hashes_path,
        inbox_log_path=inbox_log_path,
        log_to_inbox=log_to_inbox,
    )
    return {
        "fetched": len(messages),
        "verified": len(verified_payloads),
        "unseen": len(unseen),
        **batch_res,
    }
