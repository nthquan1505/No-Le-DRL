"""Unified No-Le-DRL Web Server Launcher (`app.py` -> `server.py` on single port `:8000`).

All Classification (`CLF`), Schedule (`SCH`), Credit (`CRD`), Recommendation (`RCM` + `MMR` + `Planner` + `Explain`),
Ingestion (`ING`), Extraction (`EXT`), and Auth/Admin/Client MVC endpoints are merged into
the single FastAPI application in `server.py`.

`PrototypeService` and `make_handler` remain exported here for backward compatibility and
lightweight stdlib HTTP testing without requiring `fastapi`/`uvicorn`.
"""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

from src.prototype_service import (
    BENCHMARK_RUNS_DIR,
    CLASSIFICATION_CONFIG_PATH,
    PROTOTYPE_DIR,
    PrototypeService,
    get_shared_embedder,
)
from src.recommendation import PlannerValidationError


def get_prototype_service() -> PrototypeService:
    """Delegate lazily to the unified FastAPI controller singleton."""
    from src.backend.recommendation_controller import get_prototype_service as _get_svc

    return _get_svc()


def reset_prototype_service() -> None:
    """Delegate lazily to reset the unified FastAPI controller singleton."""
    from src.backend.recommendation_controller import reset_prototype_service as _reset_svc

    _reset_svc()


def make_handler(service: PrototypeService):
    """Create stdlib HTTP request handler bound to a `PrototypeService` instance."""

    class PrototypeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            print(f"[server] {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

        def _send_json(self, data: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path, content_type: str) -> None:
            if not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/", "/index.html"):
                self._send_file(PROTOTYPE_DIR / "index.html", "text/html; charset=utf-8")
            elif path == "/styles.css":
                self._send_file(PROTOTYPE_DIR / "styles.css", "text/css; charset=utf-8")
            elif path == "/app.js":
                self._send_file(PROTOTYPE_DIR / "app.js", "application/javascript; charset=utf-8")
            elif path == "/api/bootstrap":
                self._send_json(service.bootstrap_payload())
            elif path == "/api/dual-branch/events":
                self._send_json(service.get_dual_branch_events())
            elif path == "/api/recommendation/bootstrap":
                self._send_json(service.get_recommendation_bootstrap())
            elif path == "/api/recommendation/profile":
                try:
                    qs = parse_qs(parsed.query)
                    uid = (qs.get("user_id") or [""])[0]
                    self._send_json(service.get_recommendation_profile(uid))
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            elif path == "/api/benchmark/runs":
                self._send_json(service.list_benchmark_runs())
            elif path == "/api/benchmark/run":
                try:
                    qs = parse_qs(parsed.query)
                    rid = (qs.get("run_id") or [None])[0]
                    self._send_json(service.get_benchmark_run_detail(rid))
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            elif path == "/api/scoring/rules":
                self._send_json(service.get_scoring_rules_summary())
            else:
                self.send_error(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
                if path == "/api/classify":
                    self._send_json(service.inspect_classify(body))
                elif path == "/api/dual-branch/run":
                    self._send_json(service.run_dual_branch_pipeline(body))
                elif path == "/api/dual-branch/run-db":
                    self._send_json(service.run_dual_branch_pipeline_from_db(body))
                elif path == "/api/recommendation/run":
                    self._send_json(service.run_recommendation(body))
                elif path == "/api/recommendation/mmr":
                    self._send_json(service.run_mmr_selection(body))
                elif path == "/api/recommendation/plan":
                    self._send_json(service.run_weekly_plan(body))
                elif path == "/api/recommendation/behavior":
                    self._send_json(service.record_recommendation_behavior(body))
                elif path == "/api/recommendation/profile/reset":
                    self._send_json(service.reset_recommendation_profile(body))
                elif path == "/api/scoring/event":
                    self._send_json(service.score_event(body))
                elif path == "/api/scoring/complete":
                    self._send_json(service.complete_event_subscription(body))
                else:
                    self.send_error(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")
            except PlannerValidationError as exc:
                self._send_json(
                    {"error": str(exc), "violations": list(exc.violations)},
                    status=HTTPStatus.BAD_REQUEST,
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return PrototypeHandler


def main() -> None:
    import uvicorn
    import server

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
        f"  • 6-Tab Inspector     : http://{args.host}:{args.port}/prototype\n"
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


__all__ = [
    "BENCHMARK_RUNS_DIR",
    "CLASSIFICATION_CONFIG_PATH",
    "PROTOTYPE_DIR",
    "PrototypeService",
    "get_prototype_service",
    "get_shared_embedder",
    "main",
    "make_handler",
    "reset_prototype_service",
]


if __name__ == "__main__":
    main()
