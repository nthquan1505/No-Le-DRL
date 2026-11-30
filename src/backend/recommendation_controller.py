"""Unified Classification, Schedule (`SCH`), Credit (`CRD`), & Recommendation (`RCM`) Controller.

Merges the standalone `app.py` (`PrototypeService`) into the single FastAPI server (`server.py` :8000):
- Shares ONE `intfloat/multilingual-e5-small` (`384d` L2) embedder in RAM across server `[CLF]` and client `[RCM]`.
- Works seamlessly against either `DRL_DATABASE_URL` (PostgreSQL) or local `drl_database.db` (SQLite).
- Exposes session-authenticated `/api/client/*` endpoints for `client.html` (preserving browser-local `.ics`/Calendar privacy).
- Exposes `/prototype` and `/api/classify`, `/api/dual-branch/*`, `/api/recommendation/*` on the same port (`:8000`).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from events import ingest_email_message
from src.backend.runtime import manager
from src.model import (
    EmailIngestRequest,
    User,
    get_current_user_optional,
    require_current_user,
)
from src.prototype_service import (
    BENCHMARK_RUNS_DIR,
    CLASSIFICATION_CONFIG_PATH,
    PROTOTYPE_DIR,
    PrototypeService,
    SharedLazyEmbedder,
    get_shared_embedder,
)
from src.recommendation import PlannerValidationError
from src.signals import SIGNAL_EXTRACTION_COMPLETED

_SERVICE_LOCK = threading.Lock()
_SHARED_PROTOTYPE_SERVICE: Optional[PrototypeService] = None


def get_prototype_service() -> PrototypeService:
    """Thread-safe lazy singleton returning the unified `PrototypeService`."""
    global _SHARED_PROTOTYPE_SERVICE
    if _SHARED_PROTOTYPE_SERVICE is not None:
        return _SHARED_PROTOTYPE_SERVICE
    with _SERVICE_LOCK:
        if _SHARED_PROTOTYPE_SERVICE is None:
            _SHARED_PROTOTYPE_SERVICE = PrototypeService()
    return _SHARED_PROTOTYPE_SERVICE


def reset_prototype_service() -> None:
    """Reset cached `PrototypeService` singleton (used by isolated database unit tests)."""
    global _SHARED_PROTOTYPE_SERVICE
    with _SERVICE_LOCK:
        if _SHARED_PROTOTYPE_SERVICE is not None:
            _SHARED_PROTOTYPE_SERVICE.close()
        _SHARED_PROTOTYPE_SERVICE = None


# =========================================================================
# FastAPI Router (Client `U` Session Routes + Prototype Inspector Routes)
# =========================================================================

router = APIRouter(tags=["recommendation-and-client"])


def _serve_prototype_asset(filename: str, media_type: str) -> FileResponse:
    target = PROTOTYPE_DIR / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Prototype asset not found: {filename}")
    return FileResponse(target, media_type=media_type)


@router.get("/prototype", include_in_schema=False)
@router.get("/prototype/", include_in_schema=False)
@router.get("/prototype/index.html", include_in_schema=False)
def serve_prototype_index():
    """Serve the 4-tab Classification, Scoring & MMR Inspector on the unified server."""
    return _serve_prototype_asset("index.html", "text/html; charset=utf-8")


@router.get("/styles.css", include_in_schema=False)
@router.get("/prototype/styles.css", include_in_schema=False)
def serve_prototype_css():
    return _serve_prototype_asset("styles.css", "text/css; charset=utf-8")


@router.get("/app.js", include_in_schema=False)
@router.get("/prototype/app.js", include_in_schema=False)
def serve_prototype_js():
    return _serve_prototype_asset("app.js", "application/javascript; charset=utf-8")


# --- Authenticated Student / Client (`U`) Endpoints (`/api/client/*`) ---


@router.get("/api/client/bootstrap")
async def api_client_bootstrap(user: User = Depends(require_current_user)):
    """Bootstrap recommendation & rubric metadata bound to the logged-in user (`rss_user_session`)."""
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_recommendation_bootstrap, preferred_user_id=user.user_id)


@router.post("/api/client/recommend")
async def api_client_recommend(
    request: Request,
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Run `SCH(U) -> CRD(U) -> RCM(U)` in-memory for the logged-in user (never persists `.ics`/calendar)."""
    req = dict(payload or {})
    req["use_db_user"] = True
    req["user_id"] = user.user_id
    req.pop("persona_id", None)
    if "mmr" not in req:
        req["mmr"] = {"enabled": True}
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        from src.backend.google_web import credential

        token = credential(request)
        if token is not None:
            return await asyncio.to_thread(svc.run_recommendation, req, calendar_token=token)
        return await asyncio.to_thread(svc.run_recommendation, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/client/mmr")
async def api_client_mmr(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Run dedicated `P7 MMR` selection bound to the logged-in user."""
    req = dict(payload or {})
    req["use_db_user"] = True
    req["user_id"] = user.user_id
    req.pop("persona_id", None)
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_mmr_selection, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/client/inbox")
async def api_client_forward_email(
    body: EmailIngestRequest,
    user: User = Depends(require_current_user),
):
    """Allow an authenticated student to forward an event-related email (`ING(S)` shallow dedup -> `EXT(S)`)."""
    if not body.content or not body.content.strip():
        raise HTTPException(status_code=400, detail="Email content must not be empty.")

    result = await asyncio.to_thread(
        ingest_email_message,
        content=body.content,
        subject=body.subject,
        client_id=user.username or user.user_id,
        message_id=body.message_id,
        sender=body.sender or user.email,
        received_at=body.received_at,
        media_urls=body.media_urls,
    )
    await manager.broadcast_to_all({"event": "inbox_updated", "result": result, "refresh_tree": True})
    if result.get("is_updated") and result.get("event"):
        await manager.broadcast_event_updated(result["event"], result.get("changes"))
    return result


# --- Unified Classification & Recommendation Endpoints (`/api/*`) ---


@router.get("/api/bootstrap")
async def api_prototype_bootstrap():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.bootstrap_payload)


@router.get("/api/dual-branch/events")
async def api_dual_branch_events():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_dual_branch_events)


@router.get("/api/recommendation/bootstrap")
async def api_recommendation_bootstrap(request: Request):
    user = get_current_user_optional(request)
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(
        svc.get_recommendation_bootstrap,
        preferred_user_id=user.user_id if user else None,
    )


@router.get("/api/recommendation/profile")
async def api_recommendation_profile(user_id: str = Query(default="")):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.get_recommendation_profile, user_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/api/classify")
async def api_inspect_classify(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.inspect_classify, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/dual-branch/run")
async def api_run_dual_branch(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_dual_branch_pipeline, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/dual-branch/run-db")
async def api_run_dual_branch_db(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_dual_branch_pipeline_from_db, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/signals/extraction-completed")
async def api_signal_extraction_completed(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    res = await asyncio.to_thread(
        svc.run_dual_branch_pipeline_from_db,
        {"write_back_db": True, "write_output_files": True},
    )
    return {"status": "ok", "signal_received": SIGNAL_EXTRACTION_COMPLETED, "result": res}


@router.post("/api/recommendation/run")
async def api_recommendation_run(request: Request, body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        from src.backend.google_web import credential

        user = get_current_user_optional(request)
        if (
            user
            and body.get("user_id") in (None, "", user.user_id)
            and body.get("persona_id") in (None, "", user.user_id)
        ):
            token = credential(request)
            if token is not None:
                req = {**body, "user_id": user.user_id, "use_db_user": True}
                return await asyncio.to_thread(svc.run_recommendation, req, calendar_token=token)
        return await asyncio.to_thread(svc.run_recommendation, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/recommendation/mmr")
async def api_recommendation_mmr(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_mmr_selection, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/recommendation/plan")
async def api_recommendation_plan(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_weekly_plan, body)
    except PlannerValidationError as exc:
        return JSONResponse(
            status_code=400,
            content={"error": str(exc), "violations": list(exc.violations)},
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/api/recommendation/behavior")
async def api_recommendation_behavior(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.record_recommendation_behavior, body)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/api/recommendation/profile/reset")
async def api_recommendation_profile_reset(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.reset_recommendation_profile, body)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.get("/api/benchmark/runs")
async def api_benchmark_runs():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.list_benchmark_runs)


@router.get("/api/benchmark/run")
async def api_benchmark_run_detail(run_id: Optional[str] = Query(default=None)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.get_benchmark_run_detail, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/scoring/rules")
async def api_scoring_rules():
    svc = await asyncio.to_thread(get_prototype_service)
    return await asyncio.to_thread(svc.get_scoring_rules_summary)


@router.post("/api/scoring/event")
async def api_score_event(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.score_event, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/scoring/complete")
async def api_complete_event_subscription(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.complete_event_subscription, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = [
    "BENCHMARK_RUNS_DIR",
    "CLASSIFICATION_CONFIG_PATH",
    "PROTOTYPE_DIR",
    "PrototypeService",
    "SharedLazyEmbedder",
    "get_prototype_service",
    "get_shared_embedder",
    "reset_prototype_service",
    "router",
]
