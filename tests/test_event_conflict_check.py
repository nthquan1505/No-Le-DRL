"""Tests for `GET /api/client/events/{event_id}/conflict-check`."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import DRLDatabaseManager
from src.backend import calendar_service
from src.backend import client_controller as client_ctrl
from src.backend import google_web
from src.model import User, require_current_user


class EventConflictCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_conflict_test_"))
        self.db_path = self.tmp_dir / "test_conflict.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.initialize_schema()

        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "U1",
                "username": "sv_test",
                "school_id": 1,
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [0, 0, 0, 0, 0],
            },
            raise_on_error=True,
        )

        self.active_user = User(user_id="U1", username="sv_test", school_id=1)
        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _insert_event(self, title: str, start_iso: str, end_iso: str) -> int:
        return int(
            self.db.insert_record(
                "events",
                {
                    "title": title,
                    "event_start_datetime": start_iso,
                    "event_end_datetime": end_iso,
                    "moderation_status": "approved",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )

    def test_detects_google_calendar_and_registered_drl_conflicts(self) -> None:
        target_eid = self._insert_event(
            "Hội thảo AI",
            "2026-12-15T14:00:00+07:00",
            "2026-12-15T16:00:00+07:00",
        )
        existing_eid = self._insert_event(
            "Sinh hoạt CLB",
            "2026-12-15T15:00:00+07:00",
            "2026-12-15T17:00:00+07:00",
        )
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": "U1",
                "event_id": existing_eid,
                "role": "participant",
                "status": "registered",
            },
            raise_on_error=True,
        )

        fake_gcal = {
            "calendars": [{"id": "primary", "summary": "Lịch chính", "editable": True}],
            "events": [
                {
                    "id": "g1",
                    "calendar_id": "primary",
                    "calendar_summary": "Lịch chính",
                    "summary": "Học môn Nhập môn AI",
                    "start": "2026-12-15T13:30:00+07:00",
                    "end": "2026-12-15T15:00:00+07:00",
                    "all_day": False,
                    "transparency": "opaque",
                    "location": "F102",
                },
                {
                    "id": "g_free",
                    "calendar_id": "primary",
                    "calendar_summary": "Lịch chính",
                    "summary": "Ghi chú rảnh",
                    "start": "2026-12-15T14:00:00+07:00",
                    "end": "2026-12-15T15:00:00+07:00",
                    "all_day": False,
                    "transparency": "transparent",
                    "location": "",
                },
            ],
        }

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db), patch.object(
            google_web, "credential", return_value={"access_token": "tok"}
        ), patch.object(calendar_service, "list_events_for_range", return_value=fake_gcal):
            client = TestClient(self.app)
            resp = client.get(f"/api/client/events/{target_eid}/conflict-check")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["has_conflict"])
        self.assertTrue(body["google_calendar_checked"])
        sources = {c["source"] for c in body["conflicts"]}
        titles = {c["title"] for c in body["conflicts"]}
        self.assertEqual(sources, {"google_calendar", "drl_subscription"})
        self.assertEqual(titles, {"Học môn Nhập môn AI", "Sinh hoạt CLB"})

    def test_no_conflict_when_disjoint(self) -> None:
        target_eid = self._insert_event(
            "Workshop Python",
            "2026-12-16T09:00:00+07:00",
            "2026-12-16T11:00:00+07:00",
        )
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db), patch.object(
            google_web, "credential", return_value=None
        ):
            client = TestClient(self.app)
            resp = client.get(f"/api/client/events/{target_eid}/conflict-check")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertFalse(body["has_conflict"])
        self.assertEqual(body["conflicts"], [])

    def test_subscribe_registered_adds_event_to_google_calendar(self) -> None:
        eid = self._insert_event(
            "Ngày hội Việc làm",
            "2026-12-18T08:00:00+07:00",
            "2026-12-18T11:30:00+07:00",
        )
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db), patch.object(
            google_web, "credential", return_value={"access_token": "tok"}
        ), patch.object(
            calendar_service, "create_calendar_event", return_value={"id": "g_ev_1"}
        ) as mock_create:
            client = TestClient(self.app)
            resp = client.post("/api/client/subscriptions", json={"event_id": eid})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["subscription_status"], "registered")
        self.assertTrue(body["google_calendar_added"])
        mock_create.assert_called_once()
        args, kwargs = mock_create.call_args
        self.assertEqual(args[0], "tok")
        self.assertEqual(args[1]["summary"], "Ngày hội Việc làm")
        self.assertEqual(kwargs.get("calendar_id"), "primary")

    def test_patch_interested_to_registered_adds_to_google_calendar(self) -> None:
        eid = self._insert_event(
            "Cuộc thi Hackathon",
            "2026-12-19T09:00:00+07:00",
            "2026-12-19T17:00:00+07:00",
        )
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": "U1",
                "event_id": eid,
                "role": "participant",
                "status": "interested",
            },
            raise_on_error=True,
        )
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db), patch.object(
            google_web, "credential", return_value={"access_token": "tok"}
        ), patch.object(
            calendar_service, "create_calendar_event", return_value={"id": "g_ev_2"}
        ) as mock_create:
            client = TestClient(self.app)
            resp = client.patch(f"/api/client/subscriptions/{eid}", json={"status": "registered"})

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["google_calendar_added"])
        mock_create.assert_called_once()

    def test_subscribe_interested_does_not_add_to_google_calendar(self) -> None:
        eid = self._insert_event(
            "Talkshow Khởi nghiệp",
            "2026-12-20T14:00:00+07:00",
            "2026-12-20T16:00:00+07:00",
        )
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db), patch.object(
            google_web, "credential", return_value={"access_token": "tok"}
        ), patch.object(calendar_service, "create_calendar_event") as mock_create:
            client = TestClient(self.app)
            resp = client.post(
                "/api/client/subscriptions",
                json={"event_id": eid, "status": "interested"},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["subscription_status"], "interested")
        self.assertFalse(resp.json()["google_calendar_added"])
        mock_create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
