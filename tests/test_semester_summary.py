"""Tests for Semester Summary (`Tổng kết học kỳ`) scoring rules, DB persistence, and API endpoints."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import DRLDatabaseManager
from src.backend import client_controller as client_ctrl
from src.backend import page_controller as page_ctrl
from src.model import User, require_current_user


class SemesterSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_summary_test_"))
        self.db_path = self.tmp_dir / "test_summary.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.initialize_schema()

        self.db.insert_record(
            "rubric",
            {"school_id": 1, "school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "U1",
                "username": "student_one",
                "school_id": 1,
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [0, 0, 0, 0, 0],
            },
            raise_on_error=True,
        )

        self.active_user = User(user_id="U1", username="student_one", school_id=1)
        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.include_router(page_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # --- Deterministic Scoring Unit Tests (HCMUS 1028/QĐ-KHTN-CTSV) ---

    def test_smart_defaults_baseline_score(self) -> None:
        res = client_ctrl.compute_semester_summary({}, [0, 0, 0, 0, 0], [30, 20, 25, 25, 30])
        # 1.1 (+15) + 2.1 (+15) + 2.2 (+5) + 4.1 (+10) = 45
        self.assertEqual(res["capped_credits"], [15, 20, 0, 10, 0])
        self.assertEqual(res["deduction_points"], 0)
        self.assertEqual(res["total_score"], 45)
        self.assertEqual(res["rank_code"], "YEU")
        self.assertEqual(res["next_rank"]["rank_code"], "TRUNG_BINH")
        self.assertEqual(res["next_rank"]["points_needed"], 5)

    def test_gpa_scale_10_and_delta_and_c1_cap(self) -> None:
        res = client_ctrl.compute_semester_summary(
            {
                "gpa_scale": "10",
                "gpa": 8.6,
                "prev_gpa": 8.0,
                "maintained_excellent": False,
            },
            [5, 0, 15, 10, 0],
            [30, 20, 25, 25, 30],
        )
        # C1 raw: auto 5 + 1.1 (15) + 1.2 (10) + 1.4 (+0.6 -> 8) = 38 -> capped at 30
        self.assertEqual(res["gpa_points"], 10)
        self.assertEqual(res["gpa_delta_points"], 8)
        self.assertEqual(res["raw_credits"][0], 38)
        self.assertEqual(res["capped_credits"][0], 30)
        # Total: C1(30) + C2(20) + C3(15) + C4(20) + C5(0) = 85 -> Tốt
        self.assertEqual(res["total_score"], 85)
        self.assertEqual(res["rank_code"], "TOT")
        self.assertEqual(res["next_rank"]["rank_code"], "XUAT_SAC")
        self.assertEqual(res["next_rank"]["points_needed"], 5)

    def test_gpa_scale_4_conversion(self) -> None:
        res = client_ctrl.compute_semester_summary(
            {"gpa_scale": "4", "gpa": 3.6},
            [0, 0, 0, 0, 0],
            [30, 20, 25, 25, 30],
        )
        self.assertEqual(res["gpa_10"], 9.0)
        self.assertEqual(res["gpa_points"], 15)

    def test_policy_5_11_excluded_when_5_8_to_5_10_present(self) -> None:
        res = client_ctrl.compute_semester_summary(
            {"policy_poor_household": True, "policy_tuition_exemption": True},
            [0, 0, 0, 0, 0],
            [30, 20, 25, 25, 30],
        )
        # Only +10 from 5.10, NOT +20
        self.assertEqual(res["self_credits"][4], 10)
        self.assertTrue(any(w["code"] == "5.11_EXCLUDED" for w in res["warnings"]))

    def test_article8_discipline_caps_and_deductions(self) -> None:
        # High raw score (100) with reprimand -> -10 deduction (90) -> capped at 79 (Khá)
        res_rep = client_ctrl.compute_semester_summary(
            {
                "gpa": 9.2,
                "discipline_level": "reprimand",
                "class_exec_completed": True,
            },
            [10, 0, 25, 15, 20],
            [30, 20, 25, 25, 30],
        )
        self.assertEqual(res_rep["deduction_points"], -10)
        self.assertTrue(res_rep["article8_cap_applied"])
        self.assertEqual(res_rep["total_score"], 79)
        self.assertEqual(res_rep["rank_code"], "KHA")
        self.assertIsNone(res_rep["next_rank"])

        # Warning -> -20 deduction and cap at 64 (Trung bình)
        res_warn = client_ctrl.compute_semester_summary(
            {
                "gpa": 9.2,
                "discipline_level": "warning",
                "residence_declared": False,
            },
            [10, 0, 25, 15, 20],
            [30, 20, 25, 25, 30],
        )
        self.assertEqual(res_warn["deduction_points"], -35)
        self.assertTrue(res_warn["article8_cap_applied"])
        self.assertEqual(res_warn["total_score"], 64)
        self.assertEqual(res_warn["rank_code"], "TRUNG_BINH")

    # --- API Integration Tests ---

    def test_api_semester_summary_syncs_completed_events_and_persists(self) -> None:
        eid = self.db.insert_record(
            "events",
            {
                "title": "Chiến dịch Xuân Tình Nguyện",
                "category": "4.3",
                "min_credit": 10,
                "semester": "HK1, 26-27",
                "is_cancelled": False,
            },
            raise_on_error=True,
        )
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": "U1",
                "event_id": int(eid),
                "role": "participant",
                "status": "done",
                "credit": 10,
            },
            raise_on_error=True,
        )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            client = TestClient(self.app)

            # 1) Initial GET returns unsaved defaults + auto-synced 10 pts in Mục 4
            r1 = client.get("/api/client/semester-summary", params={"semester": "HK1, 26-27"})
            self.assertEqual(r1.status_code, 200)
            body1 = r1.json()
            self.assertEqual(body1["status"], "unsaved")
            self.assertEqual(len(body1["completed_events"]), 1)
            self.assertEqual(body1["computed"]["auto_credits"], [0, 0, 0, 10, 0])
            self.assertEqual(body1["computed"]["total_score"], 55)  # 45 baseline + 10 auto

            # 2) Draft save without GPA succeeds
            r2 = client.put(
                "/api/client/semester-summary",
                json={
                    "semester": "HK1, 26-27",
                    "status": "draft",
                    "form": {
                        "gpa_scale": "10",
                        "gpa": None,
                        "external_activities": [
                            {"title": "Hiến máu địa phương", "category": 4, "points": 5, "evidence_note": "GCN #12"}
                        ],
                    },
                },
            )
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["status"], "draft")
            self.assertEqual(r2.json()["computed"]["total_score"], 60)  # 55 + 5 external

            # 3) Official submit without GPA returns 400
            r3 = client.put(
                "/api/client/semester-summary",
                json={"semester": "HK1, 26-27", "status": "submitted", "form": {"gpa": None}},
            )
            self.assertEqual(r3.status_code, 400)

            # 4) Official submit with GPA persists & reloads cleanly
            r4 = client.put(
                "/api/client/semester-summary",
                json={
                    "semester": "HK1, 26-27",
                    "status": "submitted",
                    "form": {
                        "gpa_scale": "10",
                        "gpa": 8.5,
                        "prev_gpa": 8.0,
                        "class_exec_completed": True,
                        "external_activities": [
                            {"title": "Hiến máu địa phương", "category": 4, "points": 5, "evidence_note": "GCN #12"}
                        ],
                    },
                },
            )
            self.assertEqual(r4.status_code, 200)
            b4 = r4.json()
            self.assertEqual(b4["status"], "submitted")
            self.assertIsNotNone(b4["submitted_at"])
            # C1: 15 + 10 + 6 = 31 -> capped 30; C2: 20; C3: 0; C4: 10(auto)+10(4.1)+10(4.7)+5(ext)=35 -> capped 25 => 75 (Khá)
            self.assertEqual(b4["computed"]["capped_credits"], [30, 20, 0, 25, 0])
            self.assertEqual(b4["computed"]["total_score"], 75)
            self.assertEqual(b4["computed"]["rank_code"], "KHA")

            # 5) Reload GET matches submitted record
            r5 = client.get("/api/client/semester-summary", params={"semester": "HK1, 26-27"})
            self.assertEqual(r5.status_code, 200)
            self.assertEqual(r5.json()["status"], "submitted")
            self.assertEqual(r5.json()["computed"]["total_score"], 75)

            # 6) List endpoint includes saved semester
            r6 = client.get("/api/client/semester-summaries")
            self.assertEqual(r6.status_code, 200)
            items = r6.json()["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["semester"], "HK1, 26-27")
            self.assertEqual(items[0]["status"], "submitted")

    def test_client_summary_page_route_serves_html(self) -> None:
        with patch.object(page_ctrl, "get_current_user_optional", return_value=self.active_user):
            client = TestClient(self.app)
            resp = client.get("/client/summary")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("tab-summary", resp.text)
            self.assertIn("Tổng kết học kỳ", resp.text)


if __name__ == "__main__":
    unittest.main()
