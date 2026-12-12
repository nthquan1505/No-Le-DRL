"""MVC Controller layer: FastAPI routers and runtime orchestration."""
from .admin_controller import router as admin_router
from .auth_controller import router as auth_router
from .client_controller import router as client_router
from .event_controller import router as event_router
from .event_controller import ws_router
from .inbox_controller import router as inbox_router
from .microsoft_web import router as microsoft_router
from .outlook_web import router as outlook_router
from .page_controller import router as page_router
from .recommendation_controller import (
    PROTOTYPE_DIR,
    PrototypeService,
    SharedLazyEmbedder,
    get_prototype_service,
    get_shared_embedder,
    reset_prototype_service,
    router as recommendation_router,
)
from .runtime import (
    ConnectionManager,
    RuntimeSettings,
    connect_server_pipeline_signals,
    manager,
    process_single_post_url,
    runtime_settings,
    scheduled_scrape_task,
    scheduler,
    sync_pending_classification_and_credits,
    sync_settings_from_server_module,
    trigger_background_scrape,
    trigger_github_actions_crawl,
    trigger_unified_scrape,
)

__all__ = [
    "ConnectionManager",
    "PROTOTYPE_DIR",
    "PrototypeService",
    "RuntimeSettings",
    "SharedLazyEmbedder",
    "admin_router",
    "auth_router",
    "client_router",
    "connect_server_pipeline_signals",
    "event_router",
    "get_prototype_service",
    "get_shared_embedder",
    "inbox_router",
    "manager",
    "microsoft_router",
    "outlook_router",
    "page_router",
    "process_single_post_url",
    "recommendation_router",
    "reset_prototype_service",
    "runtime_settings",
    "scheduled_scrape_task",
    "scheduler",
    "sync_pending_classification_and_credits",
    "sync_settings_from_server_module",
    "trigger_background_scrape",
    "trigger_github_actions_crawl",
    "trigger_unified_scrape",
    "ws_router",
]
