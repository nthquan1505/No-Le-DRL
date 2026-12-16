"""FastAPI MVC Web Server entrypoint (`src.model`, `src.frontend`, `src.backend`)."""
import asyncio
from contextlib import asynccontextmanager
import os
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from config import (
    DEFAULT_SCRAPE_HOURS,
    DEFAULT_SCRAPE_MINUTE,
    SCRAPE_MISFIRE_GRACE_SECONDS,
)
from events import sync_all_event_folders
from scheduler import build_daily_cron_trigger
from src.backend import (
    SharedLazyEmbedder,
    admin_router,
    auth_router,
    client_router,
    connect_server_pipeline_signals,
    event_router,
    inbox_router,
    manager,
    outlook_router,
    page_router,
    process_single_post_url,
    recommendation_router,
    scheduled_scrape_task,
    scheduler,
    sync_pending_classification_and_credits,
    sync_settings_from_server_module,
    trigger_background_scrape,
    trigger_unified_scrape,
    ws_router,
)
from src.backend.recommendation_controller import get_prototype_service, reset_prototype_service
from src.model import init_db

# Runtime schedule globals (configurable via `main.py serve`)
SERVER_INTERVAL_SECONDS: Optional[int] = None
SERVER_SCRAPE_HOURS: str = DEFAULT_SCRAPE_HOURS
SERVER_SCRAPE_MINUTE: int = DEFAULT_SCRAPE_MINUTE
SERVER_AUTO_SCRAPE: bool = True
SERVER_LEGACY_LOGIN: bool = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = init_db()
    unsubscribe_signals = connect_server_pipeline_signals(db=db, embedder=SharedLazyEmbedder())
    prewarm_task: Optional[asyncio.Task[Any]] = None
    semester_end_task: Optional[asyncio.Task[Any]] = None
    try:
        await asyncio.to_thread(sync_pending_classification_and_credits, db)
        await asyncio.to_thread(sync_all_event_folders)

        async def _prewarm_prototype_service() -> None:
            try:
                await asyncio.to_thread(get_prototype_service)
            except Exception as exc:
                print(f"[server] Warning: PrototypeService pre-warm failed: {exc}")

        prewarm_task = asyncio.create_task(_prewarm_prototype_service())
        cfg = sync_settings_from_server_module()
        if cfg.auto_scrape:
            if cfg.interval_seconds is not None:
                scheduler.add_job(
                    scheduled_scrape_task,
                    trigger="interval",
                    seconds=cfg.interval_seconds,
                    id="server_scheduled_scrape",
                    max_instances=1,
                    coalesce=True,
                    misfire_grace_time=SCRAPE_MISFIRE_GRACE_SECONDS,
                )
            else:
                scheduler.add_job(
                    scheduled_scrape_task,
                    trigger=build_daily_cron_trigger(hours_str=cfg.scrape_hours, minute=cfg.scrape_minute),
                    id="server_scheduled_scrape",
                    max_instances=1,
                    coalesce=True,
                    misfire_grace_time=SCRAPE_MISFIRE_GRACE_SECONDS,
                )
            scheduler.start()
        else:
            scheduler.start()

        async def _server_notification_sweep() -> None:
            from src.notification.dispatcher import run_periodic_notification_sweep
            try:
                await asyncio.to_thread(run_periodic_notification_sweep)
            except Exception as exc:
                print(f"[server] Warning: notification sweep failed: {exc}")

        scheduler.add_job(
            _server_notification_sweep,
            trigger="interval",
            minutes=15,
            id="server_notification_sweep",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )

        async def _server_semester_end_check() -> None:
            from src.progress_tracking import run_semester_end_notification_check
            try:
                await asyncio.to_thread(run_semester_end_notification_check)
            except Exception as exc:
                print(f"[server] Warning: semester-end notification check failed: {exc}")

        from apscheduler.triggers.cron import CronTrigger
        from database.drl_db_manager import UTC7_TIMEZONE

        scheduler.add_job(
            _server_semester_end_check,
            trigger=CronTrigger(hour=8, minute=0, timezone=UTC7_TIMEZONE),
            id="server_semester_end_check",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        if not os.getenv("PYTEST_CURRENT_TEST"):
            semester_end_task = asyncio.create_task(_server_semester_end_check())
        yield
    finally:
        for bg_task in (prewarm_task, semester_end_task):
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
                try:
                    await bg_task
                except (asyncio.CancelledError, Exception):
                    pass
        if scheduler.running:
            scheduler.shutdown(wait=False)
        reset_prototype_service()
        unsubscribe_signals()


app = FastAPI(
    title="No-Le-DRL Unified Server (ING · EXT · CLF · SCH · CRD · RCM)",
    description=(
        "Unified single-port FastAPI + WebSocket server hosting User/Admin portals, "
        "scheduled fanpage & email ingestion, 2-stage kNN classification, credit estimation, "
        "schedule fit, and personalized MMR recommendations."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def static_cache_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path or ""
    if (
        path.startswith("/assets/")
        or path.endswith(".css")
        or path.endswith(".js")
        or path.endswith(".png")
        or path.endswith(".webp")
        or path.endswith(".svg")
        or path.endswith(".woff2")
    ) and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "public, max-age=604800"
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Ensure API and dashboard endpoints always return valid JSON on unexpected errors."""
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal server error: {exc}"},
    )


from src.backend.google_web import router as google_router
from src.backend.microsoft_web import router as microsoft_router
app.include_router(google_router)
app.include_router(microsoft_router)
app.include_router(outlook_router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(inbox_router)
app.include_router(client_router)
app.include_router(recommendation_router)
app.include_router(event_router)
app.include_router(ws_router)
app.include_router(page_router)

__all__ = [
    "SERVER_AUTO_SCRAPE",
    "SERVER_LEGACY_LOGIN",
    "SERVER_INTERVAL_SECONDS",
    "SERVER_SCRAPE_HOURS",
    "SERVER_SCRAPE_MINUTE",
    "app",
    "manager",
    "process_single_post_url",
    "scheduled_scrape_task",
    "scheduler",
    "trigger_background_scrape",
    "trigger_unified_scrape",
]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
