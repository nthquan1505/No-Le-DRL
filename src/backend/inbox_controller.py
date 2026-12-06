"""Client & automated email inbox ingestion controller (`/api/inbox/*`, `/api/events/ingest-email`)."""

import asyncio
from typing import Any, Dict, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query

from events import sync_all_event_folders
from src.backend.runtime import manager
from src.model import (
    BatchEmailIngestRequest,
    EmailIngestRequest,
    InboxHashCheckRequest,
    require_inbox_caller,
)
from src.extraction.inbox_service import (
    check_known_email_hashes,
    get_public_filter_config,
    ingest_email_batch_to_drl,
)

router = APIRouter(tags=["inbox"])


async def broadcast_inbox_batch_outcome(batch_result: Dict[str, Any]) -> None:
    mutated = (
        int(batch_result.get("created") or 0)
        + int(batch_result.get("updated") or 0)
        + int(batch_result.get("cancelled") or 0)
    )
    if mutated > 0:
        await asyncio.to_thread(sync_all_event_folders)
    if int(batch_result.get("processed") or 0) > 0 or mutated > 0:
        await manager.broadcast_to_all({"event": "inbox_updated", "refresh_tree": True})
    for res in batch_result.get("results") or []:
        if (res.get("is_updated") or res.get("is_cancelled")) and res.get("event"):
            await manager.broadcast_event_updated(res["event"], res.get("changed_fields"))


_broadcast_batch_outcome = broadcast_inbox_batch_outcome


@router.get("/api/inbox/filter-config")
def api_get_inbox_filter_config(
    client_version: Optional[int] = Query(None, ge=0, description="Client filter_config.json version"),
    caller: Dict[str, Any] = Depends(require_inbox_caller),
):
    """Serve non-secret email privacy/keyword rules (with optional version short-circuit)."""
    _ = caller
    try:
        return get_public_filter_config(client_version=client_version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/inbox/check")
def api_check_seen_email_hashes(
    body: InboxHashCheckRequest,
    caller: Dict[str, Any] = Depends(require_inbox_caller),
):
    """Pre-flight hash check so already-processed email bodies never leave the student's machine."""
    _ = caller
    return check_known_email_hashes(body.hashes)


@router.post("/api/inbox/batch")
async def api_ingest_email_batch(
    body: BatchEmailIngestRequest,
    caller: Dict[str, Any] = Depends(require_inbox_caller),
):
    """Batch email ingestion into `drl_database.db` via a single batched `ExtractionPipeline` run."""
    payloads = [item.model_dump() for item in body.emails if item.content and item.content.strip()]
    try:
        result = await asyncio.to_thread(
            ingest_email_batch_to_drl,
            payloads,
            caller_client_id=caller.get("client_id"),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Inbox batch extraction failed: {exc}") from exc

    await _broadcast_batch_outcome(result)
    return result


@router.post("/api/inbox")
@router.post("/api/events/ingest-email")
async def api_ingest_email(
    body: Union[BatchEmailIngestRequest, EmailIngestRequest],
    caller: Dict[str, Any] = Depends(require_inbox_caller),
):
    """Ingest a single email (or `{emails: [...]}` batch fallback payload) into `drl_database.db`."""
    if isinstance(body, BatchEmailIngestRequest):
        return await api_ingest_email_batch(body, caller=caller)

    if not body.content or not body.content.strip():
        raise HTTPException(status_code=400, detail="Email content must not be empty.")

    try:
        batch_result = await asyncio.to_thread(
            ingest_email_batch_to_drl,
            [body.model_dump()],
            caller_client_id=caller.get("client_id"),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Inbox extraction failed: {exc}") from exc

    await _broadcast_batch_outcome(batch_result)
    results = batch_result.get("results") or []
    return results[0] if results else batch_result
