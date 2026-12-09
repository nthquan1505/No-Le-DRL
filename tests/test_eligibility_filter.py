"""Unit & integration tests for Hybrid School & Faculty Eligibility filtering.

Covers:
1. Canonical normalization and audience cue inference (`src/extraction/eligibility.py`).
2. Extraction sanitization, DB payload, and deduplicator upsert/merge.
3. SQLite fresh schema + legacy migration + Postgres DDL parity + backfill helper.
4. `db_event_adapter` parsing (`K26` + faculty simultaneously) and P5 F4 `audience_mismatch`.
5. FastAPI routes: `PATCH /api/client/profile`, `POST /api/client/discover`, `PATCH /api/admin/events/{event_id}`.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import DRLDatabaseManager, decode_json_list
from database.drl_db_manager import (
    EXPECTED_NEW_COLUMNS_POSTGRES,
    SCHEMA_STATEMENTS_POSTGRES,
    UTC7_TIMEZONE,
)
from src.backend import admin_controller as admin_ctrl
from src.backend import client_controller as client_ctrl
from src.credit_calculation.credit_calculator import CreditCalculator
from src.db_event_adapter import db_row_to_event_normalized, parse_target_audience_list
from src.extraction.contracts import RawIngestionItem
from src.extraction.deduplicator import persist_extracted_draft
from src.extraction.eligibility import (
    ALLOWED_FACULTIES,
    ALLOWED_SCHOOLS,
    assess_user_eligibility,
    backfill_missing_eligibility,
    infer_eligibility_from_audience,
    normalize_faculty_token,
    normalize_school_token,
)
from src.extraction.heuristics import sanitize_and_enrich_draft
from src.model import User, require_current_user
from src.recommendation import (
    DemoScheduleProvider,
    DemoUserProfile,
    HardConstraintFilter,
    RecommendationCandidateInput,
)
from src.schemas import EventNormalized, TargetAudienceStructured


class TestEligibilityNormalizerAndMatcher(unittest.TestCase):
    def test_canonical_faculty_and_school_aliases(self) -> None:
        self.assertEqual(normalize_faculty_token("FIT"), "Khoa Công nghệ Thông tin")
        self.assertEqual(normalize_faculty_token("CNTT"), "Khoa Công nghệ Thông tin")
        self.assertEqual(normalize_faculty_token("Khoa Công nghệ thông tin"), "Khoa Công nghệ Thông tin")
        self.assertEqual(normalize_faculty_token("ĐTVT"), "Khoa Điện tử - Viễn thông")
        self.assertEqual(normalize_faculty_token("SH-CNSH"), "Khoa Sinh học - Công nghệ Sinh học")
        self.assertIn("Khoa Công nghệ Thông tin", ALLOWED_FACULTIES)

        self.assertEqual(normalize_school_token("ĐHKHTN"), "HCMUS")
        self.assertEqual(normalize_school_token("Trường Đại học Khoa học tự nhiên, ĐHQG-HCM"), "HCMUS")
        self.assertEqual(normalize_school_token("uit"), "UIT")
        self.assertIn("HCMUS", ALLOWED_SCHOOLS)

    def test_conservative_inference_for_real_audience_samples(self) -> None:
        # Cohort + Faculty together
        schools_1, facs_1, open_1 = infer_eligibility_from_audience(
            ["tân sinh viên K26 khoa Công nghệ thông tin"]
        )
        self.assertEqual(schools_1, [])
        self.assertEqual(facs_1, ["Khoa Công nghệ Thông tin"])
        self.assertFalse(open_1)

        # Specific university + VNU-HCM parent -> drops redundant VNU-HCM
        schools_2, facs_2, open_2 = infer_eligibility_from_audience(
            ["Sinh viên Trường Đại học Khoa học tự nhiên, ĐHQG-HCM", "sinh viên"]
        )
        self.assertEqual(schools_2, ["HCMUS"])
        self.assertEqual(facs_2, [])
        self.assertFalse(open_2)

        # Open to outside schools -> must NOT lock to UEL
        schools_3, facs_3, open_3 = infer_eligibility_from_audience(
            ["sinh viên UEL", "sinh viên các trường ngoài"]
        )
        self.assertEqual(schools_3, [])
        self.assertEqual(facs_3, [])
        self.assertTrue(open_3)

        # Open to interested students ("sinh viên quan tâm đến ...") -> must NOT lock to CNTT
        schools_4, facs_4, open_4 = infer_eligibility_from_audience(
            [
                "Sinh viên ngành Công nghệ thông tin",
                "Khoa học máy tính",
                "sinh viên quan tâm đến Blockchain, Web3 và Fintech",
            ]
        )
        self.assertEqual(schools_4, [])
        self.assertEqual(facs_4, [])
        self.assertTrue(open_4)

        # UIT university name must NOT trigger HCMUS "Khoa Công nghệ Thông tin"
        schools_5, facs_5, open_5 = infer_eligibility_from_audience(
            ["Trường Đại học Công nghệ Thông tin (UIT)"]
        )
        self.assertEqual(schools_5, ["UIT"])
        self.assertEqual(facs_5, [])
        self.assertFalse(open_5)

    def test_assess_user_eligibility_matrix(self) -> None:
        # VNU-HCM allows HCMUS
        res_vnu = assess_user_eligibility(["VNU-HCM"], [], user_school="HCMUS", user_faculty="Khoa Công nghệ Thông tin")
        self.assertEqual(res_vnu["status"], "eligible")

        # UEL excludes HCMUS
        res_uel = assess_user_eligibility(["UEL"], [], user_school="HCMUS", user_faculty="Khoa Công nghệ Thông tin")
        self.assertEqual(res_uel["status"], "ineligible")
        self.assertIn("UEL", res_uel["reason"])

        # Faculty restriction: mismatches user_faculty, matches identical user_faculty, open if user_faculty unknown
        res_mismatch = assess_user_eligibility(
            ["HCMUS"],
            ["Khoa Vật lý - Vật lý Kỹ thuật"],
            user_school="HCMUS",
            user_faculty="Khoa Công nghệ Thông tin",
        )
        self.assertEqual(res_mismatch["status"], "ineligible")
        self.assertEqual(
            assess_user_eligibility(
                ["HCMUS"],
                ["Khoa Vật lý - Vật lý Kỹ thuật"],
                user_school="HCMUS",
                user_faculty="Khoa Vật lý - Vật lý Kỹ thuật",
            )["status"],
            "eligible",
        )
        self.assertEqual(
            assess_user_eligibility(
                ["HCMUS"],
                ["Khoa Vật lý - Vật lý Kỹ thuật"],
                user_school="HCMUS",
                user_faculty=None,
            )["status"],
            "eligible",
        )


class TestExtractionAndDeduplicatorEligibility(unittest.TestCase):
    def test_heuristics_sanitizes_and_falls_back_conservatively(self) -> None:
        item = RawIngestionItem.from_scraped_post(
            {
                "post_id": "fb_elig_1",
                "content": (
                    "THÔNG BÁO HỘI THẢO CHUYÊN ĐỀ\n"
                    "Thời gian: 09:00 ngày 20/11/2026 tại Cơ sở Nguyễn Văn Cừ.\n"
                    "Đối tượng: Sinh viên Khoa Công nghệ thông tin Trường ĐH KHTN.\n"
                    "Đăng ký trước 18/11/2026."
                ),
                "post_url": "https://www.facebook.com/fit.hcmus/posts/999111",
            },
            fanpage_name="Đoàn Khoa CNTT HCMUS",
        )
        # Case A: LLM returns aliases -> normalized to canonical tokens
        draft_llm = sanitize_and_enrich_draft(
            {
                "classification": "new_event",
                "title": "Hội thảo chuyên đề CNTT",
                "event_start_datetime": "2026-11-20T09:00:00+07:00",
                "reg_end_datetime": "2026-11-18T23:59:00+07:00",
                "target_audience": ["Sinh viên Khoa Công nghệ thông tin"],
                "eligible_schools": ["ĐHKHTN"],
                "eligible_faculties": ["FIT"],
            },
            item,
            "llm",
        )
        self.assertEqual(draft_llm.eligible_schools, ["HCMUS"])
        self.assertEqual(draft_llm.eligible_faculties, ["Khoa Công nghệ Thông tin"])
        payload = draft_llm.to_event_db_payload()
        self.assertEqual(payload["eligible_schools"], ["HCMUS"])
        self.assertEqual(payload["eligible_faculties"], ["Khoa Công nghệ Thông tin"])

        # Case B: LLM omits new fields -> fallback derives from target_audience
        draft_fallback = sanitize_and_enrich_draft(
            {
                "classification": "new_event",
                "title": "Hội thảo chuyên đề CNTT",
                "event_start_datetime": "2026-11-20T09:00:00+07:00",
                "target_audience": ["Sinh viên K26 Khoa Công nghệ thông tin"],
            },
            item,
            "heuristic",
        )
        self.assertEqual(draft_fallback.eligible_faculties, ["Khoa Công nghệ Thông tin"])

    def test_deduplicator_persists_and_merges_eligibility_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            DRLDatabaseManager.reset_instance()
            db = DRLDatabaseManager(db_path=Path(tmpdir) / "dedup_elig.db")
            try:
                item = RawIngestionItem.from_scraped_post(
                    {
                        "post_id": "fb_dedup_1",
                        "content": "Ngày hội Học thuật FIT\nThời gian: 08:00 22/11/2026.",
                        "post_url": "https://www.facebook.com/fit.hcmus/posts/12345",
                    },
                    fanpage_name="Đoàn Khoa CNTT",
                )
                draft1 = sanitize_and_enrich_draft(
                    {
                        "classification": "new_event",
                        "title": "Ngày hội Học thuật FIT 2026",
                        "event_start_datetime": "2026-11-22T08:00:00+07:00",
                        "target_audience": ["Sinh viên Khoa Công nghệ thông tin"],
                        "eligible_schools": [],
                        "eligible_faculties": ["FIT"],
                    },
                    item,
                    "llm",
                )
                action1, eid1, _, _ = persist_extracted_draft(db, draft1, item)
                self.assertEqual(action1, "created")
                self.assertIsNotNone(eid1)

                # Update post adds school restriction & second faculty
                draft2 = sanitize_and_enrich_draft(
                    {
                        "classification": "event_update",
                        "title": "Ngày hội Học thuật FIT 2026",
                        "event_start_datetime": "2026-11-22T08:00:00+07:00",
                        "target_audience": ["Sinh viên HCMUS Khoa CNTT và Khoa Toán - Tin học"],
                        "eligible_schools": ["HCMUS"],
                        "eligible_faculties": ["Khoa Toán - Tin học"],
                    },
                    item,
                    "llm",
                )
                action2, eid2, _, _ = persist_extracted_draft(db, draft2, item)
                self.assertIn(action2, ("updated", "duplicate"))
                self.assertEqual(eid2, eid1)

                row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (eid1,), table="events")
                self.assertEqual(decode_json_list(row["eligible_schools"], []), ["HCMUS"])
                self.assertEqual(
                    set(decode_json_list(row["eligible_faculties"], [])),
                    {"Khoa Công nghệ Thông tin", "Khoa Toán - Tin học"},
                )
            finally:
                db.close_connection()
                DRLDatabaseManager.reset_instance()


class TestDatabaseMigrationAndBackfill(unittest.TestCase):
    def test_legacy_migration_postgres_ddl_and_backfill(self) -> None:
        pg_events = {name for name, _ in EXPECTED_NEW_COLUMNS_POSTGRES["events"]}
        pg_users = {name for name, _ in EXPECTED_NEW_COLUMNS_POSTGRES["users"]}
        self.assertTrue({"eligible_schools", "eligible_faculties"}.issubset(pg_events))
        self.assertIn("faculty", pg_users)

        pg_ddl = "\n".join(SCHEMA_STATEMENTS_POSTGRES)
        for col in ("eligible_schools", "eligible_faculties", "faculty"):
            self.assertIn(col, pg_ddl)

        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_path = Path(tmpdir) / "legacy_elig.db"
            raw = sqlite3.connect(legacy_path)
            raw.executescript(
                """
                CREATE TABLE rubric (
                    school_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    school_name TEXT,
                    max_credit TEXT NOT NULL DEFAULT '[20, 20, 20, 20, 20]'
                );
                CREATE TABLE events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
                    target_audience TEXT,
                    is_online BOOLEAN NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    category TEXT,
                    min_credit INTEGER
                );
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT UNIQUE,
                    credits TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]'
                );
                CREATE TABLE event_subscription (
                    user_id TEXT NOT NULL,
                    event_id INTEGER NOT NULL,
                    role TEXT,
                    status TEXT,
                    credit INTEGER,
                    other_awards TEXT,
                    PRIMARY KEY (user_id, event_id)
                );
                CREATE TABLE fanpages (
                    fanpage_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fanpage_name TEXT
                );
                CREATE TABLE notifications (
                    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    type TEXT,
                    content TEXT,
                    event_id INTEGER
                );
                INSERT INTO events (title, target_audience) VALUES
                    ('Chào đón K26 CNTT', '["tân sinh viên K26 khoa Công nghệ thông tin"]'),
                    ('Talkshow Blockchain', '["Sinh viên ngành Công nghệ thông tin", "sinh viên quan tâm đến Blockchain"]'),
                    ('Ngày hội UEL', '["sinh viên UEL"]');
                """
            )
            raw.commit()
            raw.close()

            DRLDatabaseManager.reset_instance()
            db = DRLDatabaseManager(db_path=legacy_path)
            try:
                updated_rows = backfill_missing_eligibility(db)
                self.assertEqual(updated_rows, 2)

                rows = {r["title"]: r for r in db.fetch_all("SELECT * FROM events;", table="events")}
                self.assertEqual(
                    decode_json_list(rows["Chào đón K26 CNTT"]["eligible_faculties"], []),
                    ["Khoa Công nghệ Thông tin"],
                )
                self.assertEqual(
                    decode_json_list(rows["Talkshow Blockchain"]["eligible_faculties"], []),
                    [],
                )
                self.assertEqual(
                    decode_json_list(rows["Ngày hội UEL"]["eligible_schools"], []),
                    ["UEL"],
                )
            finally:
                db.close_connection()
                DRLDatabaseManager.reset_instance()


class TestAdapterAndP5AudienceFilter(unittest.TestCase):
    def test_parse_target_audience_cohort_and_faculty_and_p5_f4(self) -> None:
        ta = parse_target_audience_list(["tân sinh viên K26 khoa Công nghệ thông tin"])
        self.assertEqual(ta.cohorts, ["K26"])
        self.assertEqual(ta.faculties, ["Khoa Công nghệ Thông tin"])
        self.assertFalse(ta.all_students)

        ev_norm = db_row_to_event_normalized(
            {
                "event_id": 101,
                "title": "Hội thảo Khoa Vật lý",
                "event_start_datetime": "2026-11-20T09:00:00+07:00",
                "event_end_datetime": "2026-11-20T11:00:00+07:00",
                "reg_end_datetime": "2026-11-19T23:59:00+07:00",
                "is_online": True,
                "target_audience": ["Sinh viên Khoa Vật lý"],
                "eligible_schools": ["HCMUS"],
                "eligible_faculties": ["Khoa Vật lý - Vật lý Kỹ thuật"],
            }
        )
        self.assertEqual(ev_norm.target_audience.schools, ["HCMUS"])
        self.assertEqual(ev_norm.target_audience.faculties, ["Khoa Vật lý - Vật lý Kỹ thuật"])

        ref_now = datetime(2026, 11, 1, 8, 0, tzinfo=UTC7_TIMEZONE)
        calc = CreditCalculator()
        hard_filter = HardConstraintFilter()
        sched = DemoScheduleProvider.from_preset("light_schedule")

        # User in CNTT (using shorthand alias "CNTT") at HCMUS
        profile_cntt = DemoUserProfile(
            user_id="u_cntt",
            school="HCMUS",
            faculty="CNTT",
            cohort="K25",
            current_by_group={"C1": 0.0, "C2": 0.0, "C3": 0.0, "C4": 0.0, "C5": 0.0},
            reference_now=ref_now.isoformat(),
        )
        ledger = calc.build_ledger_from_group_totals(profile_cntt.current_by_group)

        ev_cntt_match = EventNormalized(
            event_id="e_cntt",
            title="Workshop AI",
            start_datetime="2026-11-21T14:00:00+07:00",
            end_datetime="2026-11-21T16:00:00+07:00",
            reg_end_datetime="2026-11-20T23:59:00+07:00",
            online_mode="online",
            target_audience=TargetAudienceStructured(
                schools=["HCMUS"],
                faculties=["Khoa Công nghệ Thông tin"],
                all_students=False,
            ),
        )
        ev_uit_only = EventNormalized(
            event_id="e_uit",
            title="UIT Hackathon",
            start_datetime="2026-11-22T14:00:00+07:00",
            end_datetime="2026-11-22T16:00:00+07:00",
            reg_end_datetime="2026-11-21T23:59:00+07:00",
            online_mode="online",
            target_audience=TargetAudienceStructured(
                schools=["UIT"],
                faculties=[],
                all_students=False,
            ),
        )
        candidates = [
            RecommendationCandidateInput(
                event=ev,
                classification={"status": "PREDICTED", "predicted_group_id": "C1", "predicted_criterion_ref": "1.9"},
            )
            for ev in (ev_norm, ev_cntt_match, ev_uit_only)
        ]
        report = hard_filter.filter_candidates(
            candidates,
            profile=profile_cntt,
            schedule_provider=sched,
            credit_provider=calc,
            ledger=ledger,
            reference_now=ref_now,
        )
        eligible_ids = [c.event.event_id for c in report.eligible]
        dropped_codes = {d.event.event_id: [r.code for r in d.reasons] for d in report.dropped}
        self.assertEqual(eligible_ids, ["e_cntt"])
        self.assertIn("audience_mismatch", dropped_codes["db_101"])
        self.assertIn("audience_mismatch", dropped_codes["e_uit"])


class TestEligibilityFastAPIRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_elig_api.db"
        DRLDatabaseManager.reset_instance()
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "U_ELIG",
                "username": "sv_elig",
                "school_id": 1,
                "faculty": "Khoa Công nghệ Thông tin",
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [5, 0, 0, 0, 0],
            },
            raise_on_error=True,
        )
        self.active_user = User(user_id="U_ELIG", username="sv_elig", school_id=1)
        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.include_router(admin_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user
        self.app.dependency_overrides[admin_ctrl.require_admin] = lambda: None

    def tearDown(self) -> None:
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self._tmpdir.cleanup()

    def test_profile_discover_and_admin_eligibility_endpoints(self) -> None:
        ev_open = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Hiến máu toàn trường",
                    "category": "3",
                    "min_credit": 5,
                    "target_audience": ["Toàn thể sinh viên"],
                    "eligible_schools": [],
                    "eligible_faculties": [],
                    "event_start_datetime": "2026-12-15T08:00:00+07:00",
                    "event_end_datetime": "2026-12-15T16:00:00+07:00",
                    "semester": "HK1, 26-27",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )
        ev_phys = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Seminar Vật lý lượng tử",
                    "category": "1",
                    "min_credit": 4,
                    "target_audience": ["Sinh viên Khoa Vật lý"],
                    "eligible_schools": ["HCMUS"],
                    "eligible_faculties": ["Khoa Vật lý - Vật lý Kỹ thuật"],
                    "event_start_datetime": "2026-12-16T08:00:00+07:00",
                    "event_end_datetime": "2026-12-16T11:00:00+07:00",
                    "semester": "HK1, 26-27",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )
        ev_uel = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Cuộc thi Kinh tế UEL",
                    "category": "1",
                    "min_credit": 4,
                    "target_audience": ["Sinh viên UEL"],
                    "eligible_schools": ["UEL"],
                    "eligible_faculties": [],
                    "event_start_datetime": "2026-12-17T08:00:00+07:00",
                    "event_end_datetime": "2026-12-17T11:00:00+07:00",
                    "semester": "HK1, 26-27",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )

        with (
            patch("database.get_drl_db", return_value=self.db),
            patch("src.backend.client_controller.get_drl_db", return_value=self.db),
            patch("src.backend.admin_controller.invalidate_prototype_event_cache"),
            patch("src.backend.admin_controller.sync_all_event_folders"),
        ):
            client = TestClient(self.app)

            # 1. Discover default returns all events with eligibility metadata annotated
            disc_all = client.post("/api/client/discover", json={"include_ended": True})
            self.assertEqual(disc_all.status_code, 200)
            by_id = {e["event_id"]: e for e in disc_all.json()["events"]}
            self.assertEqual(by_id[ev_open]["eligibility_status"], "eligible")
            self.assertFalse(by_id[ev_open]["is_audience_restricted"])
            self.assertEqual(by_id[ev_phys]["eligibility_status"], "ineligible")
            self.assertTrue(by_id[ev_phys]["is_audience_restricted"])
            self.assertEqual(by_id[ev_uel]["eligibility_status"], "ineligible")

            # 2. eligible_only=True excludes ev_phys and ev_uel
            disc_elig = client.post("/api/client/discover", json={"include_ended": True, "eligible_only": True})
            self.assertEqual(disc_elig.status_code, 200)
            self.assertEqual([e["event_id"] for e in disc_elig.json()["events"]], [ev_open])

            # 3. faculty_filter selects ev_open + ev_phys for Physics student
            disc_phys = client.post(
                "/api/client/discover",
                json={"include_ended": True, "faculty_filter": "Khoa Vật lý - Vật lý Kỹ thuật"},
            )
            self.assertEqual(disc_phys.status_code, 200)
            self.assertEqual({e["event_id"] for e in disc_phys.json()["events"]}, {ev_open, ev_phys})

            # 4. school_filter="UIT" sees open event only (not UEL-only or HCMUS-Physics)
            disc_uit = client.post(
                "/api/client/discover",
                json={"include_ended": True, "school_filter": "UIT"},
            )
            self.assertEqual(disc_uit.status_code, 200)
            self.assertEqual([e["event_id"] for e in disc_uit.json()["events"]], [ev_open])

            # 5. PATCH /api/client/profile validates and updates faculty
            bad_prof = client.patch("/api/client/profile", json={"faculty": "Khoa Khong Ton Tai"})
            self.assertEqual(bad_prof.status_code, 400)
            ok_prof = client.patch("/api/client/profile", json={"faculty": "Vật lý"})
            self.assertEqual(ok_prof.status_code, 200)
            self.assertEqual(ok_prof.json()["user"]["faculty"], "Khoa Vật lý - Vật lý Kỹ thuật")
            cleared = client.patch("/api/client/profile", json={"faculty": ""})
            self.assertEqual(cleared.status_code, 200)
            self.assertIsNone(cleared.json()["user"]["faculty"])

            # 6. Admin PATCH /api/admin/events/{id} validates unknown values and preserves category on partial update
            bad_adm = client.patch(f"/api/admin/events/{ev_open}", json={"eligible_schools": ["UNKNOWN_SCHOOL"]})
            self.assertEqual(bad_adm.status_code, 400)
            ok_adm = client.patch(
                f"/api/admin/events/{ev_open}",
                json={"eligible_schools": ["ĐHKHTN"], "eligible_faculties": ["FIT"]},
            )
            self.assertEqual(ok_adm.status_code, 200)
            body = ok_adm.json()
            self.assertEqual(body["category"], "3")
            self.assertEqual(body["min_credit"], 5)
            self.assertEqual(body["eligible_schools"], ["HCMUS"])
            self.assertEqual(body["eligible_faculties"], ["Khoa Công nghệ Thông tin"])


if __name__ == "__main__":
    unittest.main()
