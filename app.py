"""Unified No-Le-DRL Web Server Launcher (`app.py` -> `server.py` on single port `:8000`).

All Classification (`CLF`), Schedule (`SCH`), Credit (`CRD`), Recommendation (`RCM` + `MMR`),
Ingestion (`ING`), Extraction (`EXT`), and Auth/Admin/Client MVC endpoints are now merged into
the single FastAPI application in `server.py`.

`PROTOTYPE_DIR` and `PrototypeService` remain re-exported here for backward compatibility.
"""

from __future__ import annotations

import argparse

import uvicorn

import server
from src.backend.recommendation_controller import (
    BENCHMARK_RUNS_DIR,
    CLASSIFICATION_CONFIG_PATH,
    PROTOTYPE_DIR,
    PrototypeService,
    get_prototype_service,
    get_shared_embedder,
    reset_prototype_service,
)

__all__ = [
    "BENCHMARK_RUNS_DIR",
    "CLASSIFICATION_CONFIG_PATH",
    "PROTOTYPE_DIR",
    "PrototypeService",
    "get_prototype_service",
    "get_shared_embedder",
    "main",
    "reset_prototype_service",
]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the unified No-Le-DRL FastAPI Server (ING + EXT + CLF + SCH + CRD + RCM)."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host address to bind (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Port number to bind (default: 8000).")
    parser.add_argument(
        "--no-scrape",
        action="store_true",
        help="Disable background scheduled Facebook scraping.",
    )
    args = parser.parse_args()

    server.SERVER_AUTO_SCRAPE = not args.no_scrape
    print(
        f"Starting Unified No-Le-DRL Server on http://{args.host}:{args.port}\n"
        f"  • Login / Portal      : http://{args.host}:{args.port}/\n"
        f"  • Student Dashboard   : http://{args.host}:{args.port}/client\n"
        f"  • Admin Console       : http://{args.host}:{args.port}/admin\n"
        f"  • 4-Tab Inspector     : http://{args.host}:{args.port}/prototype\n"
        f"  • Swagger API Docs    : http://{args.host}:{args.port}/docs"
    )
    uvicorn.run(
        server.app,
        host=args.host,
        port=args.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
