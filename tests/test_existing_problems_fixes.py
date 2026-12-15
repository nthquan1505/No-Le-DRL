"""Verification tests for the 12 fixes from `docs/existing_problems.md`."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from database.drl_db_manager import DRLDatabaseManager
import server as fastapi_server
from src.model.session_model import USER_SESSION_COOKIE, create_session_token
from src.notification.dispatcher import dispatch_notification_email_sync


class TestExistingProblemsFixes(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_fixes_test_"))
        self.db = DRLDatabaseManager(db_path=self.tmp_dir / "test_fixes.db")
        self._old_admin = os.environ.get("ADMIN_TOKEN")
        os.environ["ADMIN_TOKEN"] = "test_admin_secret"

        self.db.insert_record(
            "users",
            {
                "user_id": "u_test",
                "username": "student_test",
                "email": "student@example.com",
                "password": "oauth-only",
                "start_year": 2025,
            },
            raise_on_error=True,
        )
        self.user_cookie = create_session_token(
            {"role": "user", "user_id": "u_test", "username": "student_test", "sid": "s1"}
        )
        self.client = TestClient(fastapi_server.app)
        self.client.cookies.set(USER_SESSION_COOKIE, self.user_cookie)

    def tearDown(self) -> None:
        if self._old_admin is None:
            os.environ.pop("ADMIN_TOKEN", None)
        else:
            os.environ["ADMIN_TOKEN"] = self._old_admin
        DRLDatabaseManager.reset_instance()

    def test_01_discover_hides_past_events_even_with_semester_filter(self) -> None:
        past_id = self.db.insert_record(
            "events",
            {
                "title": "Past Event",
                "semester": "HK1, 26-27",
                "event_start_datetime": "2026-10-01T08:00:00+07:00",
                "event_end_datetime": "2026-10-01T10:00:00+07:00",
                "category": "1",
                "min_credit": 4,
            },
            raise_on_error=True,
        )
        future_id = self.db.insert_record(
            "events",
            {
                "title": "Future Event",
                "semester": "HK1, 26-27",
                "event_start_datetime": "2026-12-20T08:00:00+07:00",
                "event_end_datetime": "2026-12-20T10:00:00+07:00",
                "category": "1",
                "min_credit": 4,
            },
            raise_on_error=True,
        )

        class _DummyRec:
            def run_recommendation(self, req, calendar_token=None):
                return {"ranked_events": [], "selected_events": []}

        with patch("src.backend.client_controller.get_prototype_service", return_value=_DummyRec()):
            res = self.client.post(
                "/api/client/discover",
                json={"semester": "HK1, 26-27", "reference_now": "2026-12-09T12:00:00+07:00"},
            )
            self.assertEqual(res.status_code, 200)
            ids = {int(e["event_id"]) for e in res.json()["events"]}
            self.assertIn(int(future_id), ids)
            self.assertNotIn(int(past_id), ids)

    def test_02_fanpage_follow_and_filter(self) -> None:
        fp1 = self.db.insert_record(
            "fanpages",
            {"fanpage_name": "Đoàn Hội CNTT", "facebook_url": "https://www.facebook.com/DoanHoiCNTT"},
            raise_on_error=True,
        )
        fp2 = self.db.insert_record(
            "fanpages",
            {"fanpage_name": "CLB Vật Lý", "facebook_url": "https://www.facebook.com/CLBVatLy"},
            raise_on_error=True,
        )
        e1 = self.db.insert_record(
            "events",
            {
                "title": "CNTT Hackathon",
                "sources": "DoanHoiCNTT",
                "event_start_datetime": "2027-01-10T08:00:00+07:00",
                "event_end_datetime": "2027-01-10T17:00:00+07:00",
            },
            raise_on_error=True,
        )
        e2 = self.db.insert_record(
            "events",
            {
                "title": "Vật Lý Seminar",
                "sources": "CLBVatLy",
                "event_start_datetime": "2027-01-11T08:00:00+07:00",
                "event_end_datetime": "2027-01-11T17:00:00+07:00",
            },
            raise_on_error=True,
        )

        f_res = self.client.post(f"/api/client/fanpages/{fp1}/follow")
        self.assertEqual(f_res.status_code, 200)
        self.assertTrue(f_res.json()["is_followed"])

        list_res = self.client.get("/api/client/fanpages")
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.json()["followed_ids"], [int(fp1)])

        class _DummyRec:
            def run_recommendation(self, req, calendar_token=None):
                return {"ranked_events": [], "selected_events": []}

        with patch("src.backend.client_controller.get_prototype_service", return_value=_DummyRec()):
            disc = self.client.post(
                "/api/client/discover",
                json={"followed_only": True, "reference_now": "2026-12-09T12:00:00+07:00"},
            )
            self.assertEqual(disc.status_code, 200)
            ids = {int(e["event_id"]) for e in disc.json()["events"]}
            self.assertEqual(ids, {int(e1)})

        u_res = self.client.delete(f"/api/client/fanpages/{fp1}/follow")
        self.assertEqual(u_res.status_code, 200)
        self.assertFalse(u_res.json()["is_followed"])
        self.assertIsNotNone(fp2)
        self.assertIsNotNone(e2)

    def test_05_tour_complete_endpoint(self) -> None:
        res = self.client.post("/api/client/tour/complete")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["has_completed_tour"])
        row = self.db.fetch_one("SELECT has_completed_tour FROM users WHERE user_id = ?;", ("u_test",), table="users")
        self.assertTrue(bool(row["has_completed_tour"]))

    def test_06_smtp_dispatcher_idempotent(self) -> None:
        nid_blocked = self.db.insert_record(
            "notifications",
            {
                "user_id": "u_test",
                "type": "reminder_attend",
                "content": "Sự kiện sắp diễn ra!",
                "is_read": False,
                "created_at": "2026-12-09T12:00:00+07:00",
            },
            raise_on_error=True,
        )
        nid_allowed = self.db.insert_record(
            "notifications",
            {
                "user_id": "u_test",
                "type": "update",
                "content": "Cập nhật thời gian sự kiện!",
                "is_read": False,
                "created_at": "2026-12-09T12:00:00+07:00",
            },
            raise_on_error=True,
        )
        mock_smtp_inst = MagicMock()
        with patch.dict(
            os.environ,
            {"SMTP_USER": "bot@gmail.com", "SMTP_PASS": "abcd1234abcd1234", "APP_BASE_URL": "https://demo.ngrok.dev"},
        ), patch("src.notification.dispatcher.smtplib.SMTP") as mock_smtp:
            mock_smtp.return_value.__enter__.return_value = mock_smtp_inst
            # Disallowed reminder type never dispatches SMTP email
            self.assertFalse(
                dispatch_notification_email_sync(int(nid_blocked), "u_test", "reminder_attend", "Hello", db=self.db)
            )
            # Allowed type dispatches once and is idempotent on repeat
            sent1 = dispatch_notification_email_sync(int(nid_allowed), "u_test", "update", "Hello", db=self.db)
            sent2 = dispatch_notification_email_sync(int(nid_allowed), "u_test", "update", "Hello", db=self.db)
            self.assertTrue(sent1)
            self.assertFalse(sent2)  # Idempotent: already recorded as sent
            self.assertEqual(mock_smtp_inst.sendmail.call_count, 1)

    def test_09_10_11_admin_moderation_scrape_status_and_rubric_criteria(self) -> None:
        headers = {"X-Admin-Token": "test_admin_secret"}
        # #10 scrape-status
        s_res = self.client.get("/api/admin/scrape-status", headers=headers)
        self.assertEqual(s_res.status_code, 200)
        self.assertIn("percent", s_res.json())

        # #11 rubric-criteria
        r_res = self.client.get("/api/admin/rubric-criteria", headers=headers)
        self.assertEqual(r_res.status_code, 200)
        groups = r_res.json()["groups"]
        self.assertEqual(len(groups), 5)
        self.assertTrue(any(len(g["items"]) > 0 for g in groups))

        # #9 pending moderation
        pend_id = self.db.insert_record(
            "events",
            {
                "title": "Email Event Chờ Duyệt",
                "moderation_status": "pending",
                "event_start_datetime": "2027-02-01T08:00:00+07:00",
                "event_end_datetime": "2027-02-01T11:00:00+07:00",
            },
            raise_on_error=True,
        )
        p_res = self.client.get("/api/admin/inbox/pending", headers=headers)
        self.assertEqual(p_res.status_code, 200)
        self.assertEqual([int(e["event_id"]) for e in p_res.json()["events"]], [int(pend_id)])

        # Hidden from student discover while pending
        class _DummyRec:
            def run_recommendation(self, req, calendar_token=None):
                return {"ranked_events": [], "selected_events": []}

        with patch("src.backend.client_controller.get_prototype_service", return_value=_DummyRec()):
            d1 = self.client.post("/api/client/discover", json={"reference_now": "2026-12-09T12:00:00+07:00"})
            self.assertNotIn(int(pend_id), {int(e["event_id"]) for e in d1.json()["events"]})

            # Approve
            m_res = self.client.post(
                f"/api/admin/events/{pend_id}/moderate",
                json={"action": "approve"},
                headers=headers,
            )
            self.assertEqual(m_res.status_code, 200)
            self.assertEqual(m_res.json()["moderation_status"], "approved")

            d2 = self.client.post("/api/client/discover", json={"reference_now": "2026-12-09T12:00:00+07:00"})
            self.assertIn(int(pend_id), {int(e["event_id"]) for e in d2.json()["events"]})

    def test_12_strict_completion_requires_in_progress_and_after_end_time(self) -> None:
        future_ev = self.db.insert_record(
            "events",
            {
                "title": "Future Event",
                "event_start_datetime": "2027-03-01T08:00:00+07:00",
                "event_end_datetime": "2027-03-01T12:00:00+07:00",
                "category": "1",
                "min_credit": 5,
            },
            raise_on_error=True,
        )
        past_ev = self.db.insert_record(
            "events",
            {
                "title": "Ended Event",
                "event_start_datetime": "2026-10-01T08:00:00+07:00",
                "event_end_datetime": "2026-10-01T12:00:00+07:00",
                "category": "1",
                "min_credit": 5,
            },
            raise_on_error=True,
        )

        with patch("src.backend.client_controller._record_client_behavior_safe"):
            # Cannot create directly as done
            r1 = self.client.post("/api/client/subscriptions", json={"event_id": int(past_ev), "status": "done"})
            self.assertEqual(r1.status_code, 400)

            # Cannot jump interested -> done
            self.client.post("/api/client/subscriptions", json={"event_id": int(past_ev), "status": "interested"})
            r2 = self.client.patch(f"/api/client/subscriptions/{past_ev}", json={"status": "done"})
            self.assertEqual(r2.status_code, 400)

            # Cannot complete future event even if in_progress
            self.client.post("/api/client/subscriptions", json={"event_id": int(future_ev), "status": "registered"})
            self.db.update_records(
                "event_subscription",
                {"status": "in_progress"},
                {"user_id": "u_test", "event_id": int(future_ev)},
            )
            r3 = self.client.patch(f"/api/client/subscriptions/{future_ev}", json={"status": "done"})
            self.assertEqual(r3.status_code, 400)

            # Can complete ended event when in_progress
            self.db.update_records(
                "event_subscription",
                {"status": "in_progress"},
                {"user_id": "u_test", "event_id": int(past_ev)},
            )
            r4 = self.client.patch(f"/api/client/subscriptions/{past_ev}", json={"status": "done"})
            self.assertEqual(r4.status_code, 200)
        sub = self.db.fetch_one(
            "SELECT status, credit FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u_test", int(past_ev)),
            table="event_subscription",
        )
        self.assertEqual(sub["status"], "done")
        self.assertGreater(int(sub["credit"] or 0), 0)

    def test_ext_ignores_historical_context_years_and_uses_labeled_schedule_lines(self) -> None:
        from datetime import datetime
        from src.extraction.contracts import RawIngestionItem, UTC7
        from src.extraction.heuristics import sanitize_and_enrich_draft

        item = RawIngestionItem(
            source_id="fb_anniv_1",
            source_type="facebook",
            source_name="DoanHoiHCMUS",
            published_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC7),
            subject="Lễ Kỷ niệm 36 năm (1990-2026)",
            content=(
                "Chào mừng Lễ Kỷ niệm 36 năm thành lập Khoa (15/10/1990 - 15/10/2026)!\n"
                "Mời các bạn sinh viên đăng ký tham gia chương trình giao lưu và hội thảo.\n"
                "Ngày bắt đầu: 08h00 ngày 20/12/2026\n"
                "Ngày kết thúc: 17h00 ngày 22/12/2026\n"
                "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ\n"
                "Link đăng ký: https://forms.gle/anniv2026"
            ),
        )
        # Simulate LLM mistakenly extracting 1990 from the anniversary context
        raw_llm = {
            "classification": "new_or_active_event",
            "title": "Lễ Kỷ niệm 36 năm thành lập Khoa",
            "description": "Chương trình giao lưu và hội thảo kỷ niệm 36 năm thành lập Khoa.",
            "event_start_datetime": "1990-10-15T00:00:00+07:00",
            "event_end_datetime": None,
            "location": "Hội trường I",
        }
        draft = sanitize_and_enrich_draft(raw_llm, item, method="llm")
        self.assertEqual(draft.event_start_datetime, "2026-12-20T08:00:00+07:00")
        self.assertEqual(draft.event_end_datetime, "2026-12-22T17:00:00+07:00")

    def test_07_resource_optimizations_sw_media_proxy_and_pagination(self) -> None:
        # 1. Service Worker served at root scope
        sw_res = self.client.get("/sw.js")
        self.assertEqual(sw_res.status_code, 200)
        self.assertEqual(sw_res.headers.get("service-worker-allowed"), "/")

        # 2. Media proxy rejects private/localhost SSRF URLs
        bad_proxy = self.client.get("/api/media/proxy", params={"url": "http://127.0.0.1:8000/secret.png"})
        self.assertEqual(bad_proxy.status_code, 400)

        # 3. Discover pagination
        for i in range(3):
            self.db.insert_record(
                "events",
                {
                    "title": f"Paginated Event {i}",
                    "event_start_datetime": f"2027-04-0{i + 1}T08:00:00+07:00",
                    "event_end_datetime": f"2027-04-0{i + 1}T11:00:00+07:00",
                },
                raise_on_error=True,
            )

        class _DummyRec:
            def run_recommendation(self, req, calendar_token=None):
                return {"ranked_events": [], "selected_events": []}

        with patch("src.backend.client_controller.get_prototype_service", return_value=_DummyRec()):
            p1 = self.client.post(
                "/api/client/discover",
                json={"page": 1, "page_size": 2, "reference_now": "2026-12-09T12:00:00+07:00"},
            )
            self.assertEqual(p1.status_code, 200)
            body = p1.json()
            self.assertEqual(body["count"], 2)
            self.assertEqual(body["total_count"], 3)
            self.assertTrue(body["has_more"])


if __name__ == "__main__":
    unittest.main()
