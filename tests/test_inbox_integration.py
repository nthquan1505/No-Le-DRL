"""Integration tests for Phase A email inbox backend (`inbox_service.py`, schemas, and optional FastAPI routes)."""

from __future__ import annotations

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
from src.utility.extraction import (
    DirectLLMExtractor,
    EventGeocoder,
    ExtractionPipeline,
    GeminiKeyPool,
    check_known_email_hashes,
    get_public_filter_config,
    ingest_email_batch_to_drl,
)
from src.utility.extraction.inbox_service import verify_ingest_token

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


if __name__ == "__main__":
    unittest.main()
