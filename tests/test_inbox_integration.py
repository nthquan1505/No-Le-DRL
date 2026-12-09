"""Integration tests for Phase A email inbox backend (`inbox_service.py`, schemas, and optional FastAPI routes)."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

from database import DRLDatabaseManager
from src.extraction import (
    DirectLLMExtractor,
    EventGeocoder,
    ExtractionPipeline,
    GeminiKeyPool,
    check_known_email_hashes,
    get_public_filter_config,
    ingest_email_batch_to_drl,
    sync_gmail_via_access_token,
    sync_outlook_via_access_token,
)
from src.extraction.inbox_service import verify_ingest_token

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EMAIL_INGESTION_DIR = PROJECT_ROOT / "email_ingestion"
if str(EMAIL_INGESTION_DIR) not in sys.path:
    sys.path.insert(0, str(EMAIL_INGESTION_DIR))

if "msal" not in sys.modules:
    try:
        __import__("msal")
    except ImportError:
        _msal_stub = types.ModuleType("msal")
        _msal_stub.SerializableTokenCache = object
        _msal_stub.PublicClientApplication = object
        sys.modules["msal"] = _msal_stub

from privacy_filter import format_for_server  # noqa: E402
from run_ingestion import to_server_schema  # noqa: E402

try:
    from fastapi.testclient import TestClient  # noqa: F401
    import server as fastapi_server  # noqa: F401

    HAS_FASTAPI = True
except Exception:
    HAS_FASTAPI = False


def _load_schemas_module():
    spec = importlib.util.spec_from_file_location("src_model_schemas", PROJECT_ROOT / "src" / "model" / "schemas.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestInboxServiceAndEmailIngestionContract(unittest.TestCase):
    """Verify email_ingestion -> inbox_service -> ExtractionPipeline -> drl_database.db."""

    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_inbox_test_"))
        self.db_path = self.tmp_dir / "test_drl.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.seen_hashes_path = self.tmp_dir / "email_seen_hashes.json"
        self.pipeline_hashes_path = self.tmp_dir / "pipeline_seen_hashes.json"
        self.pipeline = ExtractionPipeline(
            db=self.db,
            llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key=""),
            geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
            enable_qr_scan=False,
            seen_hashes_path=self.pipeline_hashes_path,
        )

    def tearDown(self) -> None:
        if hasattr(self.db, "close"):
            self.db.close()
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_public_filter_config_strips_secrets_and_handles_version(self) -> None:
        cfg = get_public_filter_config()
        self.assertFalse(cfg["up_to_date"])
        self.assertIn("allowed_senders", cfg)
        self.assertIn("keywords", cfg)
        self.assertIn("excluded_keywords", cfg)
        self.assertIn("non_event_keywords", cfg)
        self.assertNotIn("ingest_api_key", cfg)
        self.assertNotIn("ingest_endpoint", cfg)
        self.assertNotIn("client_id", cfg)
        self.assertNotIn("auto_sync_config", cfg)

        ver = int(cfg["version"])
        same_ver = get_public_filter_config(client_version=ver)
        self.assertEqual(same_ver, {"up_to_date": True, "version": ver})

    def test_ingest_token_verification(self) -> None:
        self.assertTrue(verify_ingest_token("secret_123", expected="secret_123"))
        self.assertFalse(verify_ingest_token("wrong", expected="secret_123"))
        self.assertFalse(verify_ingest_token("", expected="secret_123"))
        self.assertFalse(verify_ingest_token("secret_123", expected=""))

    def test_schema_accepts_run_ingestion_payload(self) -> None:
        schemas = _load_schemas_module()
        verified = format_for_server(
            source="outlook",
            msg_id="msg_schema_01",
            from_str="CTSV <ctsv@hcmus.edu.vn>",
            subject="Workshop AI Agent 2026",
            date_str="2026-11-20T09:00:00+07:00",
            body_text="Mời sinh viên tham gia Workshop AI Agent 2026 tại 227 Nguyễn Văn Cừ.",
            matched_keywords=["workshop"],
            media_urls=["https://cdn.hcmus.edu.vn/poster.jpg"],
        )
        wire = to_server_schema(verified, client_id="23120001")
        batch = schemas.BatchEmailIngestRequest(emails=[schemas.EmailIngestRequest(**wire)])
        self.assertEqual(len(batch.emails), 1)
        item = batch.emails[0]
        self.assertEqual(item.content_hash, verified["content_hash"])
        self.assertEqual(item.source, "outlook")
        self.assertEqual(item.media_urls, ["https://cdn.hcmus.edu.vn/poster.jpg"])
        self.assertEqual(item.sender, "CTSV <ctsv@hcmus.edu.vn>")
        self.assertEqual(item.received_at, "2026-11-20T09:00:00+07:00")

        check_req = schemas.InboxHashCheckRequest(hashes=[verified["content_hash"]])
        self.assertEqual(check_req.hashes, [verified["content_hash"]])

    def test_end_to_end_check_batch_dedup_update_and_notifications_in_drl_db(self) -> None:
        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": "[30, 20, 25, 25, 30]"},
            raise_on_error=True,
        )
        self.db.insert_record(
            "users",
            {"user_id": "stu_inbox_1", "username": "stu_inbox_1", "password": "pw", "school_id": 1},
            raise_on_error=True,
        )

        ev_email = to_server_schema(
            format_for_server(
                source="gmail",
                msg_id="m_workshop_1",
                from_str="Đoàn Khoa CNTT <doankhoa@fit.hcmus.edu.vn>",
                subject="Workshop Kỹ năng Nghiên cứu Khoa học 2026",
                date_str="2026-11-25T09:00:00+07:00",
                body_text=(
                    "Mời sinh viên tham gia Workshop Kỹ năng Nghiên cứu Khoa học 2026.\n"
                    "Thời gian: 08h30 ngày 05/12/2026\n"
                    "Hạn đăng ký: 23h59 ngày 03/12/2026\n"
                    "Địa điểm: Hội trường I, Cơ sở 227 Nguyễn Văn Cừ, Quận 5\n"
                    "Link đăng ký: https://forms.gle/nckh2026"
                ),
                matched_keywords=["workshop", "link đăng ký"],
                media_urls=["https://cdn.hcmus.edu.vn/nckh.jpg"],
            ),
            client_id="spoofed_client",
        )
        recap_email = to_server_schema(
            format_for_server(
                source="outlook",
                msg_id="m_recap_1",
                from_str="ctsv@hcmus.edu.vn",
                subject="[RECAP] Đêm nhạc Winter Aria 2026",
                date_str="2026-11-25T10:00:00+07:00",
                body_text="[RECAP] Chương trình đã diễn ra thành công tốt đẹp với sự góp mặt của 300 sinh viên.",
                matched_keywords=["sinh viên"],
                media_urls=[],
            ),
            client_id="spoofed_client",
        )

        # 1. Pre-flight check before upload -> nothing known
        pre = check_known_email_hashes(
            [ev_email["content_hash"], recap_email["content_hash"]],
            store_path=self.seen_hashes_path,
        )
        self.assertEqual(pre["known"], [])

        # 2. Batch ingestion (bound to caller_client_id) -> 1 created + 1 ignored recap
        batch_out = ingest_email_batch_to_drl(
            [ev_email, recap_email],
            caller_client_id="stu_inbox_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
        )
        self.assertEqual(batch_out["processed"], 2)
        self.assertEqual(batch_out["created"], 1)
        self.assertEqual(batch_out["ignored"], 1)

        ev_id = batch_out["results"][0]["event_id"]
        self.assertIsNotNone(ev_id)
        assert ev_id is not None

        db_ev = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert db_ev is not None
        self.assertIsNone(db_ev["category"])
        self.assertIsNone(db_ev["min_credit"])
        self.assertEqual(db_ev["coordinate"], "10.762622,106.682172")
        self.assertEqual(db_ev["registration_url"], "https://forms.gle/nckh2026")
        self.assertIn("email (Đoàn Khoa CNTT <doankhoa@fit.hcmus.edu.vn>)", db_ev["sources"])
        self.assertEqual(db_ev["images_url"], ["https://cdn.hcmus.edu.vn/nckh.jpg"])

        # 3. Pre-flight check after upload -> both hashes now known
        post_check = check_known_email_hashes(
            [ev_email["content_hash"], recap_email["content_hash"]],
            store_path=self.seen_hashes_path,
        )
        self.assertEqual(post_check["known"], [ev_email["content_hash"], recap_email["content_hash"]])

        # 4. Subscribe student & ingest deadline-extension email -> updates existing event + notifies user
        self.db.insert_record(
            "event_subscription",
            {"user_id": "stu_inbox_1", "event_id": ev_id, "role": "participant", "status": "registered"},
            raise_on_error=True,
        )
        update_email = to_server_schema(
            format_for_server(
                source="gmail",
                msg_id="m_workshop_1_ext",
                from_str="ctsv@hcmus.edu.vn",
                subject="[GIA HẠN ĐĂNG KÝ] Workshop Kỹ năng Nghiên cứu Khoa học 2026",
                date_str="2026-12-01T12:00:00+07:00",
                body_text=(
                    "Thông báo gia hạn đăng ký Workshop Kỹ năng Nghiên cứu Khoa học 2026.\n"
                    "Hạn đăng ký: 23h59 ngày 04/12/2026\n"
                    "Link đăng ký: https://forms.gle/nckh2026"
                ),
                matched_keywords=["workshop", "gia hạn"],
            ),
            client_id="stu_inbox_1",
        )
        upd_out = ingest_email_batch_to_drl(
            [update_email],
            caller_client_id="stu_inbox_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
        )
        self.assertEqual(upd_out["updated"], 1)
        self.assertEqual(upd_out["results"][0]["event_id"], ev_id)
        self.assertEqual(upd_out["results"][0]["notifications_created"], 1)

        notifs = self.db.fetch_all(
            "SELECT * FROM notifications WHERE user_id = ?;",
            ("stu_inbox_1",),
            table="notifications",
        )
        self.assertEqual(len(notifs), 1)
        self.assertEqual(notifs[0]["type"], "update")

    def test_sync_gmail_via_access_token_filters_private_and_persists_events(self) -> None:
        class _FakeResp:
            def __init__(self, payload: dict, status_code: int = 200) -> None:
                self._payload = payload
                self.status_code = status_code
                self.ok = 200 <= status_code < 300

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        def _b64(text: str) -> str:
            return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")

        messages = {
            "g_otp": {
                "id": "g_otp",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "no-reply@hcmus.edu.vn"},
                        {"name": "Subject", "value": "Mã OTP Portal"},
                        {"name": "Date", "value": "Thu, 20 Nov 2026 09:00:00 +0700"},
                    ],
                    "body": {"data": _b64("Mã OTP của bạn là 123456. Link đăng ký workshop https://forms.gle/fake")},
                },
            },
            "g_ws": {
                "id": "g_ws",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "Đoàn Khoa CNTT <doankhoa@fit.hcmus.edu.vn>"},
                        {"name": "Subject", "value": "Workshop Thực hành AI 2026"},
                        {"name": "Date", "value": "Thu, 20 Nov 2026 10:00:00 +0700"},
                    ],
                    "body": {
                        "data": _b64(
                            "Mời sinh viên tham gia Workshop Thực hành AI 2026.\n"
                            "Thời gian: 14h00 ngày 06/12/2026\n"
                            "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ, Quận 5\n"
                            "Link đăng ký: https://forms.gle/aiws2026"
                        )
                    },
                },
            },
            "g_ext": {
                "id": "g_ext",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "promo@gmail.com"},
                        {"name": "Subject", "value": "Workshop sale"},
                        {"name": "Date", "value": "Thu, 20 Nov 2026 11:00:00 +0700"},
                    ],
                    "body": {"data": _b64("Workshop quảng cáo ngoài trường.")},
                },
            },
        }

        def fake_http_get(url: str, headers=None, params=None, timeout=20):
            if url.endswith("/messages"):
                return _FakeResp({"messages": [{"id": "g_otp"}, {"id": "g_ws"}, {"id": "g_ext"}]})
            mid = url.rsplit("/", 1)[-1]
            return _FakeResp(messages[mid])

        res1 = sync_gmail_via_access_token(
            "ya29.fake",
            client_id="stu_gmail_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
            http_get=fake_http_get,
        )
        self.assertEqual(res1["fetched"], 3)
        self.assertEqual(res1["verified"], 1)
        self.assertEqual(res1["unseen"], 1)
        self.assertEqual(res1["created"], 1)

        all_rows = self.db.fetch_all("SELECT title, coordinate, registration_url FROM events;", table="events")
        self.assertEqual(len(all_rows), 1)
        self.assertEqual(all_rows[0]["coordinate"], "10.762622,106.682172")
        self.assertEqual(all_rows[0]["registration_url"], "https://forms.gle/aiws2026")

        res2 = sync_gmail_via_access_token(
            "ya29.fake",
            client_id="stu_gmail_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
            http_get=fake_http_get,
        )
        self.assertEqual(res2["fetched"], 3)
        self.assertEqual(res2["verified"], 1)
        self.assertEqual(res2["unseen"], 0)
        self.assertEqual(res2["processed"], 0)

    def test_sync_outlook_via_access_token_filters_private_and_persists_events(self) -> None:
        class _FakeResp:
            def __init__(self, payload: dict, status_code: int = 200) -> None:
                self._payload = payload
                self.status_code = status_code
                self.ok = 200 <= status_code < 300

            def raise_for_status(self) -> None:
                if not self.ok:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> dict:
                return self._payload

        graph_payload = {
            "value": [
                {
                    "id": "out_otp",
                    "from": {"emailAddress": {"name": "HCMUS Portal", "address": "no-reply@hcmus.edu.vn"}},
                    "subject": "Mã OTP Portal",
                    "receivedDateTime": "2026-11-20T09:00:00Z",
                    "body": {"contentType": "text", "content": "Mã OTP: 999888. Workshop https://forms.gle/fake"},
                    "hasAttachments": False,
                },
                {
                    "id": "out_ws",
                    "from": {"emailAddress": {"name": "CTSV HCMUS", "address": "ctsv@hcmus.edu.vn"}},
                    "subject": "Workshop Kỹ năng Nghiên cứu Khoa học 2026",
                    "receivedDateTime": "2026-11-20T03:00:00Z",
                    "body": {
                        "contentType": "html",
                        "content": (
                            "<p>Mời sinh viên tham gia Workshop Kỹ năng Nghiên cứu Khoa học 2026.</p>"
                            "<p>Thời gian: 09h00 ngày 07/12/2026</p>"
                            "<p>Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ, Quận 5</p>"
                            '<p>Đăng ký <a href="https://forms.gle/outws2026">tại đây</a></p>'
                        ),
                    },
                    "hasAttachments": False,
                },
                {
                    "id": "out_ext",
                    "from": {"emailAddress": {"name": "Promo", "address": "promo@gmail.com"}},
                    "subject": "Workshop sale",
                    "receivedDateTime": "2026-11-20T04:00:00Z",
                    "body": {"contentType": "text", "content": "Workshop giảm giá."},
                    "hasAttachments": False,
                },
            ]
        }

        def fake_http_get(url: str, headers=None, params=None, timeout=30):
            if url.endswith("/me/messages"):
                return _FakeResp(graph_payload)
            return _FakeResp({})

        res1 = sync_outlook_via_access_token(
            "eyJ.fake.outlook",
            client_id="stu_outlook_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
            http_get=fake_http_get,
        )
        self.assertEqual(res1["fetched"], 3)
        self.assertEqual(res1["verified"], 1)
        self.assertEqual(res1["unseen"], 1)
        self.assertEqual(res1["created"], 1)

        all_rows = self.db.fetch_all("SELECT title, coordinate, registration_url FROM events;", table="events")
        self.assertEqual(len(all_rows), 1)
        self.assertEqual(all_rows[0]["coordinate"], "10.762622,106.682172")
        self.assertEqual(all_rows[0]["registration_url"], "https://forms.gle/outws2026")

        res2 = sync_outlook_via_access_token(
            "eyJ.fake.outlook",
            client_id="stu_outlook_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
            http_get=fake_http_get,
        )
        self.assertEqual(res2["fetched"], 3)
        self.assertEqual(res2["verified"], 1)
        self.assertEqual(res2["unseen"], 0)
        self.assertEqual(res2["processed"], 0)

    def test_inbox_log_persisted_for_admin_view(self) -> None:
        from database import get_inbox_messages

        inbox_log = self.tmp_dir / "messages.json"
        ev_email = to_server_schema(
            format_for_server(
                source="gmail",
                msg_id="m_admin_inbox_1",
                from_str="Đoàn Trường <doanthanhnien@hcmus.edu.vn>",
                subject="Ngày hội Tình nguyện Mùa Đông 2026",
                date_str="2026-11-28T08:00:00+07:00",
                body_text=(
                    "Mời sinh viên đăng ký tham gia Ngày hội Tình nguyện Mùa Đông 2026.\n"
                    "Thời gian: 07h30 ngày 12/12/2026\n"
                    "Địa điểm: Cơ sở 227 Nguyễn Văn Cừ, Quận 5\n"
                    "Link đăng ký: https://forms.gle/muadong2026"
                ),
                matched_keywords=["ngày hội", "link đăng ký"],
            ),
            client_id="stu_log_1",
        )

        out = ingest_email_batch_to_drl(
            [ev_email],
            caller_client_id="stu_log_1",
            pipeline=self.pipeline,
            seen_hashes_path=self.seen_hashes_path,
            inbox_log_path=inbox_log,
        )
        self.assertEqual(out["created"], 1)
        self.assertIsNotNone(out["results"][0]["inbox_message"])

        logged = get_inbox_messages(log_path=inbox_log)
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0].client_id, "stu_log_1")
        self.assertEqual(logged[0].subject, "Ngày hội Tình nguyện Mùa Đông 2026")
        self.assertEqual(logged[0].status, "created")
        self.assertTrue(logged[0].is_event)
        self.assertEqual(logged[0].event_id, out["results"][0]["event_id"])

    def test_privacy_gate_allows_mandatory_drl_and_blocks_private_items(self) -> None:
        from email_ingestion.privacy_filter import load_filter_config, passes_privacy_and_keyword_gate

        cfg = load_filter_config()
        # 1. SHCD email passes even without regular workshop/competition words
        ok_shcd, reason_shcd, matched_shcd = passes_privacy_and_keyword_gate(
            "Phòng CTSV <ctsv@hcmus.edu.vn>",
            "Thông báo lịch Tuần Sinh hoạt Công dân 2026",
            "Sinh viên khóa mới tham gia SHCD, xem chi tiết bài thu hoạch và đường dẫn điểm danh.",
            config=cfg,
        )
        self.assertTrue(ok_shcd, f"Expected SHCD email to pass, got {reason_shcd}")
        self.assertTrue(any("sinh hoạt công dân" in k.lower() or "shcd" in k.lower() for k in matched_shcd))

        # 2. Course evaluation passes even if body contains 'cảm ơn' / soft closing phrasing
        ok_eval, reason_eval, _ = passes_privacy_and_keyword_gate(
            "Phòng ĐT <pdt@hcmus.edu.vn>",
            "Nhắc nhở thực hiện đánh giá môn học HK1",
            "Nhà trường gửi lời cảm ơn các bạn đã góp ý. Đánh giá môn học là khảo sát bắt buộc; không thực hiện sẽ bị trừ 5 điểm rèn luyện.",
            config=cfg,
        )
        self.assertTrue(ok_eval, f"Expected course eval email to pass, got {reason_eval}")

        # 3. Hard privacy exclusions MUST still block OTP / tuition even when mandatory words appear
        ok_otp, reason_otp, _ = passes_privacy_and_keyword_gate(
            "CTSV <ctsv@hcmus.edu.vn>",
            "Mã OTP xác nhận sinh hoạt công dân",
            "OTP đăng nhập bắt buộc của bạn là 123456.",
            config=cfg,
        )
        self.assertFalse(ok_otp)
        self.assertIn("excluded_private_keyword", reason_otp)


@unittest.skipUnless(HAS_FASTAPI, "FastAPI TestClient not installed in current Python environment")
class TestFastAPIInboxRoutes(unittest.TestCase):
    """End-to-end HTTP route checks when FastAPI stack is installed."""

    def test_auth_filter_config_check_and_batch_routes(self) -> None:
        from fastapi.testclient import TestClient
        import server as fastapi_server

        old_key = os.environ.get("INGEST_API_KEY")
        os.environ["INGEST_API_KEY"] = "test_ingest_secret"
        try:
            client = TestClient(fastapi_server.app)

            # Unauthenticated -> 401
            self.assertEqual(client.get("/api/inbox/filter-config").status_code, 401)
            self.assertEqual(client.post("/api/inbox/check", json={"hashes": ["h1"]}).status_code, 401)

            hdrs = {"X-Ingest-Token": "test_ingest_secret"}
            cfg_res = client.get("/api/inbox/filter-config", headers=hdrs)
            self.assertEqual(cfg_res.status_code, 200)
            self.assertNotIn("ingest_api_key", cfg_res.json())

            chk_res = client.post("/api/inbox/check", json={"hashes": ["unknown_hash_xyz"]}, headers=hdrs)
            self.assertEqual(chk_res.status_code, 200)
            self.assertEqual(chk_res.json()["known"], [])
        finally:
            if old_key is None:
                os.environ.pop("INGEST_API_KEY", None)
            else:
                os.environ["INGEST_API_KEY"] = old_key

    def test_client_fanpage_submission_to_ing_and_existing_detection(self) -> None:
        from unittest.mock import AsyncMock, patch
        from fastapi.testclient import TestClient
        import server as fastapi_server
        from src.model.session_model import USER_SESSION_COOKIE, create_session_token

        DRLDatabaseManager.reset_instance()
        tmp_dir = Path(tempfile.mkdtemp(prefix="drl_client_fp_test_"))
        old_admin = os.environ.get("ADMIN_TOKEN")
        os.environ["ADMIN_TOKEN"] = "test_admin_secret"
        try:
            test_db = DRLDatabaseManager(db_path=tmp_dir / "test_fp.db")
            test_db.insert_record(
                "users",
                {
                    "user_id": "stu_fp_1",
                    "username": "student_fp",
                    "password": "oauth-only",
                    "start_year": 2025,
                },
                raise_on_error=True,
            )
            user_cookie = create_session_token(
                {"role": "user", "user_id": "stu_fp_1", "username": "student_fp", "sid": "s1"}
            )

            with patch(
                "src.backend.client_controller.trigger_unified_scrape",
                new=AsyncMock(return_value={"status": "queued_for_actions", "mode": "queued_for_actions"}),
            ) as mock_scrape:
                client = TestClient(fastapi_server.app)
                client.cookies.set(USER_SESSION_COOKIE, user_cookie)

                # 1. Invalid non-Facebook URL -> 400
                bad_res = client.post("/api/client/fanpages", json={"url": "https://example.com/notfb"})
                self.assertEqual(bad_res.status_code, 400)

                # 2. Reserved non-fanpage Facebook path (/groups/...) -> 400
                grp_res = client.post(
                    "/api/client/fanpages",
                    json={"url": "https://www.facebook.com/groups/123456"},
                )
                self.assertEqual(grp_res.status_code, 400)

                # 3. First submission -> created in `fanpages` + sent to ING
                create_res = client.post(
                    "/api/client/fanpages",
                    json={"url": "https://www.facebook.com/DoanHoiHCMUS", "name": "Tuổi trẻ KHTN"},
                )
                self.assertEqual(create_res.status_code, 200)
                body1 = create_res.json()
                self.assertTrue(body1["created"])
                self.assertFalse(body1["already_exists"])
                self.assertEqual(body1["fanpage"]["url"], "https://www.facebook.com/DoanHoiHCMUS")
                mock_scrape.assert_awaited_once_with("DoanHoiHCMUS")

                # 4. Duplicate submission (even via m.facebook.com) -> notifies existing, no second scrape
                dup_res = client.post(
                    "/api/client/fanpages",
                    json={"url": "https://m.facebook.com/DoanHoiHCMUS/"},
                )
                self.assertEqual(dup_res.status_code, 200)
                body2 = dup_res.json()
                self.assertFalse(body2["created"])
                self.assertTrue(body2["already_exists"])
                self.assertIn("đã tồn tại", body2["message"])
                self.assertEqual(mock_scrape.await_count, 1)

                # 5. Admin ING fanpages list sees the newly submitted fanpage
                admin_fps = client.get(
                    "/api/admin/fanpages",
                    headers={"X-Admin-Token": "test_admin_secret"},
                )
                self.assertEqual(admin_fps.status_code, 200)
                urls = [fp["url"] for fp in admin_fps.json()]
                self.assertEqual(urls, ["https://www.facebook.com/DoanHoiHCMUS"])

                # 6. Student forwards email via POST /api/client/inbox -> Admin sees it in GET /api/inbox
                tmp_inbox_log = tmp_dir / "inbox" / "messages.json"
                with (
                    patch("database.db._INBOX_LOG_PATH", tmp_inbox_log),
                    patch("events.extractor.sync_all_event_folders", return_value={}),
                    patch(
                        "events.extractor.get_extraction_pipeline",
                        return_value=ExtractionPipeline(
                            db=test_db,
                            llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key=""),
                            geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
                            enable_qr_scan=False,
                            seen_hashes_path=tmp_dir / "ext_seen.json",
                        ),
                    ),
                ):
                    fwd_res = client.post(
                        "/api/client/inbox",
                        json={
                            "subject": "Hội thảo Trí tuệ Nhân tạo 2026",
                            "content": (
                                "Mời sinh viên tham gia Hội thảo Trí tuệ Nhân tạo 2026.\n"
                                "Thời gian: 09h00 ngày 15/12/2026\n"
                                "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ\n"
                                "Link đăng ký: https://forms.gle/aiht2026"
                            ),
                        },
                    )
                    self.assertEqual(fwd_res.status_code, 200)
                    self.assertTrue(fwd_res.json()["ok"])
                    self.assertEqual(fwd_res.json()["result"]["status"], "created")

                    admin_inbox = client.get(
                        "/api/inbox",
                        headers={"X-Admin-Token": "test_admin_secret"},
                    )
                    self.assertEqual(admin_inbox.status_code, 200)
                    msgs = admin_inbox.json()["messages"]
                    self.assertEqual(len(msgs), 1)
                    self.assertEqual(msgs[0]["client_id"], "stu_fp_1")
                    self.assertEqual(msgs[0]["sender"], "student_fp")
                    self.assertEqual(msgs[0]["subject"], "Hội thảo Trí tuệ Nhân tạo 2026")
                    self.assertEqual(msgs[0]["status"], "created")

                # 7. Discover hides ended events (past event_end_datetime), while Dashboard keeps past subscriptions
                past_eid = test_db.insert_record(
                    "events",
                    {
                        "title": "Sự kiện Đã Kết Thúc Tháng Trước",
                        "description": "Đã qua ngày kết thúc",
                        "event_start_datetime": "2026-10-01T08:00:00+07:00",
                        "event_end_datetime": "2026-10-01T11:00:00+07:00",
                        "category": 1,
                        "min_credit": 4,
                    },
                    raise_on_error=True,
                )
                upcoming_eid = test_db.insert_record(
                    "events",
                    {
                        "title": "Sự kiện Sắp Tới 2027",
                        "description": "Vẫn đang mở",
                        "event_start_datetime": "2027-05-10T08:00:00+07:00",
                        "event_end_datetime": "2027-05-10T11:00:00+07:00",
                        "category": 3,
                        "min_credit": 5,
                    },
                    raise_on_error=True,
                )
                # Subscribe user to the past event (registered -> in_progress -> done) so we confirm history is preserved
                client.post(
                    "/api/client/subscriptions",
                    json={"event_id": int(past_eid), "status": "registered", "gain": 0.5},
                )
                test_db.update_records(
                    "event_subscription",
                    {"status": "in_progress"},
                    {"user_id": "stu_fp_1", "event_id": int(past_eid)},
                )
                client.patch(
                    f"/api/client/subscriptions/{int(past_eid)}",
                    json={"status": "done"},
                )

                class _DummyRecSvc:
                    def run_recommendation(self, req, calendar_token=None):
                        return {"ranked_events": [], "selected_events": []}

                with patch("src.backend.client_controller.get_prototype_service", return_value=_DummyRecSvc()):
                    disc_res = client.post(
                        "/api/client/discover",
                        json={"reference_now": "2026-12-01T23:00:00+07:00"},
                    )
                    self.assertEqual(disc_res.status_code, 200)
                    disc_ids = {int(e["event_id"]) for e in disc_res.json()["events"]}
                    self.assertIn(int(upcoming_eid), disc_ids)
                    self.assertNotIn(int(past_eid), disc_ids)

                dash_res = client.get("/api/client/dashboard")
                self.assertEqual(dash_res.status_code, 200)
                sub_ids = {int(s["event_id"]) for s in dash_res.json()["subscriptions"]}
                self.assertIn(int(past_eid), sub_ids)

                # 8. Admin can delete an unwanted post/event via DELETE /api/admin/events/{event_id}
                unauth_del = client.delete(f"/api/admin/events/{int(upcoming_eid)}")
                self.assertIn(unauth_del.status_code, (401, 403))

                admin_del = client.delete(
                    f"/api/admin/events/{int(upcoming_eid)}",
                    headers={"X-Admin-Token": "test_admin_secret"},
                )
                self.assertEqual(admin_del.status_code, 200)
                self.assertTrue(admin_del.json()["ok"])
                self.assertEqual(int(admin_del.json()["deleted"]["event_id"]), int(upcoming_eid))

                events_after_del = client.get(
                    "/api/events",
                    headers={"X-Admin-Token": "test_admin_secret"},
                )
                self.assertEqual(events_after_del.status_code, 200)
                remaining_ids = {int(e["event_id"]) for e in events_after_del.json()["events"]}
                self.assertNotIn(int(upcoming_eid), remaining_ids)

                missing_del = client.delete(
                    f"/api/admin/events/{int(upcoming_eid)}",
                    headers={"X-Admin-Token": "test_admin_secret"},
                )
                self.assertEqual(missing_del.status_code, 404)
        finally:
            if old_admin is None:
                os.environ.pop("ADMIN_TOKEN", None)
            else:
                os.environ["ADMIN_TOKEN"] = old_admin
            if "test_db" in locals() and hasattr(test_db, "close"):
                test_db.close()
            DRLDatabaseManager.reset_instance()
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
