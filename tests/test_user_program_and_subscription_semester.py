"""Tests for per-user training program (`de_an` vs `dai_tra`) and per-user `event_subscription.semester`."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth import require_current_user
from database.drl_db_manager import (
    DRLDatabaseManager,
    PROGRAM_DAI_TRA,
    PROGRAM_DE_AN,
    infer_semester_end_datetime,
    infer_semester_label,
    normalize_program,
    parse_program_strict,
)
from database.models import User
from src.backend import client_controller as client_ctrl


class UserProgramAndSubscriptionSemesterTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_program_sem.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.initialize_schema()

        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
            or_replace=True,
            raise_on_error=True,
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "u_dean",
                "username": "sv_dean",
                "password": "x",
                "school_id": 1,
                "start_year": 2025,
                # omit program -> defaults to 'de_an'
            },
            or_replace=True,
            raise_on_error=True,
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "u_daitra",
                "username": "sv_daitra",
                "password": "x",
                "school_id": 1,
                "start_year": 2025,
                "program": "dai_tra",
            },
            or_replace=True,
            raise_on_error=True,
        )

        self.active_user = User(user_id="u_dean", username="sv_dean", school_id=1, program="de_an")
        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user

    def tearDown(self) -> None:
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        try:
            self._tmpdir.cleanup()
        except PermissionError:
            pass

    def test_semester_boundaries_de_an_and_dai_tra(self) -> None:
        # Đề án (3 học kỳ/năm) - unchanged
        self.assertEqual(infer_semester_label("2026-09-15T10:00:00+07:00", PROGRAM_DE_AN), "HK3, 25-26")
        self.assertEqual(infer_semester_label("2026-09-16T08:00:00+07:00", PROGRAM_DE_AN), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2026-12-31T23:59:00+07:00", PROGRAM_DE_AN), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2027-01-01T08:00:00+07:00", PROGRAM_DE_AN), "HK2, 26-27")
        self.assertEqual(infer_semester_label("2027-05-15T17:00:00+07:00", PROGRAM_DE_AN), "HK2, 26-27")
        self.assertEqual(infer_semester_label("2027-05-16T08:00:00+07:00", PROGRAM_DE_AN), "HK3, 26-27")

        # Đại trà (2 học kỳ/năm): HK1 = 15 Sep – 31 Jan next year; HK2 = 01 Feb – 14 Sep
        self.assertEqual(infer_semester_label("2026-09-14T23:59:00+07:00", PROGRAM_DAI_TRA), "HK2, 25-26")
        self.assertEqual(infer_semester_label("2026-09-15T00:00:00+07:00", PROGRAM_DAI_TRA), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2026-12-31T23:59:00+07:00", PROGRAM_DAI_TRA), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2027-01-01T08:00:00+07:00", PROGRAM_DAI_TRA), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2027-01-31T23:59:00+07:00", PROGRAM_DAI_TRA), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2027-02-01T00:00:00+07:00", PROGRAM_DAI_TRA), "HK2, 26-27")
        self.assertEqual(infer_semester_label("2027-06-15T10:00:00+07:00", PROGRAM_DAI_TRA), "HK2, 26-27")
        self.assertEqual(infer_semester_label("2027-09-14T23:59:00+07:00", PROGRAM_DAI_TRA), "HK2, 26-27")
        self.assertEqual(infer_semester_label("2027-09-15T08:00:00+07:00", PROGRAM_DAI_TRA), "HK1, 27-28")

        # End datetimes
        self.assertEqual(infer_semester_end_datetime("HK1, 26-27", PROGRAM_DE_AN), "2026-12-31T23:59:00+07:00")
        self.assertEqual(infer_semester_end_datetime("HK1, 26-27", PROGRAM_DAI_TRA), "2027-01-31T23:59:00+07:00")
        self.assertEqual(infer_semester_end_datetime("HK2, 26-27", PROGRAM_DAI_TRA), "2027-09-14T23:59:00+07:00")

        # Program normalization
        self.assertEqual(normalize_program(None), PROGRAM_DE_AN)
        self.assertEqual(normalize_program("Đại trà"), PROGRAM_DAI_TRA)
        self.assertEqual(normalize_program("Đề án"), PROGRAM_DE_AN)
        self.assertIsNone(parse_program_strict("invalid_program"))

    def test_schema_moved_semester_to_event_subscription_and_added_user_program(self) -> None:
        ev_cols = {c["name"] for c in self.db.get_table_schema("events")}
        user_cols = {c["name"] for c in self.db.get_table_schema("users")}
        sub_cols = {c["name"] for c in self.db.get_table_schema("event_subscription")}

        self.assertNotIn("semester", ev_cols)
        self.assertIn("program", user_cols)
        self.assertIn("semester", sub_cols)

        u_dean = self.db.fetch_one("SELECT program FROM users WHERE user_id = ?;", ("u_dean",))
        self.assertEqual(u_dean["program"], "de_an")

    def test_per_user_subscription_semester_and_recalculation_on_program_change(self) -> None:
        # Event in Jan 2027: HK2, 26-27 for de_an; HK1, 26-27 for dai_tra
        eid_jan = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Hội thảo tháng 1",
                    "category": "1.6",
                    "min_credit": 5,
                    "event_start_datetime": "2027-01-15T09:00:00+07:00",
                    "event_end_datetime": "2027-01-15T11:00:00+07:00",
                },
                raise_on_error=True,
            )
        )
        # Event in Jun 2026: HK3, 25-26 for de_an; HK2, 25-26 for dai_tra
        eid_jun = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Chiến dịch Mùa hè Xanh",
                    "category": "4.3",
                    "min_credit": 10,
                    "event_start_datetime": "2026-06-20T08:00:00+07:00",
                    "event_end_datetime": "2026-06-20T17:00:00+07:00",
                },
                raise_on_error=True,
            )
        )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            client = TestClient(self.app)

            # 1) u_dean subscribes to both events
            self.active_user = User(user_id="u_dean", username="sv_dean", school_id=1, program="de_an")
            self.assertEqual(client.post("/api/client/subscriptions", json={"event_id": eid_jan}).status_code, 200)
            self.assertEqual(client.post("/api/client/subscriptions", json={"event_id": eid_jun}).status_code, 200)

            # 2) u_daitra subscribes to the same Jan event
            self.active_user = User(user_id="u_daitra", username="sv_daitra", school_id=1, program="dai_tra")
            self.assertEqual(client.post("/api/client/subscriptions", json={"event_id": eid_jan}).status_code, 200)

            # Verify different semesters for the SAME event across two users!
            row_dean_jan = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid_jan),
            )
            row_dean_jun = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid_jun),
            )
            row_dt_jan = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_daitra", eid_jan),
            )
            self.assertEqual(row_dean_jan["semester"], "HK2, 26-27")
            self.assertEqual(row_dean_jun["semester"], "HK3, 25-26")
            self.assertEqual(row_dt_jan["semester"], "HK1, 26-27")

            # 3) Switch u_dean's program from de_an -> dai_tra via PATCH /api/client/profile
            self.active_user = User(user_id="u_dean", username="sv_dean", school_id=1, program="de_an")
            res_patch = client.patch("/api/client/profile", json={"program": "dai_tra"})
            self.assertEqual(res_patch.status_code, 200)
            dash = res_patch.json()
            self.assertEqual(dash["user"]["program"], "dai_tra")
            self.assertFalse(any(s.startswith("HK3") for s in dash["semesters"]))

            # Verify u_dean's event_subscription rows were automatically recalculated!
            row_dean_jan_after = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid_jan),
            )
            row_dean_jun_after = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid_jun),
            )
            self.assertEqual(row_dean_jan_after["semester"], "HK1, 26-27")
            self.assertEqual(row_dean_jun_after["semester"], "HK2, 25-26")

            # Filter /api/client/subscriptions by HK1, 26-27 -> now includes eid_jan!
            res_sub = client.get("/api/client/subscriptions", params={"semester": "HK1, 26-27"})
            self.assertEqual(res_sub.status_code, 200)
            sub_eids = [s["event_id"] for s in res_sub.json()["subscriptions"]]
            self.assertEqual(sub_eids, [eid_jan])

            # 4) Switch back to de_an -> recalculates back!
            res_back = client.patch("/api/client/profile", json={"program": "de_an"})
            self.assertEqual(res_back.status_code, 200)
            row_dean_jan_back = self.db.fetch_one(
                "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid_jan),
            )
            self.assertEqual(row_dean_jan_back["semester"], "HK2, 26-27")

            # 5) Invalid program returns 400
            res_bad = client.patch("/api/client/profile", json={"program": "unknown_program"})
            self.assertEqual(res_bad.status_code, 400)

    def test_frontend_profile_has_program_selector(self) -> None:
        html = Path("src/frontend/client.html").read_text(encoding="utf-8")
        js = Path("src/frontend/client.js").read_text(encoding="utf-8")
        self.assertIn('id="setProgramBtns"', html)
        self.assertIn("Chương trình đào tạo", html)
        self.assertIn("Đề án (3 học kỳ/năm)", js)
        self.assertIn("Đại trà (2 học kỳ/năm)", js)
        self.assertIn("dai_tra", js)

    def test_multi_role_checkbox_subscription_create_and_delete(self) -> None:
        es_schema = self.db.get_table_schema("event_subscription")
        es_pks = [r["name"] for r in es_schema if int(r["pk"] or 0) > 0]
        self.assertEqual(es_pks, ["user_id", "event_id", "role"])

        eid = int(
            self.db.insert_record(
                "events",
                {
                    "title": "Ngày hội Khoa học Công nghệ",
                    "category": "1.6",
                    "min_credit": 5,
                    "event_start_datetime": "2026-12-10T08:00:00+07:00",
                    "event_end_datetime": "2026-12-10T17:00:00+07:00",
                },
                raise_on_error=True,
            )
        )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            client = TestClient(self.app)
            self.active_user = User(user_id="u_dean", username="sv_dean", school_id=1, program="de_an")

            # 1) Subscribe with 2 roles -> creates 2 records in event_subscription
            r_sub = client.post(
                "/api/client/subscriptions",
                json={"event_id": eid, "roles": ["participant", "collaborator"], "status": "registered"},
            )
            self.assertEqual(r_sub.status_code, 200)
            rows = self.db.fetch_all(
                "SELECT role, status FROM event_subscription WHERE user_id = ? AND event_id = ? ORDER BY role;",
                ("u_dean", eid),
            )
            self.assertEqual([r["role"] for r in rows], ["collaborator", "participant"])

            # 2) Save roles with participant + host (deselect collaborator, add host) -> deletes collaborator, creates host
            r_upd = client.patch(
                f"/api/client/subscriptions/{eid}",
                json={"roles": ["participant", "host"]},
            )
            self.assertEqual(r_upd.status_code, 200)
            rows2 = self.db.fetch_all(
                "SELECT role, status FROM event_subscription WHERE user_id = ? AND event_id = ? ORDER BY role;",
                ("u_dean", eid),
            )
            self.assertEqual([r["role"] for r in rows2], ["host", "participant"])

            # 3) Deselect all roles -> deletes all subscription records for this event
            r_clear = client.patch(
                f"/api/client/subscriptions/{eid}",
                json={"roles": []},
            )
            self.assertEqual(r_clear.status_code, 200)
            self.assertTrue(r_clear.json().get("removed"))
            rows3 = self.db.fetch_all(
                "SELECT role FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_dean", eid),
            )
            self.assertEqual(rows3, [])

    def test_frontend_progress_pet_climb_read_and_role_checkboxes(self) -> None:
        html = Path("src/frontend/client.html").read_text(encoding="utf-8")
        js = Path("src/frontend/client.js").read_text(encoding="utf-8")
        # Apple-eating removed from progress page
        self.assertNotIn("prop_apple.png", js)
        self.assertNotIn("hist-apple-icon", js)
        self.assertNotIn("hist_eat_apple", js)
        # Climbing + book-reading animation with estimated-credit message added
        self.assertIn("hist_climb_read", js)
        self.assertIn("data-done-before-end", js)
        self.assertIn("Điểm dự tính (chưa qua thời gian kết thúc)", js)
        # Role selection checkboxes + Save button present
        self.assertIn('id="detailRoleCheckboxes"', html)
        self.assertIn('id="detailSaveRolesBtn"', html)
        self.assertIn('id="detailProgressSaveRolesBtn"', html)
        self.assertIn('role="checkbox"', html)
        self.assertIn("onDetailSaveRoles", js)


if __name__ == "__main__":
    unittest.main()
