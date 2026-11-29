"""Server-side email inbox service backed by `ExtractionPipeline` and `drl_database.db`.

Pure-Python service layer (zero FastAPI / SQLAlchemy dependencies) providing:
  - Constant-time `X-Ingest-Token` verification (`verify_ingest_token`)
  - Remote filter config distribution (`get_public_filter_config`, stripping local secrets)
  - Hash-first deduplication store (`check_known_email_hashes`, `record_seen_email_hashes`)
  - Single-batch email extraction into `drl_database.db` (`ingest_email_batch_to_drl`)
"""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .contracts import RawIngestionItem
from .pipeline import ExtractionPipeline, get_extraction_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_FILTER_CONFIG_PATH = PROJECT_ROOT / "email_ingestion" / "filter_config.json"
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
) -> Dict[str, Any]:
    """Run one batched `ExtractionPipeline.extract_items()` pass on submitted emails into `drl_database.db`."""
    active_pipeline = pipeline if pipeline is not None else get_extraction_pipeline()

    raw_items: List[RawIngestionItem] = []
    submitted_hashes: List[Optional[str]] = []

    for entry in emails or []:
        content = str(entry.get("content") or "").strip()
        if not content:
            continue

        effective_client = (
            caller_client_id
            or str(entry.get("client_id") or "anonymous").strip()
            or "anonymous"
        )
        sender = str(entry.get("sender") or "").strip() or effective_client
        client_hash = str(entry.get("content_hash") or "").strip() or None
        msg_id = str(entry.get("message_id") or "").strip() or client_hash or None
        media = list(entry.get("media_urls") or entry.get("images_url") or [])

        raw_item = RawIngestionItem.from_email(
            content=content,
            subject=str(entry.get("subject") or ""),
            sender=sender,
            message_id=msg_id,
            received_at=entry.get("received_at"),
            images_url=media,
        )
        raw_items.append(raw_item)
        submitted_hashes.append(client_hash)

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

    for raw_item, client_hash, res in zip(raw_items, submitted_hashes, summary.results):
        ev_row: Optional[Dict[str, Any]] = None
        if res.event_id is not None:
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
