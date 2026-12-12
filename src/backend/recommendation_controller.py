"""Unified Classification, Schedule (`SCH`), Credit (`CRD`), & Recommendation (`RCM`) Controller.

Merges the standalone `app.py` (`PrototypeService`) into the single FastAPI server (`server.py` :8000):
- Shares ONE `intfloat/multilingual-e5-small` (`384d` L2) embedder in RAM across server `[CLF]` and client `[RCM]`.
- Works seamlessly against either `DRL_DATABASE_URL` (PostgreSQL) or local `drl_database.db` (SQLite).
- Exposes session-authenticated `/api/client/*` endpoints for `client.html` (preserving browser-local `.ics`/Calendar privacy).
- Exposes `/prototype` and `/api/classify`, `/api/dual-branch/*`, `/api/recommendation/*` on the same port (`:8000`).
"""

from __future__ import annotations

import asyncio
import ctypes
from datetime import datetime
from pathlib import Path
import threading
from typing import Any, Dict, Optional, Tuple
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from database.drl_db_manager import UTC7_TIMEZONE

from src.model import (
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


def invalidate_prototype_event_cache(event_id: Optional[int] = None) -> None:
    """Evict a deleted `event_id` from the live `PrototypeService` pool without forcing cold init."""
    with _SERVICE_LOCK:
        svc = _SHARED_PROTOTYPE_SERVICE
    if svc is None:
        return
    svc._pool_dirty = True
    if event_id is None:
        return
    keys = {str(int(event_id)), f"db_{int(event_id)}"}
    if hasattr(svc, "dual_batch_events") and isinstance(svc.dual_batch_events, list):
        svc.dual_batch_events = [
            r for r in svc.dual_batch_events if str(r.get("event_id") or "") not in keys
        ]
    if hasattr(svc, "dual_classification_by_event_id") and isinstance(
        svc.dual_classification_by_event_id, dict
    ):
        for k in (int(event_id), str(int(event_id)), f"db_{int(event_id)}"):
            svc.dual_classification_by_event_id.pop(k, None)
    if hasattr(svc, "rec_candidates") and isinstance(svc.rec_candidates, list):
        svc.rec_candidates = [
            c for c in svc.rec_candidates if str(getattr(c, "event_id", "") or "") not in keys
        ]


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


def _ensure_client_reference_now(req: Dict[str, Any]) -> None:
    """Default `reference_now` to current UTC+7 time for live client requests."""
    if not str(req.get("reference_now") or "").strip():
        req["reference_now"] = datetime.now(UTC7_TIMEZONE).isoformat()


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
    req["use_learned_profile"] = True
    req.pop("persona_id", None)
    _ensure_client_reference_now(req)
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
    req["use_learned_profile"] = True
    req.pop("persona_id", None)
    _ensure_client_reference_now(req)
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.run_mmr_selection, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class _PlannerCancelledError(BaseException):
    """Async exception injected into a weekly planner worker thread when cancelled."""


_ACTIVE_PLAN_JOBS_LOCK = threading.Lock()
_ACTIVE_PLAN_JOBS: Dict[Tuple[str, str], Dict[str, Any]] = {}


def _terminate_thread(thread: threading.Thread) -> bool:
    """Inject `_PlannerCancelledError` into `thread` if it is still alive."""
    tid = thread.ident
    if tid is None or not thread.is_alive():
        return False
    res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
        ctypes.c_ulong(tid),
        ctypes.py_object(_PlannerCancelledError),
    )
    if res > 1:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), None)
        return False
    return res == 1


def _cancel_plan_jobs(user_id: str, request_id: Optional[str] = None) -> int:
    """Signal and terminate active weekly planner thread(s) for `user_id`."""
    req_id = str(request_id or "").strip()
    targets = []
    with _ACTIVE_PLAN_JOBS_LOCK:
        for (uid, jid), entry in list(_ACTIVE_PLAN_JOBS.items()):
            if uid != user_id:
                continue
            if req_id and jid != req_id:
                continue
            targets.append(entry)
    cancelled = 0
    for entry in targets:
        entry["cancel_event"].set()
        if _terminate_thread(entry["thread"]):
            cancelled += 1
        elif entry["cancel_event"].is_set():
            cancelled += 1
    return cancelled


@router.post("/api/client/plan")
async def api_client_plan(
    request: Request,
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Run P7 Weekly Planner in a dedicated cancellable thread per operation."""
    req = dict(payload or {})
    request_id = str(req.pop("request_id", None) or "").strip() or uuid.uuid4().hex
    req["use_db_user"] = True
    req["user_id"] = user.user_id
    req["use_learned_profile"] = True
    req.pop("persona_id", None)
    _ensure_client_reference_now(req)
    svc = await asyncio.to_thread(get_prototype_service)
    calendar_token = None
    try:
        from src.backend.google_web import credential

        calendar_token = credential(request)
    except Exception:
        calendar_token = None

    done_event = threading.Event()
    cancel_event = threading.Event()
    outcome: Dict[str, Any] = {}

    def _worker() -> None:
        try:
            outcome["result"] = svc.run_weekly_plan(req, calendar_token=calendar_token)
        except _PlannerCancelledError:
            outcome["cancelled"] = True
        except BaseException as exc:  # noqa: BLE001
            outcome["error"] = exc
        finally:
            done_event.set()

    worker = threading.Thread(
        target=_worker,
        name=f"weekly-plan-{request_id[:8]}",
        daemon=True,
    )
    job_key = (user.user_id, request_id)
    with _ACTIVE_PLAN_JOBS_LOCK:
        _ACTIVE_PLAN_JOBS[job_key] = {
            "thread": worker,
            "cancel_event": cancel_event,
            "user_id": user.user_id,
            "request_id": request_id,
        }
    worker.start()

    try:
        while not done_event.is_set():
            if cancel_event.is_set() or await request.is_disconnected():
                cancel_event.set()
                _terminate_thread(worker)
                return JSONResponse(
                    status_code=499,
                    content={"cancelled": True, "error": "Đã hủy lập kế hoạch tuần."},
                )
            await asyncio.sleep(0.05)

        if cancel_event.is_set() or outcome.get("cancelled"):
            return JSONResponse(
                status_code=499,
                content={"cancelled": True, "error": "Đã hủy lập kế hoạch tuần."},
            )
        if "error" in outcome:
            raise outcome["error"]
        return outcome["result"]
    except PlannerValidationError as exc:
        return JSONResponse(
            status_code=400,
            content={"error": str(exc), "violations": list(exc.violations)},
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    finally:
        with _ACTIVE_PLAN_JOBS_LOCK:
            _ACTIVE_PLAN_JOBS.pop(job_key, None)


@router.post("/api/client/plan/cancel")
async def api_client_plan_cancel(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Terminate the active weekly planner thread(s) for the logged-in user."""
    raw_id = (payload or {}).get("request_id")
    cancelled = _cancel_plan_jobs(user.user_id, str(raw_id) if raw_id else None)
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/client/behavior")
async def api_client_behavior(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Record a P4 user interaction event bound to the logged-in user."""
    req = dict(payload or {})
    req["user_id"] = user.user_id
    req.setdefault("dedup", True)
    raw_eid = str(req.get("event_id") or "").strip()
    if raw_eid.isdigit():
        req["event_id"] = f"db_{raw_eid}"
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.record_recommendation_behavior, req)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/api/client/behavior/revert")
async def api_client_behavior_revert(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Revert P4 behavior(s) for `(user_id, event_id)` and recompute learned weights."""
    req = dict(payload or {})
    req["user_id"] = user.user_id
    raw_eid = str(req.get("event_id") or "").strip()
    if raw_eid.isdigit():
        req["event_id"] = f"db_{raw_eid}"
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.revert_recommendation_behavior, req)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.post("/api/client/profile/reset")
async def api_client_profile_reset(
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Reset learned P4 weights back to declared weights for the logged-in user."""
    req = dict(payload or {})
    req["user_id"] = user.user_id
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        if svc.profile_store.load_state(user.user_id) is None:
            await asyncio.to_thread(svc.sync_db_user_profile, user.user_id)
        return await asyncio.to_thread(svc.reset_recommendation_profile, req)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@router.get("/api/client/profile/learning")
async def api_client_profile_learning(user: User = Depends(require_current_user)):
    """Return persisted P4 learning summary for the logged-in user."""
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.get_recommendation_profile, user.user_id)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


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
async def api_recommendation_plan(request: Request, body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    req = dict(body or {})
    calendar_token = None
    try:
        from src.backend.google_web import credential

        user = get_current_user_optional(request)
        if (
            user
            and req.get("user_id") in (None, "", user.user_id)
            and req.get("persona_id") in (None, "", user.user_id)
        ):
            token = credential(request)
            if token is not None:
                calendar_token = token
                req["user_id"] = user.user_id
                req["use_db_user"] = True
    except Exception:
        calendar_token = None
    try:
        return await asyncio.to_thread(svc.run_weekly_plan, req, calendar_token=calendar_token)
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


@router.post("/api/recommendation/behavior/revert")
async def api_recommendation_behavior_revert(body: Dict[str, Any] = Body(default_factory=dict)):
    svc = await asyncio.to_thread(get_prototype_service)
    try:
        return await asyncio.to_thread(svc.revert_recommendation_behavior, body)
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
