"""Phase 2 tests for DB penalty columns, CRD/PRG/NTF sync, backend APIs, and UI contract."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import DRLDatabaseManager, now_iso_utc7
from database.drl_db_manager import (
    EXPECTED_NEW_COLUMNS_POSTGRES,
    SCHEMA_STATEMENTS_POSTGRES,
    UTC7_TIMEZONE,
)
from src.backend import admin_controller as admin_ctrl
from src.backend import client_controller as client_ctrl
from src.credit_calculation import (
    CreditCalculator,
    apply_subscription_penalty_for_status,
    finalize_completed_subscriptions,
    sync_user_penalty_points,
)
from src.credit_calculation.credit_calculator import infer_rubric_item
from src.model import User, require_current_user
from src.notification import NotificationType
from src.progress_tracking import check_user_progress


def _dt(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC7_TIMEZONE)


class TestPenaltySchemaAndMigration(unittest.TestCase):
    def test_fresh_schema_and_inplace_migration_include_penalty_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Check PostgreSQL definitions declare all 5 new columns
            pg_events = {name for name, _ in EXPECTED_NEW_COLUMNS_POSTGRES["events"]}
            pg_subs = {name for name, _ in EXPECTED_NEW_COLUMNS_POSTGRES["event_subscription"]}
            pg_users = {name for name, _ in EXPECTED_NEW_COLUMNS_POSTGRES["users"]}
            self.assertTrue({"is_mandatory", "penalty_credit"}.issubset(pg_events))
            self.assertIn("penalty_credit", pg_subs)
            self.assertTrue({"penalty_points", "manual_penalty"}.issubset(pg_users))

            pg_ddl = "\n".join(SCHEMA_STATEMENTS_POSTGRES)
            for col in ("is_mandatory", "penalty_credit", "penalty_points", "manual_penalty"):
                self.assertIn(col, pg_ddl)

            # 2. Simulate an older SQLite DB created BEFORE penalty columns existed
            legacy_db_path = Path(tmpdir) / "legacy.db"
            raw_conn = sqlite3.connect(legacy_db_path)
            raw_conn.executescript(
                """
                CREATE TABLE rubric (
                    school_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    school_name TEXT,
                    max_credit TEXT NOT NULL DEFAULT '[20, 20, 20, 20, 20]'
                );
                CREATE TABLE events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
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
                    fanpage_name TEXT,
                    number_of_events INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE notifications (
                    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    type TEXT,
                    content TEXT,
                    event_id INTEGER
                );
                """
            )
            raw_conn.commit()
            raw_conn.close()

            DRLDatabaseManager.reset_instance()
            db = DRLDatabaseManager(db_path=legacy_db_path)
            try:
                raw_chk = sqlite3.connect(legacy_db_path)
                try:
                    ev_cols = {r[1] for r in raw_chk.execute("PRAGMA table_info(events)").fetchall()}
                    user_cols = {r[1] for r in raw_chk.execute("PRAGMA table_info(users)").fetchall()}
                    sub_cols = {r[1] for r in raw_chk.execute("PRAGMA table_info(event_subscription)").fetchall()}
                finally:
                    raw_chk.close()

                self.assertTrue({"is_mandatory", "penalty_credit"}.issubset(ev_cols))
                self.assertTrue({"penalty_points", "manual_penalty"}.issubset(user_cols))
                self.assertIn("penalty_credit", sub_cols)

                # CHECK (<= 0) constraint blocks positive penalty_points
                db.insert_record("users", {"user_id": "u_chk", "username": "u_chk"}, raise_on_error=True)
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute_write(
                        "UPDATE users SET penalty_points = 5 WHERE user_id = ?;",
                        ("u_chk",),
                        raise_on_error=True,
                    )
            finally:
                db.close_connection()
                DRLDatabaseManager.reset_instance()


class TestPenaltyCRDAndPRG(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_penalty.db"
        DRLDatabaseManager.reset_instance()
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.school_id = int(
            self.db.insert_record(
                "rubric",
                {"school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
                raise_on_error=True,
            )
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "u_pen",
                "username": "sv_pen",
                "password": "pw",
                "email": "sv_pen@hcmus.edu.vn",
                "school_id": self.school_id,
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [10, 0, 5, 0, 0],
            },
            raise_on_error=True,
        )

    def tearDown(self) -> None:
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self._tmpdir.cleanup()

    def test_crd_infers_64_and_22_and_persists_penalty_columns(self) -> None:
        calc = CreditCalculator(db=self.db)
        self.assertTrue(calc.enable_item_2_2_penalty_link)

        ref_shcd, cat_shcd = infer_rubric_item({"title": "Tuần Sinh hoạt Công dân 2026"})
        self.assertEqual((ref_shcd, cat_shcd), ("6.4", None))

        # Elective workshops offering SHCD specialty credit must NOT classify as mandatory 6.4
        ref_elective_b, cat_elective_b = infer_rubric_item(
            {
                "title": 'Workshop "Đủ nắng hoa sẽ nở"',
                "description": (
                    "Sinh viên khoá 2024, 2025 tham gia được tính tích luỹ hoạt động chuyên đề B, "
                    "đợt sinh hoạt công dân – sinh viên đầu năm học 2026-2027."
                ),
                "format": ["workshop", "offline"],
            }
        )
        self.assertNotEqual(ref_elective_b, "6.4")
        self.assertNotEqual(cat_elective_b, None)

        ref_summer, _ = infer_rubric_item(
            {
                "title": "Trường hè FIT@HCMUS Summer School on Intelligent Agents",
                "award": "Xác nhận hoàn thành chuyên đề Sinh hoạt công dân",
                "format": ["workshop"],
            }
        )
        self.assertNotEqual(ref_summer, "6.4")

        ref_eval, cat_eval = infer_rubric_item({"title": "Khảo sát đánh giá môn học HK1"})
        self.assertEqual((ref_eval, cat_eval), ("2.2", 2))

        shcd_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Tuần Sinh hoạt Công dân đầu khóa 2026",
                    "description": "SHCD bắt buộc cho sinh viên K26.",
                    "category": None,
                    "min_credit": None,
                    "is_mandatory": False,
                    "penalty_credit": 0,
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )
        eval_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Đánh giá môn học học kỳ 1 năm học 2026-2027",
                    "description": "Sinh viên đánh giá hoạt động giảng dạy.",
                    "category": "2",
                    "min_credit": None,
                    "is_mandatory": False,
                    "penalty_credit": 0,
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )

        updated = calc.update_missing_min_credits()
        self.assertGreaterEqual(updated, 2)

        shcd_row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (shcd_id,), table="events")
        eval_row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (eval_id,), table="events")
        self.assertTrue(bool(shcd_row["is_mandatory"]))
        self.assertEqual(int(shcd_row["penalty_credit"]), -20)
        self.assertEqual(int(shcd_row["min_credit"]), 0)

        self.assertTrue(bool(eval_row["is_mandatory"]))
        self.assertEqual(int(eval_row["penalty_credit"]), -5)
        self.assertGreaterEqual(int(eval_row["min_credit"]), 0)

    def test_prg_warns_before_deadline_and_confirms_before_deducting(self) -> None:
        now_ts = now_iso_utc7()
        shcd_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Tuần Sinh hoạt Công dân 2026",
                    "description": "SHCD bắt buộc",
                    "category": None,
                    "min_credit": 0,
                    "is_mandatory": True,
                    "penalty_credit": -20,
                    "reg_start_datetime": "2026-10-01T08:00:00+07:00",
                    "reg_end_datetime": "2026-10-10T23:59:00+07:00",
                    "event_start_datetime": "2026-10-12T08:00:00+07:00",
                    "event_end_datetime": "2026-10-12T17:00:00+07:00",
                    "is_cancelled": False,
                    "created_at": now_ts,
                    "updated_at": now_ts,
                },
                raise_on_error=True,
            )
        )
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": "u_pen",
                "event_id": shcd_id,
                "role": "participant",
                "status": "registered",
            },
            raise_on_error=True,
        )

        # 1. Pre-deadline warning within 48h -> warning notification, 0 deduction
        res_warn = check_user_progress("u_pen", db=self.db, now_dt=_dt(2026, 10, 9, 10, 0))
        notifs = self.db.fetch_all(
            "SELECT * FROM notifications WHERE user_id = ? AND type = ?;",
            ("u_pen", NotificationType.MANDATORY_DEADLINE_WARNING),
            table="notifications",
        )
        self.assertEqual(len(notifs), 1)
        self.assertIn("20", notifs[0]["content"])
        self.assertEqual(len(res_warn.prompts), 0)
        u_after_warn = self.db.fetch_one("SELECT penalty_points FROM users WHERE user_id = ?;", ("u_pen",), table="users")
        self.assertEqual(int(u_after_warn["penalty_points"]), 0)

        # 2. Post-event deadline -> transitions registered -> in_progress & prompts, STILL 0 deduction until user confirms
        res_after = check_user_progress("u_pen", db=self.db, now_dt=_dt(2026, 10, 13, 9, 0))
        self.assertEqual(res_after.status_transitions.get(shcd_id), ("registered", "in_progress"))
        self.assertEqual(len(res_after.prompts), 1)
        prompt = res_after.prompts[0]
        self.assertEqual(prompt["prompt_type"], "confirm_completion")
        self.assertTrue(prompt["is_mandatory"])
        self.assertEqual(prompt["penalty_credit"], -20)
        self.assertEqual(prompt["applied_penalty"], 0)
        u_before_confirm = self.db.fetch_one("SELECT penalty_points FROM users WHERE user_id = ?;", ("u_pen",), table="users")
        self.assertEqual(int(u_before_confirm["penalty_points"]), 0)

        # 3. User confirms 'missed' -> updates status to 'missed', applies -20 penalty_credit & syncs users.penalty_points = -20
        self.db.update_records(
            "event_subscription",
            {"status": "missed"},
            {"user_id": "u_pen", "event_id": shcd_id},
        )
        sync_res = apply_subscription_penalty_for_status("u_pen", shcd_id, "missed", db=self.db)
        self.assertEqual(sync_res["penalty_points"], -20)
        sub_row = self.db.fetch_one(
            "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u_pen", shcd_id),
            table="event_subscription",
        )
        self.assertEqual(int(sub_row["penalty_credit"]), -20)

        # 4. Subsequent PRG check does NOT re-prompt endlessly once penalty is applied
        res_repeat = check_user_progress("u_pen", db=self.db, now_dt=_dt(2026, 10, 14, 9, 0))
        self.assertEqual(res_repeat.prompts, [])

        # 5. Flipping missed -> done clears penalty_credit and syncs penalty_points back to 0
        self.db.update_records(
            "event_subscription",
            {"status": "done", "credit": None},
            {"user_id": "u_pen", "event_id": shcd_id},
        )
        finalized = finalize_completed_subscriptions("u_pen", db=self.db)
        self.assertEqual(len(finalized), 1)
        u_restored = self.db.fetch_one("SELECT penalty_points FROM users WHERE user_id = ?;", ("u_pen",), table="users")
        sub_restored = self.db.fetch_one(
            "SELECT penalty_credit FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u_pen", shcd_id),
            table="event_subscription",
        )
        self.assertEqual(int(u_restored["penalty_points"]), 0)
        self.assertEqual(int(sub_restored["penalty_credit"]), 0)


class TestPenaltyFastAPIRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_penalty_api.db"
        DRLDatabaseManager.reset_instance()
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "U_PEN",
                "username": "sv_api_pen",
                "school_id": 1,
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [10, 0, 0, 0, 0],
            },
            raise_on_error=True,
        )
        self.active_user = User(user_id="U_PEN", username="sv_api_pen", school_id=1)
        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.include_router(admin_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user
        self.app.dependency_overrides[admin_ctrl.require_admin] = lambda: None

    def tearDown(self) -> None:
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self._tmpdir.cleanup()

    def test_client_and_admin_penalty_endpoints_end_to_end(self) -> None:
        eval_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Khảo sát sinh viên bắt buộc HK1",
                    "description": "Khảo sát sinh viên bắt buộc cuối kỳ (mục 2.3 / 6.1)",
                    "category": "2",
                    "min_credit": 5,
                    "is_mandatory": True,
                    "penalty_credit": -5,
                    "event_start_datetime": "2026-12-01T08:00:00+07:00",
                    "event_end_datetime": "2026-12-02T23:59:00+07:00",
                    "semester": "HK1, 26-27",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )

        with (
            patch("database.get_drl_db", return_value=self.db),
            patch("src.backend.client_controller.get_drl_db", return_value=self.db),
        ):
            client = TestClient(self.app)

            # 1. Subscribe ('registered') then mark 'done' -> credits [10, 5, 0, 0, 0], total_score = 15, penalty = 0
            sub_res = client.post("/api/client/subscriptions", json={"event_id": eval_id, "status": "registered"})
            self.assertEqual(sub_res.status_code, 200)
            done_res = client.patch(f"/api/client/subscriptions/{eval_id}", json={"status": "done"})
            self.assertEqual(done_res.status_code, 200)
            dash = done_res.json()["dashboard"]
            self.assertEqual(dash["user"]["credits"], [10, 5, 0, 0, 0])
            self.assertEqual(dash["summary"]["penalty_points"], 0)
            self.assertEqual(dash["summary"]["total_score"], 15)

            # 2. Flip 'done' -> 'missed': rolls back +5 in Mục 2 AND applies -5 penalty => total_score = 5
            miss_res = client.patch(f"/api/client/subscriptions/{eval_id}", json={"status": "missed"})
            self.assertEqual(miss_res.status_code, 200)
            dash_missed = miss_res.json()["dashboard"]
            self.assertEqual(dash_missed["user"]["credits"], [10, 0, 0, 0, 0])
            self.assertEqual(dash_missed["summary"]["event_penalty"], -5)
            self.assertEqual(dash_missed["summary"]["penalty_points"], -5)
            self.assertEqual(dash_missed["summary"]["total_score"], 5)

            # 3. GET /api/client/subscriptions reflects penalty_points = -5 & total_score = 5
            hist_res = client.get("/api/client/subscriptions")
            self.assertEqual(hist_res.status_code, 200)
            self.assertEqual(hist_res.json()["summary"]["penalty_points"], -5)
            self.assertEqual(hist_res.json()["summary"]["total_score"], 5)

            # 4. PATCH /api/client/profile accepts negative manual_penalty and rejects positive/bool
            bad_pos = client.patch("/api/client/profile", json={"manual_penalty": 5})
            self.assertEqual(bad_pos.status_code, 400)
            bad_bool = client.patch("/api/client/profile", json={"manual_penalty": True})
            self.assertEqual(bad_bool.status_code, 400)

            man_res = client.patch("/api/client/profile", json={"manual_penalty": -3})
            self.assertEqual(man_res.status_code, 200)
            dash_man = man_res.json()
            self.assertEqual(dash_man["summary"]["event_penalty"], -5)
            self.assertEqual(dash_man["summary"]["manual_penalty"], -3)
            self.assertEqual(dash_man["summary"]["penalty_points"], -8)
            self.assertEqual(dash_man["summary"]["total_score"], 2)

            # 5. Flip 'missed' -> 'done' restores Mục 2 (+5) and keeps only manual_penalty (-3) => total 12
            done_again = client.patch(f"/api/client/subscriptions/{eval_id}", json={"status": "done"})
            self.assertEqual(done_again.status_code, 200)
            dash_done2 = done_again.json()["dashboard"]
            self.assertEqual(dash_done2["user"]["credits"], [10, 5, 0, 0, 0])
            self.assertEqual(dash_done2["summary"]["event_penalty"], 0)
            self.assertEqual(dash_done2["summary"]["manual_penalty"], -3)
            self.assertEqual(dash_done2["summary"]["penalty_points"], -3)
            self.assertEqual(dash_done2["summary"]["total_score"], 12)

            # 6. DELETE subscription rolls back credits & syncs penalty
            del_res = client.delete(f"/api/client/subscriptions/{eval_id}")
            self.assertEqual(del_res.status_code, 200)
            dash_del = del_res.json()["dashboard"]
            self.assertEqual(dash_del["user"]["credits"], [10, 0, 0, 0, 0])
            self.assertEqual(dash_del["summary"]["total_score"], 7)

            # 7. Admin PATCH /api/admin/events/{id} updates is_mandatory & penalty_credit (rejects positive)
            with (
                patch("src.backend.admin_controller.invalidate_prototype_event_cache"),
                patch("src.backend.admin_controller.sync_all_event_folders", return_value={}),
            ):
                bad_adm = client.patch(f"/api/admin/events/{eval_id}", json={"penalty_credit": 10})
                self.assertEqual(bad_adm.status_code, 400)

                ok_adm = client.patch(
                    f"/api/admin/events/{eval_id}",
                    json={"category": "2.2", "min_credit": 4, "is_mandatory": True, "penalty_credit": -12},
                )
                self.assertEqual(ok_adm.status_code, 200)
                adm_json = ok_adm.json()
                self.assertTrue(adm_json["is_mandatory"])
                self.assertEqual(adm_json["penalty_credit"], -12)
                self.assertEqual(adm_json["min_credit"], 4)

            # Ensure sync_user_penalty_points matches final DB state
            synced = sync_user_penalty_points("U_PEN", db=self.db)
            self.assertEqual(synced["penalty_points"], -3)

    def test_cap_before_penalty_and_multirole_no_double_counting(self) -> None:
        from src.progress_tracking.tracker import compute_user_semester_score_projection

        # 1. Surplus category credits > 100 are capped to 100 BEFORE applying negative penalty
        calc = CreditCalculator(db=self.db)
        self.assertEqual(
            calc._compute_total_score_from_credits([30, 20, 25, 25, 30], [30, 20, 25, 25, 30], penalty_points=-20),
            80,
        )

        # 2. Multi-role missed mandatory event deducts penalty_credit (-20) ONCE, not -40
        shcd_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Tuần Sinh hoạt Công dân 2026",
                    "category": None,
                    "min_credit": 0,
                    "is_mandatory": True,
                    "penalty_credit": -20,
                    "event_start_datetime": "2026-10-10T08:00:00+07:00",
                    "event_end_datetime": "2026-10-10T11:00:00+07:00",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )
        # 3. Past event with participant=5 and host=10 credits
        multi_ev_id = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Hội thảo Nghiên cứu Khoa học 2026",
                    "category": "1.6",
                    "min_credit": 5,
                    "event_start_datetime": "2026-10-01T08:00:00+07:00",
                    "event_end_datetime": "2026-10-01T11:00:00+07:00",
                    "is_cancelled": False,
                },
                raise_on_error=True,
            )
        )

        with (
            patch("database.get_drl_db", return_value=self.db),
            patch("src.backend.client_controller.get_drl_db", return_value=self.db),
        ):
            client = TestClient(self.app)
            # Subscribe & mark missed with TWO roles on the mandatory event
            self.assertEqual(
                client.post(
                    "/api/client/subscriptions",
                    json={"event_id": shcd_id, "roles": ["participant", "host"], "status": "registered"},
                ).status_code,
                200,
            )
            miss_res = client.patch(f"/api/client/subscriptions/{shcd_id}", json={"status": "missed"})
            self.assertEqual(miss_res.status_code, 200)
            dash_m = miss_res.json()["dashboard"]
            self.assertEqual(dash_m["summary"]["event_penalty"], -20)
            self.assertEqual(dash_m["summary"]["penalty_points"], -20)

            u_row = self.db.fetch_one("SELECT * FROM users WHERE user_id = ?;", ("U_PEN",), table="users")
            proj = compute_user_semester_score_projection(
                u_row, semester_label="HK1, 26-27", program="de_an", db=self.db
            )
            self.assertEqual(proj["current_score"], 0)  # max(0, 10 + (-20))

            # Clean up missed SHCD rows and verify multi-role done + deselect host -> keeps participant (5)
            client.delete(f"/api/client/subscriptions/{shcd_id}")
            self.assertEqual(
                client.post(
                    "/api/client/subscriptions",
                    json={"event_id": multi_ev_id, "roles": ["participant", "host"], "status": "registered"},
                ).status_code,
                200,
            )
            done_multi = client.patch(f"/api/client/subscriptions/{multi_ev_id}", json={"status": "done"})
            self.assertEqual(done_multi.status_code, 200)
            # Participant (5) + Host (10) on same event caps at max role (10), NOT 15!
            self.assertEqual(done_multi.json()["dashboard"]["user"]["credits"][0], 20)

            # Deselecting host while keeping participant must adjust 10 -> 5 (credits[0]: 20 -> 15)
            drop_host = client.patch(
                f"/api/client/subscriptions/{multi_ev_id}",
                json={"roles": ["participant"]},
            )
            self.assertEqual(drop_host.status_code, 200)
            self.assertEqual(drop_host.json()["dashboard"]["user"]["credits"][0], 15)


if __name__ == "__main__":
    unittest.main()
