"""Regression tests for custom weight normalization, invalid weights, and clearing faculty."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from configs.model_config import PROJECT_ROOT
from database import DRLDatabaseManager
from src.backend import client_controller as client_ctrl
from src.model import User, require_current_user

JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
CLIENT_JS_PATH = PROJECT_ROOT / "src" / "frontend" / "client.js"


class TestProfileWeightsAndFacultyClear(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        DRLDatabaseManager.reset_instance()
        self.db = DRLDatabaseManager(db_path=Path(self.tmpdir.name) / "profile_edge.db")
        self.db.initialize_schema()
        self.db.insert_record("rubric", {"school_id": 1, "max_credit": [30, 20, 25, 25, 30]}, raise_on_error=True)
        self.db.insert_record(
            "users",
            {
                "user_id": "u_edge",
                "username": "Edge User",
                "password": "x",
                "school_id": 1,
                "start_year": 2024,
                "faculty": "Khoa Công nghệ Thông tin",
                "preferred_topics": ["Khoa Công nghệ Thông tin", "ai_tech"],
                "weights": [0.4, 0.2, 0.25, 0.15],
            },
            raise_on_error=True,
        )

        self.app = FastAPI()
        self.app.include_router(client_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: User(
            user_id="u_edge",
            username="Edge User",
            password="",
            school_id=1,
            faculty="Khoa Công nghệ Thông tin",
            start_year=2024,
        )

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self.tmpdir.cleanup()

    def test_zero_gain_weight_preserves_zero_and_exact_sum_one(self) -> None:
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                r1 = client.patch("/api/client/profile", json={"weights": [0.0, 1.0, 1.0, 1.0]})
                self.assertEqual(r1.status_code, 200, r1.text)
                w1 = r1.json()["user"]["weights"]
                self.assertEqual(w1[0], 0.0)
                self.assertAlmostEqual(sum(w1), 1.0, places=6)

                r2 = client.patch("/api/client/profile", json={"weights": [0.0, 0.33336, 0.33336, 0.33328]})
                self.assertEqual(r2.status_code, 200, r2.text)
                w2 = r2.json()["user"]["weights"]
                self.assertEqual(w2[0], 0.0)
                self.assertAlmostEqual(sum(w2), 1.0, places=6)

    def test_invalid_weights_return_400(self) -> None:
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                for bad_weights in (
                    ["abc", 0.25, 0.25, 0.25],
                    [True, 0.25, 0.25, 0.5],
                    [0.5, 0.5],
                    {"w1": 1},
                ):
                    r = client.patch("/api/client/profile", json={"weights": bad_weights})
                    self.assertEqual(r.status_code, 400, f"Expected 400 for {bad_weights}, got {r.status_code}")

                for raw_json in (
                    '{"weights": [Infinity, 1, 1, 1]}',
                    '{"weights": [NaN, 1, 1, 1]}',
                ):
                    r_nonfinite = client.patch(
                        "/api/client/profile",
                        content=raw_json,
                        headers={"Content-Type": "application/json"},
                    )
                    self.assertEqual(r_nonfinite.status_code, 400, f"Expected 400 for {raw_json}, got {r_nonfinite.status_code}")

    def test_clearing_faculty_with_empty_string_persists_none_and_frontend_sends_faculty(self) -> None:
        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                r = client.patch(
                    "/api/client/profile",
                    json={"faculty": "", "preferred_topics": ["ai_tech"]},
                )
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIsNone(r.json()["user"]["faculty"])
                row = self.db.fetch_one("SELECT faculty FROM users WHERE user_id = ?;", ("u_edge",), table="users")
                self.assertIsNone(row["faculty"])

        js = CLIENT_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("faculty: faculty || ''", js)
        self.assertIn("faculty: facultyVal || ''", js)

    def test_frontend_pct_to_db_weights_zero_gain_if_jsc_available(self) -> None:
        jsc = str(JSC_BIN) if JSC_BIN.exists() else shutil.which("jsc")
        if not jsc:
            return
        js = CLIENT_JS_PATH.read_text(encoding="utf-8")
        dims_start = js.index("const WEIGHT_DIMS = [")
        fn_start = js.index("function _pctObjToDbWeights(pctObj)")
        fn_end = js.index("function _detectPresetIdFromPctObj", fn_start)
        snippet = "\n".join(
            [
                js[dims_start : js.index("function _sanitizeWeightNumber")],
                js[fn_start:fn_end],
                "const a = _pctObjToDbWeights({ w1_gain: 0, w2_interest: 33.34, w3_fit: 33.34, w4_urgency: 33.34 });",
                "const b = _pctObjToDbWeights({ w1_gain: 0, w2_interest: 33.33, w3_fit: 33.33, w4_urgency: 33.33 });",
                "if (a[0] !== 0 || b[0] !== 0) throw new Error('w1_gain modified: ' + JSON.stringify({a, b}));",
                "const sumA = Math.round((a[0]+a[1]+a[2]+a[3])*10000)/10000;",
                "const sumB = Math.round((b[0]+b[1]+b[2]+b[3])*10000)/10000;",
                "if (sumA !== 1 || sumB !== 1) throw new Error('sum != 1: ' + JSON.stringify({sumA, sumB}));",
                "print('PCT_WEIGHTS_OK');",
            ]
        )
        proc = subprocess.run([jsc, "-e", snippet], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("PCT_WEIGHTS_OK", proc.stdout)
