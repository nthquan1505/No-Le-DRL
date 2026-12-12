"""Tests for the public Landing Page routes and `GET /api/public/landing-summary` API."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
import pytest

from database import DRLDatabaseManager
from src.backend import page_controller as page_ctrl
from src.frontend import VIEW_DIR as REAL_VIEW_DIR
from src.model import User

ALLOWED_EVENT_KEYS = {
    "event_id",
    "title",
    "category",
    "category_group",
    "min_credit",
    "semester",
    "is_online",
    "location",
    "event_start_datetime",
    "reg_end_datetime",
    "source_type",
    "source_label",
}

ALLOWED_STATS_KEYS = {
    "total_events",
    "total_fanpages",
    "rubric_groups",
    "rubric_items",
}

FORBIDDEN_PUBLIC_KEYS = {
    "sources",
    "post_url",
    "registration_url",
    "images_url",
    "description",
    "coordinate",
    "email",
    "password",
    "user_id",
    "username",
    "access_token_enc",
    "refresh_token_enc",
    "tokens",
    "users",
}


class LandingPageRoutesAndSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_landing_test_"))
        self.db_path = self.tmp_dir / "test_landing.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.initialize_schema()

        self.fake_view_dir = self.tmp_dir / "views"
        self.fake_view_dir.mkdir(parents=True, exist_ok=True)
        (self.fake_view_dir / "landing.html").write_text(
            "<!doctype html><html><body><h1>LANDING_VIEW_MARKER</h1></body></html>",
            encoding="utf-8",
        )
        (self.fake_view_dir / "login.html").write_text(
            "<!doctype html><html><body><h1>LOGIN_VIEW_MARKER</h1></body></html>",
            encoding="utf-8",
        )
        (self.fake_view_dir / "landing.css").write_text(
            "body { background: #FFF9F5; }\n",
            encoding="utf-8",
        )
        (self.fake_view_dir / "landing.js").write_text(
            "console.log('landing ready');\n",
            encoding="utf-8",
        )

        self.active_user = User(user_id="U_LANDING", username="sv_landing", school_id=1)
        self.app = FastAPI()
        self.app.include_router(page_ctrl.router)

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _fake_render_view(self, template_name: str, status_code: int = 200) -> HTMLResponse:
        target = self.fake_view_dir / template_name
        return HTMLResponse(content=target.read_text(encoding="utf-8"), status_code=status_code)

    def _insert_event(
        self,
        title: str,
        *,
        sources: str = "facebook (doanhoihcmus) | organizer: Đoàn - Hội HCMUS",
        category: object = "3",
        min_credit: int | None = 5,
        semester: str | None = "HK1, 26-27",
        is_online: bool = False,
        is_cancelled: bool = False,
        location: str | None = "Hội trường I, cơ sở 227 Nguyễn Văn Cừ",
        event_start_datetime: str | None = "2026-12-20T08:30:00+07:00",
        reg_end_datetime: str | None = "2026-12-18T23:59:00+07:00",
        post_url: str | None = "https://facebook.com/private/post/999",
        registration_url: str | None = "https://forms.gle/secret-token-xyz",
        description: str | None = "SECRET_DESC_TOKEN",
        coordinate: str | None = "10.7626,106.6822",
    ) -> int:
        eid = self.db.insert_record(
            "events",
            {
                "title": title,
                "description": description,
                "category": category,
                "min_credit": min_credit,
                "semester": semester,
                "is_online": is_online,
                "is_cancelled": is_cancelled,
                "location": location,
                "coordinate": coordinate,
                "event_start_datetime": event_start_datetime,
                "reg_end_datetime": reg_end_datetime,
                "sources": sources,
                "post_url": post_url,
                "registration_url": registration_url,
            },
            raise_on_error=True,
        )
        assert eid is not None
        return int(eid)

    def test_root_unauthenticated_renders_landing_page(self) -> None:
        with TestClient(self.app) as client:
            with (
                patch.object(page_ctrl, "is_admin_authenticated", return_value=False),
                patch.object(page_ctrl, "get_current_user_optional", return_value=None),
                patch.object(page_ctrl, "render_view", side_effect=self._fake_render_view) as mocked_render,
            ):
                res = client.get("/", follow_redirects=False)
                self.assertEqual(res.status_code, 200)
                self.assertIn("LANDING_VIEW_MARKER", res.text)
                self.assertNotIn("LOGIN_VIEW_MARKER", res.text)
                mocked_render.assert_called_once_with("landing.html")

    def test_root_redirects_authenticated_student_and_admin(self) -> None:
        with TestClient(self.app) as client:
            with (
                patch.object(page_ctrl, "is_admin_authenticated", return_value=False),
                patch.object(page_ctrl, "get_current_user_optional", return_value=self.active_user),
            ):
                res_student = client.get("/", follow_redirects=False)
                self.assertEqual(res_student.status_code, 302)
                self.assertEqual(res_student.headers["location"], "/client")

            with (
                patch.object(page_ctrl, "is_admin_authenticated", return_value=True),
                patch.object(page_ctrl, "get_current_user_optional", return_value=None),
            ):
                res_admin = client.get("/", follow_redirects=False)
                self.assertEqual(res_admin.status_code, 302)
                self.assertEqual(res_admin.headers["location"], "/admin")

            with (
                patch.object(page_ctrl, "is_admin_authenticated", return_value=True),
                patch.object(page_ctrl, "get_current_user_optional", return_value=self.active_user),
            ):
                res_both = client.get("/", follow_redirects=False)
                self.assertEqual(res_both.status_code, 302)
                self.assertEqual(res_both.headers["location"], "/admin")

    def test_landing_route_renders_unconditionally_even_when_logged_in(self) -> None:
        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "render_view", side_effect=self._fake_render_view):
                for is_admin, user_obj in (
                    (False, None),
                    (False, self.active_user),
                    (True, None),
                ):
                    with (
                        patch.object(page_ctrl, "is_admin_authenticated", return_value=is_admin),
                        patch.object(page_ctrl, "get_current_user_optional", return_value=user_obj),
                    ):
                        res = client.get("/landing", follow_redirects=False)
                        self.assertEqual(res.status_code, 200)
                        self.assertIn("LANDING_VIEW_MARKER", res.text)

    def test_login_signin_and_register_routes_unchanged(self) -> None:
        with TestClient(self.app) as client:
            for path in ("/login", "/signin", "/register"):
                res = client.get(path, follow_redirects=False)
                self.assertEqual(res.status_code, 200, msg=f"{path} should return 200")
                self.assertIn("text/html", res.headers.get("content-type", ""))
                self.assertIn("Đăng nhập", res.text)

    def test_landing_static_routes_serve_assets_and_return_404_when_missing(self) -> None:
        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "VIEW_DIR", self.fake_view_dir):
                res_css = client.get("/landing.css")
                self.assertEqual(res_css.status_code, 200)
                self.assertIn("text/css", res_css.headers.get("content-type", ""))
                self.assertIn("#FFF9F5", res_css.text)

                res_js = client.get("/landing.js")
                self.assertEqual(res_js.status_code, 200)
                self.assertIn("javascript", res_js.headers.get("content-type", ""))
                self.assertIn("landing ready", res_js.text)

            empty_view_dir = self.tmp_dir / "empty_views"
            empty_view_dir.mkdir(parents=True, exist_ok=True)
            with patch.object(page_ctrl, "VIEW_DIR", empty_view_dir):
                res_css_404 = client.get("/landing.css")
                self.assertEqual(res_css_404.status_code, 404)
                res_js_404 = client.get("/landing.js")
                self.assertEqual(res_js_404.status_code, 404)

    def test_landing_summary_schema_mixed_sources_and_pii_safety(self) -> None:
        # Insert private user + OAuth token records that must NEVER appear in public summary.
        self.db.insert_record(
            "users",
            {
                "user_id": "U_SECRET",
                "username": "sv_secret_name",
                "password": "SECRET_PW_HASH_VALUE",
                "email": "sv_secret@student.hcmus.edu.vn",
            },
            raise_on_error=True,
        )
        self.db.insert_record(
            "google_oauth_tokens",
            {
                "user_id": "U_SECRET",
                "access_token_enc": "SECRET_OAUTH_ACCESS_TOKEN",
                "refresh_token_enc": "SECRET_OAUTH_REFRESH_TOKEN",
                "expires_at": 9999999999.0,
                "scopes": "calendar.events",
                "updated_at": "2026-12-12T00:00:00+07:00",
            },
            raise_on_error=True,
        )

        # Insert fanpages
        self.db.insert_record(
            "fanpages",
            {"fanpage_name": "Đoàn - Hội HCMUS", "facebook_url": "https://facebook.com/doanhoihcmus"},
            raise_on_error=True,
        )
        self.db.insert_record(
            "fanpages",
            {"fanpage_name": "CLB Học thuật FIT", "facebook_url": "https://facebook.com/fithcmus"},
            raise_on_error=True,
        )

        # Older email events (inserted BEFORE 6+ newer Facebook events) to verify balanced selection
        self._insert_event(
            "Hội thảo Học thuật AI từ Email FIT",
            sources="email (Đoàn Khoa CNTT <doankhoa@fit.hcmus.edu.vn>) | organizer: FIT.HCMUS",
            category="1.6",
            min_credit=5,
            is_online=True,
            location="",
        )
        self._insert_event(
            "Thông báo Học bổng & Seminar từ CTSV",
            sources="email (ctsv@hcmus.edu.vn) | organizer: Phòng CTSV",
            category="1",
            min_credit=4,
            semester="",
            event_start_datetime="2026-11-12T08:00:00+07:00",
        )

        # Newer Facebook events (more than 6)
        for idx in range(7):
            self._insert_event(
                f"Hoạt động Fanpage #{idx + 1}",
                sources=f"facebook (page_{idx}) | organizer: CLB #{idx}",
                category="3" if idx % 2 == 0 else "C4",
                min_credit=5 + idx,
                is_online=(idx % 3 == 0),
            )

        # Cancelled event & blank-title event (must be excluded from sample_events; cancelled excluded from stats)
        self._insert_event(
            "Sự kiện đã hủy không được xuất hiện",
            is_cancelled=True,
        )
        self._insert_event(
            "   ",
            is_cancelled=False,
        )

        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", return_value=self.db):
                res = client.get("/api/public/landing-summary")

        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(set(data.keys()), {"stats", "sample_events"})

        stats = data["stats"]
        self.assertEqual(set(stats.keys()), ALLOWED_STATS_KEYS)
        # 2 email + 7 facebook + 1 blank-title active = 10 non-cancelled events
        self.assertEqual(stats["total_events"], 10)
        self.assertEqual(stats["total_fanpages"], 2)
        self.assertEqual(stats["rubric_groups"], 5)
        self.assertEqual(stats["rubric_items"], 51)

        samples = data["sample_events"]
        self.assertEqual(len(samples), 6)

        source_types = set()
        for item in samples:
            self.assertEqual(set(item.keys()), ALLOWED_EVENT_KEYS)
            self.assertFalse(set(item.keys()) & FORBIDDEN_PUBLIC_KEYS)
            self.assertIsInstance(item["event_id"], int)
            self.assertIsInstance(item["title"], str)
            self.assertTrue(item["title"].strip())
            self.assertNotIn("đã hủy", item["title"].lower())
            self.assertIsInstance(item["category"], str)
            self.assertIn(item["category_group"], {"", "C1", "C2", "C3", "C4", "C5"})
            self.assertIsInstance(item["min_credit"], int)
            self.assertGreaterEqual(item["min_credit"], 0)
            self.assertIsInstance(item["semester"], str)
            self.assertIsInstance(item["is_online"], bool)
            self.assertIsInstance(item["location"], str)
            self.assertIsInstance(item["event_start_datetime"], str)
            self.assertIsInstance(item["reg_end_datetime"], str)
            self.assertIn(item["source_type"], {"facebook", "email"})
            if item["source_type"] == "facebook":
                self.assertEqual(item["source_label"], "Fanpage Facebook")
            else:
                self.assertEqual(item["source_label"], "Thông báo Email")
            source_types.add(item["source_type"])

        # Both channels must be represented so frontend filter tabs work with real data
        self.assertEqual(source_types, {"facebook", "email"})

        # Verify PII & private URLs never leak anywhere in the serialized JSON payload
        raw_json = json.dumps(data, ensure_ascii=False)
        for sensitive in (
            "sv_secret@student.hcmus.edu.vn",
            "sv_secret_name",
            "SECRET_PW_HASH_VALUE",
            "SECRET_OAUTH_ACCESS_TOKEN",
            "SECRET_OAUTH_REFRESH_TOKEN",
            "doankhoa@fit.hcmus.edu.vn",
            "ctsv@hcmus.edu.vn",
            "https://facebook.com/private/post/999",
            "https://forms.gle/secret-token-xyz",
            "SECRET_DESC_TOKEN",
            "10.7626,106.6822",
        ):
            self.assertNotIn(sensitive, raw_json, msg=f"Sensitive value leaked: {sensitive}")

    def test_landing_summary_empty_db_returns_zero_defaults(self) -> None:
        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", return_value=self.db):
                res = client.get("/api/public/landing-summary")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json(),
            {
                "stats": {
                    "total_events": 0,
                    "total_fanpages": 0,
                    "rubric_groups": 5,
                    "rubric_items": 51,
                },
                "sample_events": [],
            },
        )

    def test_landing_summary_db_error_returns_safe_fallback_never_500(self) -> None:
        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", side_effect=RuntimeError("db offline")):
                res = client.get("/api/public/landing-summary")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json(),
            {
                "stats": {
                    "total_events": 0,
                    "total_fanpages": 0,
                    "rubric_groups": 5,
                    "rubric_items": 51,
                },
                "sample_events": [],
            },
        )

    def test_landing_summary_symmetric_many_email_and_older_facebook(self) -> None:
        # Insert 1 older Facebook event followed by 26 newer Email events
        self._insert_event(
            "Hoạt động Fanpage cũ hơn",
            sources="facebook (doanhoihcmus)",
            category="2",
            min_credit=3,
        )
        for idx in range(26):
            self._insert_event(
                f"Thông báo Email #{idx + 1}",
                sources=f"email (ctsv_{idx}@hcmus.edu.vn)",
                category="1",
                min_credit=5,
            )

        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", return_value=self.db):
                res = client.get("/api/public/landing-summary")

        self.assertEqual(res.status_code, 200)
        samples = res.json()["sample_events"]
        self.assertEqual(len(samples), 6)
        self.assertEqual({ev["source_type"] for ev in samples}, {"facebook", "email"})

    def test_landing_summary_unclassified_and_nullable_fields_safe_defaults(self) -> None:
        self._insert_event(
            "Sự kiện chưa phân loại",
            sources="",
            category=None,
            min_credit=None,
            semester=None,
            is_online=True,
            location=None,
            event_start_datetime=None,
            reg_end_datetime=None,
        )

        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", return_value=self.db):
                res = client.get("/api/public/landing-summary")

        self.assertEqual(res.status_code, 200)
        samples = res.json()["sample_events"]
        self.assertEqual(len(samples), 1)
        ev = samples[0]
        self.assertEqual(ev["category"], "")
        self.assertEqual(ev["category_group"], "")
        self.assertEqual(ev["min_credit"], 0)
        self.assertEqual(ev["semester"], "")
        self.assertTrue(ev["is_online"])
        self.assertEqual(ev["location"], "Trực tuyến (Online)")
        self.assertEqual(ev["event_start_datetime"], "")
        self.assertEqual(ev["reg_end_datetime"], "")
        self.assertEqual(ev["source_type"], "facebook")
        self.assertEqual(ev["source_label"], "Fanpage Facebook")

    def test_real_landing_assets_served_when_present(self) -> None:
        missing = [
            name
            for name in ("landing.html", "landing.css", "landing.js")
            if not (REAL_VIEW_DIR / name).is_file()
        ]
        if missing:
            pytest.skip(f"Awaiting @frontend assets: {', '.join(missing)}")

        with TestClient(self.app) as client:
            with (
                patch.object(page_ctrl, "is_admin_authenticated", return_value=False),
                patch.object(page_ctrl, "get_current_user_optional", return_value=None),
            ):
                res_root = client.get("/", follow_redirects=False)
                self.assertEqual(res_root.status_code, 200)
                self.assertIn("text/html", res_root.headers.get("content-type", ""))

            res_preview = client.get("/landing", follow_redirects=False)
            self.assertEqual(res_preview.status_code, 200)
            self.assertIn("text/html", res_preview.headers.get("content-type", ""))

            res_css = client.get("/landing.css")
            self.assertEqual(res_css.status_code, 200)
            self.assertIn("text/css", res_css.headers.get("content-type", ""))

            res_js = client.get("/landing.js")
            self.assertEqual(res_js.status_code, 200)
            self.assertIn("javascript", res_js.headers.get("content-type", ""))

    def test_landing_summary_supports_limit_up_to_20(self) -> None:
        for idx in range(25):
            self._insert_event(
                f"Hoạt động công khai #{idx + 1}",
                sources="email (ctsv@hcmus.edu.vn)" if idx % 5 == 0 else f"facebook (page_{idx})",
                category="1" if idx % 2 == 0 else "3",
                min_credit=5,
            )

        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_drl_db", return_value=self.db):
                res = client.get("/api/public/landing-summary?limit=20")
                self.assertEqual(res.status_code, 200)
                samples = res.json()["sample_events"]
                self.assertEqual(len(samples), 20)

                res_over = client.get("/api/public/landing-summary?limit=50")
                self.assertEqual(res_over.status_code, 422)


if __name__ == "__main__":
    unittest.main()
