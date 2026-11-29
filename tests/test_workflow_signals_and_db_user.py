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
from database.drl_db_manager import DRLDatabaseManager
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
            self.assertGreater(ev_after["category"], 0)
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


if __name__ == "__main__":
    unittest.main()
