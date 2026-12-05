import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

from database.drl_db_manager import DRLDatabaseManager
from src.backend import calendar_service, google_token_store, google_web


class GoogleWebTests(unittest.TestCase):
    def setUp(self):
        DRLDatabaseManager.reset_instance()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_google_oauth.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.insert_record(
            "users",
            {
                "user_id": "u_test_1",
                "username": "Test Student",
                "password": "oauth-only",
                "start_year": 2025,
            },
            raise_on_error=True,
        )
        google_web.sessions.clear()
        google_web.session_scopes.clear()
        google_web.pending.clear()
        self._db_patch = patch.object(google_token_store, "get_drl_db", return_value=self.db)
        self._db_patch.start()

    def tearDown(self):
        self._db_patch.stop()
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self._tmpdir.cleanup()

    def test_redirect_and_reject_wrong_state(self):
        req = Mock(cookies={})
        req.url.scheme = "http"
        req.url_for.return_value = "http://127.0.0.1:54141/auth/google/callback"
        with patch.object(google_web, "config", return_value={"client_id": "demo"}):
            start = google_web.begin(req)
        params = parse_qs(urlsplit(start.headers["location"]).query)
        self.assertEqual(params["redirect_uri"], [req.url_for.return_value])
        self.assertIn("openid", params["scope"][0].split())
        self.assertEqual(params["include_granted_scopes"], ["true"])
        with self.assertRaises(HTTPException) as caught:
            google_web.google_callback(req, state="other", code="x")
        self.assertEqual(caught.exception.status_code, 400)

    def test_connect_requires_existing_session(self):
        with patch.object(google_web, "config", return_value={"client_id": "demo"}):
            with self.assertRaises(HTTPException) as caught:
                google_web.begin(Mock(cookies={}), connect=True)
        self.assertEqual(caught.exception.status_code, 401)

    def test_encrypted_token_roundtrip_and_preserves_refresh_token(self):
        saved1 = google_token_store.save_google_token(
            "u_test_1",
            access_token="access_1",
            expires_at=time.time() + 3600,
            refresh_token="refresh_secret_1",
            scopes=google_web.SCOPES,
            db=self.db,
        )
        self.assertEqual(saved1["refresh_token"], "refresh_secret_1")

        # Raw DB columns must be encrypted, not plaintext
        raw_row = self.db.fetch_one(
            "SELECT access_token_enc, refresh_token_enc FROM google_oauth_tokens WHERE user_id = ?;",
            ("u_test_1",),
            table="google_oauth_tokens",
        )
        self.assertIsNotNone(raw_row)
        self.assertNotIn("access_1", raw_row["access_token_enc"])
        self.assertNotIn("refresh_secret_1", raw_row["refresh_token_enc"])

        # Subsequent save without refresh_token must preserve the existing refresh_token
        saved2 = google_token_store.save_google_token(
            "u_test_1",
            access_token="access_2",
            expires_at=time.time() + 3600,
            refresh_token=None,
            scopes=google_web.SCOPES,
            db=self.db,
        )
        self.assertEqual(saved2["access_token"], "access_2")
        self.assertEqual(saved2["refresh_token"], "refresh_secret_1")

        loaded = google_token_store.load_google_token("u_test_1", db=self.db)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["access_token"], "access_2")
        self.assertEqual(loaded["refresh_token"], "refresh_secret_1")

    def test_credential_survives_ram_clear_and_cookie_rotation(self):
        google_token_store.save_google_token(
            "u_test_1",
            access_token="persisted_access",
            expires_at=time.time() + 3600,
            refresh_token="persisted_refresh",
            scopes=google_web.SCOPES,
            db=self.db,
        )
        # Simulate server restart (empty RAM) + brand-new session cookie for same user_id
        google_web.sessions.clear()
        google_web.session_scopes.clear()
        req = Mock(cookies={"rss_user_session": "brand_new_cookie_after_relogin"})
        user = SimpleNamespace(user_id="u_test_1", username="Test Student")
        with patch.object(google_web, "get_current_user_optional", return_value=user):
            tok = google_web.credential(req)
        self.assertEqual(tok, {"access_token": "persisted_access"})

    def test_proactive_refresh_updates_db_and_returns_new_access_token(self):
        # Token expiring in 30s (< 60s buffer) triggers proactive refresh
        google_token_store.save_google_token(
            "u_test_1",
            access_token="old_access",
            expires_at=time.time() + 30,
            refresh_token="valid_refresh",
            scopes=google_web.SCOPES,
            db=self.db,
        )
        fake_resp = Mock(status_code=200)
        fake_resp.json.return_value = {"access_token": "fresh_access", "expires_in": 3600}
        fake_resp.raise_for_status.return_value = None

        req = Mock(cookies={"rss_user_session": "cookie_1"})
        user = SimpleNamespace(user_id="u_test_1", username="Test Student")
        with (
            patch.object(google_web, "get_current_user_optional", return_value=user),
            patch.object(google_web, "config", return_value={"client_id": "cid", "client_secret": "csec"}),
            patch.object(google_web.requests, "post", return_value=fake_resp) as post_mock,
        ):
            tok = google_web.credential(req)

        self.assertEqual(tok, {"access_token": "fresh_access"})
        self.assertEqual(post_mock.call_count, 1)
        loaded = google_token_store.load_google_token("u_test_1", db=self.db)
        self.assertEqual(loaded["access_token"], "fresh_access")
        self.assertEqual(loaded["refresh_token"], "valid_refresh")

    def test_invalid_grant_clears_token_but_network_error_preserves_refresh(self):
        # 1. Transient network error preserves refresh_token in DB
        google_token_store.save_google_token(
            "u_test_1",
            access_token="expired_access",
            expires_at=time.time() - 10,
            refresh_token="keep_me_refresh",
            scopes=google_web.SCOPES,
            db=self.db,
        )
        req = Mock(cookies={"rss_user_session": "cookie_1"})
        user = SimpleNamespace(user_id="u_test_1", username="Test Student")
        with (
            patch.object(google_web, "get_current_user_optional", return_value=user),
            patch.object(google_web, "config", return_value={"client_id": "cid", "client_secret": "csec"}),
            patch.object(google_web.requests, "post", side_effect=google_web.requests.ConnectionError("offline")),
        ):
            tok = google_web.credential(req)
        self.assertIsNone(tok)
        still_there = google_token_store.load_google_token("u_test_1", db=self.db)
        self.assertIsNotNone(still_there)
        self.assertEqual(still_there["refresh_token"], "keep_me_refresh")

        # 2. Permanent invalid_grant clears the revoked token
        revoked_resp = Mock(status_code=400)
        revoked_resp.json.return_value = {"error": "invalid_grant"}
        with (
            patch.object(google_web, "get_current_user_optional", return_value=user),
            patch.object(google_web, "config", return_value={"client_id": "cid", "client_secret": "csec"}),
            patch.object(google_web.requests, "post", return_value=revoked_resp),
        ):
            tok2 = google_web.credential(req)
        self.assertIsNone(tok2)
        self.assertIsNone(google_token_store.load_google_token("u_test_1", db=self.db))

    def test_google_disconnect_deletes_persisted_token(self):
        google_token_store.save_google_token(
            "u_test_1",
            access_token="tok_a",
            expires_at=time.time() + 3600,
            refresh_token="ref_a",
            scopes=google_web.SCOPES,
            db=self.db,
        )
        req = Mock(cookies={"rss_user_session": "cookie_1"})
        user = SimpleNamespace(user_id="u_test_1", username="Test Student")
        with patch.object(google_web, "get_current_user_optional", return_value=user):
            res = google_web.google_disconnect(req)
        self.assertEqual(res, {"ok": True})
        self.assertIsNone(google_token_store.load_google_token("u_test_1", db=self.db))

    def test_calendar_service_list_create_update_delete(self):
        from datetime import datetime

        cal_list_resp = Mock(ok=True, status_code=200)
        cal_list_resp.json.return_value = {
            "items": [
                {"id": "primary", "summary": "Lịch chính", "primary": True, "accessRole": "owner"},
            ]
        }
        ev_list_resp = Mock(ok=True, status_code=200)
        ev_list_resp.json.return_value = {
            "items": [
                {
                    "id": "ev_1",
                    "status": "confirmed",
                    "summary": "Học AI",
                    "location": "F102",
                    "start": {"dateTime": "2026-12-07T08:00:00+07:00"},
                    "end": {"dateTime": "2026-12-07T10:00:00+07:00"},
                }
            ]
        }
        with patch.object(calendar_service.requests, "get", side_effect=[cal_list_resp, ev_list_resp]):
            data = calendar_service.list_events_for_range(
                "tok",
                time_min=datetime(2026, 12, 7, 0, 0, tzinfo=calendar_service.ICT_TZ),
                time_max=datetime(2026, 12, 14, 0, 0, tzinfo=calendar_service.ICT_TZ),
            )
        self.assertEqual(len(data["calendars"]), 1)
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0]["summary"], "Học AI")
        self.assertTrue(data["events"][0]["editable"])

        create_resp = Mock(ok=True, status_code=200)
        create_resp.json.return_value = {
            "id": "ev_new",
            "summary": "Họp CLB",
            "start": {"dateTime": "2026-12-08T14:00:00+07:00"},
            "end": {"dateTime": "2026-12-08T15:30:00+07:00"},
        }
        with patch.object(calendar_service.requests, "post", return_value=create_resp):
            created = calendar_service.create_calendar_event(
                "tok",
                {
                    "summary": "Họp CLB",
                    "all_day": False,
                    "start": "2026-12-08T14:00",
                    "end": "2026-12-08T15:30",
                    "location": "Cơ sở NVC",
                },
            )
        self.assertEqual(created["id"], "ev_new")
        self.assertEqual(created["summary"], "Họp CLB")

        patch_resp = Mock(ok=True, status_code=200)
        patch_resp.json.return_value = {
            "id": "ev_new",
            "summary": "Họp CLB (đã đổi)",
            "start": {"date": "2026-12-09"},
            "end": {"date": "2026-12-10"},
            "transparency": "transparent",
        }
        with patch.object(calendar_service.requests, "patch", return_value=patch_resp):
            updated = calendar_service.update_calendar_event(
                "tok",
                "ev_new",
                {
                    "summary": "Họp CLB (đã đổi)",
                    "all_day": True,
                    "start": "2026-12-09",
                    "end": "2026-12-09",
                    "transparency": "transparent",
                },
            )
        self.assertTrue(updated["all_day"])
        self.assertEqual(updated["transparency"], "transparent")

        del_resp = Mock(ok=True, status_code=204)
        with patch.object(calendar_service.requests, "delete", return_value=del_resp):
            calendar_service.delete_calendar_event("tok", "ev_new")
