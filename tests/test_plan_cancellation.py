"""Tests for per-operation thread spawning and cancellation in `/api/client/plan`."""

from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.backend import recommendation_controller as rec_ctrl
from src.model import User, require_current_user


class WeeklyPlanCancellationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FastAPI()
        self.app.include_router(rec_ctrl.router)
        self.user = User(user_id="U_PLAN_1", username="planner_test", school_id=1)
        self.app.dependency_overrides[require_current_user] = lambda: self.user

    def test_plan_runs_in_new_thread_and_can_be_terminated_by_cancel(self) -> None:
        started = threading.Event()
        terminated = threading.Event()
        worker_threads: list[int] = []
        main_tid = threading.get_ident()

        def slow_run_weekly_plan(req, calendar_token=None):
            worker_threads.append(threading.get_ident())
            started.set()
            try:
                while True:
                    time.sleep(0.02)
            except rec_ctrl._PlannerCancelledError:
                terminated.set()
                raise

        fake_svc = Mock()
        fake_svc.run_weekly_plan.side_effect = slow_run_weekly_plan

        client = TestClient(self.app)
        plan_response_holder = {}

        def _do_post() -> None:
            plan_response_holder["resp"] = client.post(
                "/api/client/plan",
                json={"request_id": "plan_req_123", "planner": {"mode": "balanced"}},
            )

        with patch.object(rec_ctrl, "get_prototype_service", return_value=fake_svc):
            t = threading.Thread(target=_do_post, daemon=True)
            t.start()
            self.assertTrue(started.wait(timeout=3.0), "Worker thread did not start in time")
            self.assertEqual(len(worker_threads), 1)
            self.assertNotEqual(worker_threads[0], main_tid)

            cancel_resp = client.post(
                "/api/client/plan/cancel",
                json={"request_id": "plan_req_123"},
            )
            self.assertEqual(cancel_resp.status_code, 200)
            self.assertEqual(cancel_resp.json()["cancelled"], 1)

            t.join(timeout=3.0)
            self.assertFalse(t.is_alive(), "Request thread did not finish after cancel")

        self.assertTrue(terminated.is_set(), "Worker thread did not receive _PlannerCancelledError")
        resp = plan_response_holder["resp"]
        self.assertEqual(resp.status_code, 499)
        self.assertTrue(resp.json()["cancelled"])
        self.assertEqual(len(rec_ctrl._ACTIVE_PLAN_JOBS), 0)

    def test_plan_completes_and_cleans_up_job_registry(self) -> None:
        fake_svc = Mock()
        fake_svc.run_weekly_plan.return_value = {"ok": True, "planner_result": {"week_start": "2026-12-14"}}
        client = TestClient(self.app)

        with patch.object(rec_ctrl, "get_prototype_service", return_value=fake_svc):
            resp = client.post(
                "/api/client/plan",
                json={"request_id": "plan_req_ok", "planner": {"mode": "balanced"}},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(len(rec_ctrl._ACTIVE_PLAN_JOBS), 0)


if __name__ == "__main__":
    unittest.main()
