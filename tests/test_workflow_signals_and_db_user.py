"""Integration tests for the unified `drl_database.db` workflow:
- A.1: Retirement of `webapp.db` / `rss_bot.db` in favor of `drl_database.db`
- A.2 & A.4: `EXT -> CLF -> CRD` signal listeners, `server.py` lifespan wiring,
  and `CRD(S)` filtering on `category IS NOT NULL AND category > 0 AND min_credit IS NULL`
- B.1–3: Client `SCH(U)`, `CRD(U)`, and `RCM(U)` hydrated from the real `users` record (`U001`)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import tempfile
from typing import List, Sequence
import unittest

import numpy as np

from configs.model_config import PROJECT_ROOT
import database
from database.drl_db_manager import DRLDatabaseManager, parse_event_category
from src.backend.runtime import connect_server_pipeline_signals
from src.credit_calculation.credit_calculator import update_missing_min_credits
from src.embedder import BaseEmbedder
from src.extraction.geocoder import EventGeocoder
from src.extraction.llm_client import DirectLLMExtractor, GeminiKeyPool
from src.extraction.pipeline import ExtractionPipeline
from src.recommendation import (
    available_db_user_personas,
    load_recommendation_candidate_pool_from_db,
    run_recommendation_demo,
)
from src.signals import (
    SIGNAL_CLASSIFICATION_COMPLETED,
    SIGNAL_CREDIT_COMPLETED,
    SIGNAL_EXTRACTION_COMPLETED,
    SignalBus,
    signal_bus,
)
from src.vector_ops import l2_normalize


class _FastAnchorEmbedder(BaseEmbedder):
    """Deterministic 384d embedder returning a known PREDICTED vector for fast signal tests."""

    def __init__(self, anchor_vec: Sequence[float]) -> None:
        self._vec = list(anchor_vec)

    @property
    def dimension(self) -> int:
        return 384

    def encode_query(self, text: str) -> List[float]:
        return list(self._vec)

    def encode_queries(self, texts: Sequence[str]) -> List[List[float]]:
        return [list(self._vec) for _ in texts]

    def encode_passage(self, text: str) -> List[float]:
        return list(self._vec)

    def encode_passages(self, texts: Sequence[str]) -> List[List[float]]:
        return [list(self._vec) for _ in texts]


class TestWorkflowSignalsAndDBUser(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_workflow_"))
        self.db_path = self.tmp_dir / "test_drl_database.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_legacy_sqlite_files_absent_and_repository_uses_drl_db(self) -> None:
        self.assertFalse((PROJECT_ROOT / "webapp.db").exists())
        self.assertFalse((PROJECT_ROOT / "rss_bot.db").exists())

        fp, created = database.add_fanpage("https://www.facebook.com/DoanHoiHCMUS", "Đoàn Hội HCMUS")
        self.assertTrue(created)
        self.assertGreater(fp.fanpage_id, 0)
        listed = database.list_fanpages()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0][0].facebook_url, "https://www.facebook.com/DoanHoiHCMUS")

        user = database.create_user("sv_test", "pbkdf2_sha256$1$aa$bb", 2025)
        self.assertEqual(user.username, "sv_test")
        users = database.list_users()
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["username"], "sv_test")

        # Confirm zero legacy DB files were created anywhere
        self.assertFalse((PROJECT_ROOT / "webapp.db").exists())
        self.assertFalse((PROJECT_ROOT / "rss_bot.db").exists())

    def test_crd_query_requires_positive_category_and_ext_clf_crd_signal_chain(self) -> None:
        # 1. Insert one unclassified event (category=None) and one classified event (category=1)
        id_unclassified = self.db.insert_record(
            "events",
            {
                "title": "Workshop AI chưa phân loại",
                "description": "Buổi chia sẻ học thuật.",
                "category": None,
                "min_credit": None,
                "is_cancelled": False,
            },
            raise_on_error=True,
        )
        id_classified = self.db.insert_record(
            "events",
            {
                "title": "Cuộc thi Học thuật AI Hackathon 2026",
                "description": "Cuộc thi lập trình trí tuệ nhân tạo.",
                "category": 1,
                "min_credit": None,
                "is_cancelled": False,
            },
            raise_on_error=True,
        )

        # Default CRD(S) updates ONLY category > 0 AND min_credit IS NULL
        updated = update_missing_min_credits(db=self.db)
        self.assertEqual(updated, 1)
        row_unc = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (id_unclassified,), table="events")
        row_cls = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (id_classified,), table="events")
        self.assertIsNone(row_unc["min_credit"])
        self.assertGreater(row_cls["min_credit"], 0)

        # Delete the unclassified test row before testing full EXT -> CLF -> CRD signal chain
        self.db.delete_records("events", {"event_id": id_unclassified})

        # 2. Wire EXT -> CLF -> CRD on a dedicated SignalBus via `connect_server_pipeline_signals`
        npz_path = PROJECT_ROOT / "data" / "generated" / "events_cls_multivector_embeddings.npz"
        with np.load(npz_path) as npz:
            anchor_vec = l2_normalize(npz["title_description"][0].tolist())

        bus = SignalBus()
        events_fired: List[str] = []
        bus.subscribe(SIGNAL_EXTRACTION_COMPLETED, lambda _: events_fired.append("EXT"))
        bus.subscribe(SIGNAL_CLASSIFICATION_COMPLETED, lambda _: events_fired.append("CLF"))
        bus.subscribe(SIGNAL_CREDIT_COMPLETED, lambda _: events_fired.append("CRD"))

        unsub = connect_server_pipeline_signals(
            db=self.db,
            bus=bus,
            embedder=_FastAnchorEmbedder(anchor_vec),
        )
        try:
            pipeline = ExtractionPipeline(
                db=self.db,
                llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key=""),
                geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
                enable_qr_scan=False,
                signal_bus=bus,
            )
            res = pipeline.extract_email(
                subject="Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026",
                sender="cntt@hcmus.edu.vn",
                content=(
                    "Khoa CNTT tổ chức Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026.\n"
                    "Thời gian: 08h00 - 16h00 ngày 12/12/2026 tại Hội trường I, 227 Nguyễn Văn Cừ.\n"
                    "Link đăng ký: https://forms.gle/ctf2026"
                ),
                received_at="2026-11-28T10:00:00+07:00",
            )
            self.assertEqual(res.action, "created")
            ev_after = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (res.event_id,), table="events")
            assert ev_after is not None
            self.assertIsNotNone(ev_after["category"])
            parsed_cat, _ = parse_event_category(ev_after["category"])
            self.assertIsNotNone(parsed_cat)
            self.assertGreater(parsed_cat, 0)
            self.assertIsNotNone(ev_after["min_credit"])
            self.assertGreater(ev_after["min_credit"], 0)
            self.assertEqual(events_fired[:3], ["EXT", "CLF", "CRD"])
        finally:
            unsub()

    def test_server_lifespan_connects_and_cleans_up_signal_listeners(self) -> None:
        import server

        orig_auto = server.SERVER_AUTO_SCRAPE
        server.SERVER_AUTO_SCRAPE = False

        async def _check_lifespan() -> None:
            before_ext = signal_bus.listener_count(SIGNAL_EXTRACTION_COMPLETED)
            before_clf = signal_bus.listener_count(SIGNAL_CLASSIFICATION_COMPLETED)
            async with server.lifespan(server.app):
                self.assertGreater(signal_bus.listener_count(SIGNAL_EXTRACTION_COMPLETED), before_ext)
                self.assertGreater(signal_bus.listener_count(SIGNAL_CLASSIFICATION_COMPLETED), before_clf)
            self.assertEqual(signal_bus.listener_count(SIGNAL_EXTRACTION_COMPLETED), before_ext)
            self.assertEqual(signal_bus.listener_count(SIGNAL_CLASSIFICATION_COMPLETED), before_clf)

        try:
            asyncio.run(_check_lifespan())
        finally:
            server.SERVER_AUTO_SCRAPE = orig_auto

    def test_real_db_user_record_u001_drives_client_steps_1_to_3(self) -> None:
        real_db_path = PROJECT_ROOT / "drl_database.db"
        DRLDatabaseManager.reset_instance()
        real_db = DRLDatabaseManager(db_path=real_db_path)

        db_users = available_db_user_personas(db=real_db)
        self.assertGreaterEqual(len(db_users), 1)
        u001 = next((u for u in db_users if u["user_id"] == "U001"), db_users[0])
        self.assertEqual(u001["username"], "vttaan")
        self.assertEqual(u001["cohort"], "K25")
        self.assertEqual(u001["group_caps"], {"C1": 30.0, "C2": 25.0, "C3": 25.0, "C4": 20.0, "C5": 30.0})
        self.assertEqual(u001["current_by_group"], {"C1": 0.0, "C2": 0.0, "C3": 0.0, "C4": 0.0, "C5": 0.0})
        self.assertIn("10.7697", u001["home_campus"])

        npz_path = PROJECT_ROOT / "data" / "generated" / "events_cls_multivector_embeddings.npz"
        with np.load(npz_path) as npz:
            anchor_vec = l2_normalize(npz["title_description"][0].tolist())
        emb = _FastAnchorEmbedder(anchor_vec)

        pool = load_recommendation_candidate_pool_from_db(
            db=real_db,
            embedder=emb,
            only_classified_in_db=True,
            reuse_existing_embeddings=True,
        )
        self.assertGreater(len(pool), 0)
        sample_embs = np.load(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_embeddings.npy")

        out = run_recommendation_demo(
            {"reference_now": "2026-10-01T08:00:00+07:00"},
            candidates=pool,
            sample_embeddings=sample_embs,
            embedder=emb,
            db=real_db,
        )
        self.assertEqual(out["profile_used"]["user_id"], "U001")
        self.assertEqual(out["profile_used"]["cohort"], "K25")
        self.assertIn("10.7697", out["profile_used"]["home_campus"])
        self.assertEqual(
            out["demo_module6_state"]["group_caps"],
            {"C1": 30.0, "C2": 25.0, "C3": 25.0, "C4": 20.0, "C5": 30.0},
        )
        self.assertEqual(out["demo_module6_state"]["current_total"], 0.0)
        self.assertEqual(
            out["profile_used"]["weights"],
            {"w1_gain": 0.25, "w2_interest": 0.25, "w3_fit": 0.25, "w4_urgency": 0.25},
        )
        self.assertGreater(len(out["ranked_events"]), 0)
        self.assertGreater(len(out["selected_events"]), 0)

    def test_unified_single_server_exposes_client_and_prototype_routes(self) -> None:
        from fastapi.testclient import TestClient
        import server
        from src.backend import recommendation_controller as rec_ctrl
        from src.model.session_model import USER_SESSION_COOKIE, create_session_token

        real_db_path = PROJECT_ROOT / "drl_database.db"
        DRLDatabaseManager.reset_instance()
        real_db = DRLDatabaseManager(db_path=real_db_path)

        npz_path = PROJECT_ROOT / "data" / "generated" / "events_cls_multivector_embeddings.npz"
        with np.load(npz_path) as npz:
            anchor_vec = l2_normalize(npz["title_description"][0].tolist())
        fast_emb = _FastAnchorEmbedder(anchor_vec)
        from src.embedder import EmbedderStatus

        stub_status = EmbedderStatus(
            requested_model="intfloat/multilingual-e5-small",
            active_model="intfloat/multilingual-e5-small",
            dimension=384,
            device="cpu",
            is_e5_active=True,
        )

        orig_service = rec_ctrl._SHARED_PROTOTYPE_SERVICE
        orig_auto = server.SERVER_AUTO_SCRAPE
        server.SERVER_AUTO_SCRAPE = False
        rec_ctrl._SHARED_PROTOTYPE_SERVICE = rec_ctrl.PrototypeService(
            db=real_db,
            db_path=real_db_path,
            embedder=fast_emb,
            embedder_status=stub_status,
        )
        try:
            with TestClient(server.app) as client:
                # 1. Static / HTML pages on unified port
                self.assertEqual(client.get("/login").status_code, 200)
                proto_resp = client.get("/prototype")
                self.assertEqual(proto_resp.status_code, 200)
                self.assertIn("No-Le-DRL", proto_resp.text)
                self.assertEqual(client.get("/styles.css").status_code, 200)
                self.assertEqual(client.get("/app.js").status_code, 200)

                # 2. Prototype JSON endpoints on unified port
                boot_resp = client.get("/api/bootstrap")
                self.assertEqual(boot_resp.status_code, 200)
                self.assertEqual(boot_resp.json()["dual_branch_summary"]["algorithm"], "hierarchical_two_stage_knn")

                # 3. Client endpoint requires authentication (401 without cookie)
                unauth = client.post("/api/client/recommend", json={})
                self.assertEqual(unauth.status_code, 401)

                # 4. Authenticated session cookie binds `/api/client/*` directly to U001 (`vttaan`)
                tok = create_session_token({"role": "user", "user_id": "U001", "username": "vttaan"})
                client.cookies.set(USER_SESSION_COOKIE, tok)

                c_boot = client.get("/api/client/bootstrap")
                self.assertEqual(c_boot.status_code, 200)
                self.assertEqual(c_boot.json()["default_user_id"], "U001")

                ics_sample = (
                    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
                    "SUMMARY:Lập trình Web\r\n"
                    "DTSTART:20261015T073000\r\nDTEND:20261015T110000\r\n"
                    "LOCATION:227 Nguyễn Văn Cừ\r\nEND:VEVENT\r\nEND:VCALENDAR"
                )
                c_rec = client.post(
                    "/api/client/recommend",
                    json={
                        "reference_now": "2026-10-01T08:00:00+07:00",
                        "schedule": {"ics_text": ics_sample},
                    },
                )
                self.assertEqual(c_rec.status_code, 200)
                rec_json = c_rec.json()
                self.assertEqual(rec_json["profile_used"]["user_id"], "U001")
                self.assertGreaterEqual(rec_json["demo_module4_state"]["busy_intervals_count"], 1)
                self.assertGreater(len(rec_json["selected_events"]), 0)
        finally:
            rec_ctrl._SHARED_PROTOTYPE_SERVICE = orig_service
            server.SERVER_AUTO_SCRAPE = orig_auto

    def test_ren_luyen_client_frontend_and_full_lifecycle_apis(self) -> None:
        from fastapi.testclient import TestClient
        import server
        from src.backend import client_controller as client_ctrl
        from src.backend import recommendation_controller as rec_ctrl
        from src.embedder import EmbedderStatus
        from src.model.session_model import USER_SESSION_COOKIE, create_session_token

        # Seed isolated test DB with rubric, user, and two events (one with registration_url, one without)
        self.db.insert_record(
            "rubric",
            {
                "school_id": 1,
                "school_name": "HCMUS",
                "max_credit": [30, 25, 25, 20, 30],
            },
            or_replace=True,
            raise_on_error=True,
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "U_TEST",
                "username": "sv_k25",
                "password": "pbkdf2_sha256$1$aa$bb",
                "school_id": 1,
                "start_year": 2025,
                "default_coordinate": "10.7629, 106.6822",
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [10, 5, 0, 0, 0],
                "preferred_topics": ["học thuật", "tình nguyện"],
                "preferred_formats": ["workshop"],
            },
            or_replace=True,
            raise_on_error=True,
        )
        ev_with_form = self.db.insert_record(
            "events",
            {
                "title": "Ngày hội văn hóa đọc 2026",
                "description": "Chuỗi hoạt động giao lưu tác giả và trưng bày sách tại sân trường.",
                "sources": '[{"source_type": "fanpage", "page_name": "Thư viện trường"}]',
                "category": 1,
                "min_credit": 5,
                "reg_start_datetime": "2020-01-01T08:00:00+07:00",
                "reg_end_datetime": "2030-12-31T23:59:00+07:00",
                "event_start_datetime": "2031-01-10T08:00:00+07:00",
                "event_end_datetime": "2031-01-10T16:30:00+07:00",
                "location": "Hội trường A · Cơ sở chính",
                "registration_url": "https://forms.gle/ngayhoidoc2026",
                "topic": ["học thuật", "văn hóa"],
                "format": ["ngày hội", "offline"],
                "images_url": ["https://example.com/poster-ngay-hoi-doc.jpg"],
                "is_online": False,
                "is_cancelled": False,
            },
            raise_on_error=True,
        )
        ev_walkin = self.db.insert_record(
            "events",
            {
                "title": "Chủ nhật xanh · Khuôn viên không rác",
                "description": "Chiến dịch tình nguyện thu gom rác và trồng cây xanh.",
                "sources": '[{"source_type": "fanpage", "page_name": "Đoàn Thanh niên"}]',
                "category": 4,
                "min_credit": 8,
                "event_start_datetime": "2020-05-01T07:00:00+07:00",
                "event_end_datetime": "2020-05-01T11:00:00+07:00",
                "location": "Toàn khuôn viên",
                "registration_url": None,
                "is_cancelled": False,
            },
            raise_on_error=True,
        )

        npz_path = PROJECT_ROOT / "data" / "generated" / "events_cls_multivector_embeddings.npz"
        with np.load(npz_path) as npz:
            anchor_vec = l2_normalize(npz["title_description"][0].tolist())
        fast_emb = _FastAnchorEmbedder(anchor_vec)
        stub_status = EmbedderStatus(
            requested_model="intfloat/multilingual-e5-small",
            active_model="intfloat/multilingual-e5-small",
            dimension=384,
            device="cpu",
            is_e5_active=True,
        )

        orig_service = rec_ctrl._SHARED_PROTOTYPE_SERVICE
        orig_auto = server.SERVER_AUTO_SCRAPE
        orig_ev_root = client_ctrl.EVIDENCE_ROOT
        server.SERVER_AUTO_SCRAPE = False
        client_ctrl.EVIDENCE_ROOT = self.tmp_dir / "evidence"
        rec_ctrl._SHARED_PROTOTYPE_SERVICE = rec_ctrl.PrototypeService(
            db=self.db,
            db_path=self.db_path,
            embedder=fast_emb,
            embedder_status=stub_status,
        )

        try:
            with TestClient(server.app) as client:
                # Unauthenticated `/client` redirects to `/login`
                unauth_page = client.get("/client", follow_redirects=False)
                self.assertEqual(unauth_page.status_code, 302)
                self.assertEqual(unauth_page.headers["location"], "/login")

                # Static CSS/JS & Login page load cleanly
                self.assertEqual(client.get("/client.css").status_code, 200)
                self.assertEqual(client.get("/client.js").status_code, 200)
                login_html = client.get("/login").text
                self.assertIn("Rèn luyện", login_html)

                # Authenticate as `U_TEST`
                tok = create_session_token({"role": "user", "user_id": "U_TEST", "username": "sv_k25"})
                client.cookies.set(USER_SESSION_COOKIE, tok)

                client_page = client.get("/client")
                self.assertEqual(client_page.status_code, 200)
                self.assertIn("Tổng quan", client_page.text)
                self.assertIn("Khám phá", client_page.text)
                self.assertIn("Lịch sử &amp; minh chứng", client_page.text)
                self.assertIn('id="detailImagePane"', client_page.text)

                # 1. Dashboard summary
                dash_resp = client.get("/api/client/dashboard")
                self.assertEqual(dash_resp.status_code, 200)
                dash = dash_resp.json()
                self.assertEqual(dash["user"]["username"], "sv_k25")
                self.assertEqual(dash["user"]["cohort"], "K25")
                self.assertEqual(dash["summary"]["total_score"], 15)
                self.assertEqual(len(dash["summary"]["categories"]), 5)

                # 2. Discover feed (verifies primary/secondary card fields & images_url presence vs empty)
                disc_resp = client.post("/api/client/discover", json={})
                self.assertEqual(disc_resp.status_code, 200)
                disc = disc_resp.json()
                self.assertEqual(disc["count"], 2)
                by_id = {int(item["event_id"]): item for item in disc["events"]}
                self.assertEqual(by_id[ev_with_form]["images_url"], ["https://example.com/poster-ngay-hoi-doc.jpg"])
                self.assertEqual(by_id[ev_with_form]["topic"], ["học thuật", "văn hóa"])
                self.assertEqual(by_id[ev_with_form]["format"], ["ngày hội", "offline"])
                self.assertFalse(by_id[ev_with_form]["is_online"])
                self.assertEqual(by_id[ev_walkin]["images_url"], [])

                # 3. Step 4 Subscription: event with `registration_url` -> `interested` + `NTF(U)` reg reminder
                sub1 = client.post(
                    "/api/client/subscriptions",
                    json={"event_id": ev_with_form, "gain": 0.6, "fit": 0.8},
                )
                self.assertEqual(sub1.status_code, 200)
                self.assertEqual(sub1.json()["subscription_status"], "interested")
                self.assertGreaterEqual(sub1.json()["dashboard"]["notifications"]["unread_count"], 1)

                # Mark notifications read
                read_resp = client.post("/api/client/notifications/read", json={})
                self.assertEqual(read_resp.status_code, 200)
                self.assertEqual(read_resp.json()["unread_count"], 0)

                # 4. Step 4 Subscription: walk-in event (`registration_url IS NULL`) -> `registered`
                #    Because `ev_walkin` already ended in 2020, `PRG(U)` surfaces `confirm_completion`!
                sub2 = client.post(
                    "/api/client/subscriptions",
                    json={"event_id": ev_walkin, "role": "organizer"},
                )
                self.assertEqual(sub2.status_code, 200)
                self.assertEqual(sub2.json()["subscription_status"], "registered")
                prompts = sub2.json()["dashboard"]["prg_prompts"]
                self.assertTrue(any(p["event_id"] == ev_walkin and p["prompt_type"] == "confirm_completion" for p in prompts))

                # 5. Step 7 (`PRG(U) -> CRD(U)`): Confirm completion (`status='done'`, `role='organizer'`)
                done_resp = client.patch(
                    f"/api/client/subscriptions/{ev_walkin}",
                    json={"status": "done", "role": "organizer"},
                )
                self.assertEqual(done_resp.status_code, 200)
                done_dash = done_resp.json()["dashboard"]
                self.assertGreater(done_dash["summary"]["total_score"], 15)
                self.assertGreater(done_dash["user"]["credits"][3], 0)

                # 6. Evidence Management: Upload PDF -> Preview -> Delete
                pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
                up_resp = client.post(
                    f"/api/client/subscriptions/{ev_walkin}/evidence?filename=Giay_xac_nhan.pdf",
                    content=pdf_bytes,
                    headers={"Content-Type": "application/pdf"},
                )
                self.assertEqual(up_resp.status_code, 200)
                uploaded_file = up_resp.json()["file"]
                self.assertEqual(uploaded_file["file_type"], "PDF")
                file_id = uploaded_file["file_id"]

                prev_resp = client.get(f"/api/client/evidence/{ev_walkin}/{file_id}")
                self.assertEqual(prev_resp.status_code, 200)
                self.assertEqual(prev_resp.content, pdf_bytes)

                del_ev_resp = client.delete(f"/api/client/subscriptions/{ev_walkin}/evidence/{file_id}")
                self.assertEqual(del_ev_resp.status_code, 200)
                self.assertEqual(len(del_ev_resp.json()["evidence_files"]), 0)

                # 7. Profile Weights Normalization (`[2, 2, 0, 0]` -> `[0.5, 0.5, 0.0, 0.0]`)
                prof_resp = client.patch("/api/client/profile", json={"weights": [2, 2, 0, 0]})
                self.assertEqual(prof_resp.status_code, 200)
                self.assertEqual(prof_resp.json()["user"]["weights"], [0.5, 0.5, 0.0, 0.0])
        finally:
            rec_ctrl._SHARED_PROTOTYPE_SERVICE = orig_service
            server.SERVER_AUTO_SCRAPE = orig_auto
            client_ctrl.EVIDENCE_ROOT = orig_ev_root


if __name__ == "__main__":
    unittest.main()
