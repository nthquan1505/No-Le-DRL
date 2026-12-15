"""Unit & integration tests for `PRG` (`src/progress_tracking`) and `NTF` (`src/notification`)."""

from __future__ import annotations

from datetime import datetime
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from database import DRLDatabaseManager, now_iso_utc7
from database.drl_db_manager import UTC7_TIMEZONE
from src.extraction.llm_client import DirectLLMExtractor, GeminiKeyPool
from src.extraction.pipeline import ExtractionPipeline
from src.notification import (
    NotificationType,
    format_event_change_content,
    get_user_notifications,
    mark_notifications_read,
    notify_events_changed,
    notify_milestone_reminder,
    translate_event_fields_vi,
)
from src.progress_tracking import check_user_progress


def _dt(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC7_TIMEZONE)


class TestPRGAndNTFModules(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_prg_ntf.db"
        DRLDatabaseManager.reset_instance()
        self.db = DRLDatabaseManager(db_path=self.db_path)

        now = now_iso_utc7()
        self.school_id = int(
            self.db.insert_record(
                "rubric",
                {"school_name": "HCMUS", "max_credit": [30, 20, 25, 25, 30]},
                raise_on_error=True,
            )
        )
        for uid, uname in (("u1", "sv1"), ("u2", "sv2")):
            self.db.insert_record(
                "users",
                {
                    "user_id": uid,
                    "username": uname,
                    "password": "pw",
                    "email": f"{uname}@hcmus.edu.vn",
                    "school_id": self.school_id,
                    "start_year": 2024,
                    "weights": [0.25, 0.25, 0.25, 0.25],
                    "credits": [0, 0, 0, 0, 0],
                    "preferred_topics": [],
                    "preferred_formats": [],
                },
                raise_on_error=True,
            )
        self._now = now

    def tearDown(self) -> None:
        self.db.close_connection()
        DRLDatabaseManager.reset_instance()
        self._tmpdir.cleanup()

    def _insert_event(
        self,
        title: str,
        *,
        reg_start: str | None = None,
        reg_end: str | None = None,
        ev_start: str | None = None,
        ev_end: str | None = None,
        is_cancelled: bool = False,
        location: str = "Hội trường I",
        registration_url: str | None = "https://forms.gle/test",
    ) -> int:
        return int(
            self.db.insert_record(
                "events",
                {
                    "title": title,
                    "description": f"Mô tả cho {title}",
                    "keywords": ["workshop"],
                    "is_online": False,
                    "is_cancelled": is_cancelled,
                    "reg_start_datetime": reg_start,
                    "reg_end_datetime": reg_end,
                    "event_start_datetime": ev_start,
                    "event_end_datetime": ev_end,
                    "location": location,
                    "registration_url": registration_url,
                    "created_at": self._now,
                    "updated_at": self._now,
                    "category": 1,
                    "min_credit": 5,
                },
                raise_on_error=True,
            )
        )

    def _subscribe(self, user_id: str, event_id: int, status: str, role: str = "participant") -> None:
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": user_id,
                "event_id": event_id,
                "status": status,
                "role": role,
            },
            raise_on_error=True,
        )

    def test_sqlite_legacy_schema_migrates_to_allow_missed_status(self) -> None:
        legacy_path = Path(self._tmpdir.name) / "legacy.db"
        conn = sqlite3.connect(str(legacy_path))
        conn.executescript(
            """
            CREATE TABLE rubric (
                school_id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT,
                max_credit TEXT NOT NULL DEFAULT '[20, 20, 20, 20, 20]'
            );
            CREATE TABLE events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                category INTEGER,
                min_credit INTEGER
            );
            CREATE TABLE users (
                user_id TEXT PRIMARY KEY,
                username TEXT UNIQUE
            );
            CREATE TABLE event_subscription (
                user_id TEXT NOT NULL,
                event_id INTEGER NOT NULL,
                gain REAL,
                fit REAL,
                interested REAL,
                urgency REAL,
                role TEXT CHECK (role IS NULL OR role IN ('participant', 'host', 'collaborator')),
                status TEXT CHECK (status IS NULL OR status IN ('interested', 'registered', 'in_progress', 'done')),
                credit INTEGER,
                other_awards TEXT,
                PRIMARY KEY (user_id, event_id)
            );
            INSERT INTO users (user_id, username) VALUES ('u_old', 'old_user');
            INSERT INTO events (event_id, title, created_at, updated_at)
                VALUES (1, 'Legacy Event', '2026-01-01T00:00:00+07:00', '2026-01-01T00:00:00+07:00');
            INSERT INTO event_subscription (user_id, event_id, status, role)
                VALUES ('u_old', 1, 'interested', 'participant');
            """
        )
        conn.commit()
        conn.close()

        DRLDatabaseManager.reset_instance()
        migrated_db = DRLDatabaseManager(db_path=legacy_path)
        try:
            # Existing row preserved
            sub = migrated_db.fetch_one(
                "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_old", 1),
                table="event_subscription",
            )
            self.assertIsNotNone(sub)
            self.assertEqual(sub["status"], "interested")

            # Can now update to 'missed'
            migrated_db.update_records(
                "event_subscription",
                {"status": "missed"},
                {"user_id": "u_old", "event_id": 1},
            )
            sub_after = migrated_db.fetch_one(
                "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                ("u_old", 1),
                table="event_subscription",
            )
            self.assertEqual(sub_after["status"], "missed")
        finally:
            migrated_db.close_connection()
            DRLDatabaseManager.reset_instance()
            self.db = DRLDatabaseManager(db_path=self.db_path)

    def test_ntf_notify_events_changed_batch_and_read_helpers(self) -> None:
        ev_upd = self._insert_event("Workshop AI 2026", is_cancelled=False)
        ev_can = self._insert_event("Hội thảo Robotics", is_cancelled=True)
        ev_none = self._insert_event("Sự kiện không ai đăng ký", is_cancelled=False)

        self._subscribe("u1", ev_upd, "registered")
        self._subscribe("u2", ev_upd, "interested")
        self._subscribe("u1", ev_can, "registered")

        counts = notify_events_changed(
            [ev_upd, ev_can, ev_upd, ev_none],
            db=self.db,
            changed_fields_by_event={ev_upd: ["location", "coordinate", "event_start_datetime"]},
        )
        self.assertEqual(counts, {ev_upd: 2, ev_can: 1, ev_none: 0})

        u1_notifs = get_user_notifications("u1", db=self.db)
        self.assertEqual(u1_notifs["unread_count"], 2)
        types_u1 = {n["event_id"]: n["type"] for n in u1_notifs["items"]}
        self.assertEqual(types_u1[ev_upd], NotificationType.EVENT_UPDATE)
        self.assertEqual(types_u1[ev_can], NotificationType.EVENT_CANCELLATION)

        upd_notif = next(n for n in u1_notifs["items"] if n["event_id"] == ev_upd)
        self.assertEqual(
            upd_notif["content"],
            'Sự kiện "Workshop AI 2026" vừa cập nhật thông tin: địa điểm, thời gian bắt đầu.',
        )

        # Mark one read, then mark all read
        first_id = int(u1_notifs["items"][0]["notification_id"])
        after_one = mark_notifications_read("u1", notification_id=first_id, db=self.db)
        self.assertEqual(after_one["unread_count"], 1)

        after_all = mark_notifications_read("u1", db=self.db)
        self.assertEqual(after_all["unread_count"], 0)

    def test_translate_event_fields_vi_and_fallback(self) -> None:
        self.assertEqual(
            translate_event_fields_vi(
                ["reg_end_datetime", "location", "coordinate", "fee", "registration_url", "custom_field"]
            ),
            ["hạn đăng ký", "địa điểm", "lệ phí", "liên kết đăng ký", "custom_field"],
        )
        msg = format_event_change_content(
            "Hội thảo AI",
            NotificationType.EVENT_UPDATE,
            ["reg_end_datetime", "award"],
        )
        self.assertEqual(
            msg,
            'Sự kiện "Hội thảo AI" vừa cập nhật thông tin: hạn đăng ký, quyền lợi.',
        )

    def test_ntf_milestone_reminder_is_idempotent(self) -> None:
        ev = self._insert_event("Talkshow Khởi nghiệp")
        nid1 = notify_milestone_reminder("u1", ev, NotificationType.REMINDER_REG, db=self.db)
        nid2 = notify_milestone_reminder("u1", ev, NotificationType.REMINDER_REG, db=self.db)
        self.assertIsNotNone(nid1)
        self.assertIsNone(nid2)

    def test_ext_pipeline_calls_ntf_once_per_batch(self) -> None:
        ev_id = self._insert_event(
            "Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI",
            location="Hội trường I",
            registration_url="https://forms.gle/orig",
        )
        self._subscribe("u1", ev_id, "registered")

        pipeline = ExtractionPipeline(
            db=self.db,
            llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key=""),
            enable_qr_scan=False,
        )
        with patch(
            "src.extraction.pipeline.notify_events_changed",
            wraps=notify_events_changed,
        ) as spy_ntf:
            res = pipeline.extract_email(
                subject="[THÔNG BÁO GIA HẠN ĐĂNG KÝ & THAY ĐỔI ĐỊA ĐIỂM] Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI",
                sender="doankhoacntt@hcmus.edu.vn",
                content=(
                    "BTC thông báo gia hạn đăng ký và thay đổi địa điểm tổ chức Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI:\n"
                    "Hạn đăng ký: 23h59 ngày 04/12/2026\n"
                    "Địa điểm: Nhà điều hành Cơ sở 2 ĐH Khoa học Tự nhiên (Linh Trung)"
                ),
                received_at="2026-12-01T12:00:00+07:00",
            )
            self.assertEqual(spy_ntf.call_count, 1)
            self.assertEqual(res.action, "updated")
            self.assertEqual(res.notifications_created, 1)

    def test_prg_registration_open_and_missed_registration(self) -> None:
        ev = self._insert_event(
            "Cuộc thi Lập trình ICPC",
            reg_start="2026-12-01T08:00:00+07:00",
            reg_end="2026-12-05T23:59:00+07:00",
            ev_start="2026-12-10T08:00:00+07:00",
            ev_end="2026-12-10T17:00:00+07:00",
        )
        self._subscribe("u1", ev, "interested")

        # During registration window -> reminder_reg, status remains interested
        r1 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 2, 10, 0))
        self.assertEqual(len(r1.notifications_created), 1)
        self.assertEqual(r1.status_transitions, {})
        sub1 = self.db.fetch_one(
            "SELECT status FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u1", ev),
            table="event_subscription",
        )
        self.assertEqual(sub1["status"], "interested")

        # After reg_end -> missed_registration, status becomes 'missed', row NOT deleted, prompt surfaced
        r2 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 6, 9, 0))
        self.assertEqual(len(r2.notifications_created), 1)
        self.assertEqual(r2.status_transitions, {ev: ("interested", "missed")})
        self.assertTrue(any(p["prompt_type"] == "confirm_registration" and p["event_id"] == ev for p in r2.prompts))

        sub2 = self.db.fetch_one(
            "SELECT status FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u1", ev),
            table="event_subscription",
        )
        self.assertIsNotNone(sub2)
        self.assertEqual(sub2["status"], "missed")

        # Re-checking while 'missed' is idempotent (no duplicate notification)
        r3 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 6, 12, 0))
        self.assertEqual(r3.notifications_created, [])
        self.assertEqual(r3.status_transitions, {})

        notifs = self.db.fetch_all(
            "SELECT type FROM notifications WHERE user_id = ? ORDER BY notification_id ASC;",
            ("u1",),
            table="notifications",
        )
        self.assertEqual(
            [n["type"] for n in notifs],
            [NotificationType.REMINDER_REG, NotificationType.MISSED_REGISTRATION],
        )

    def test_prg_24h_before_and_event_start_and_evidence_reminder(self) -> None:
        ev = self._insert_event(
            "Ngày hội Việc làm IT",
            ev_start="2026-10-10T09:00:00+07:00",
            ev_end="2026-10-10T12:00:00+07:00",
            location="Sân trường CS1",
        )
        self._subscribe("u1", ev, "registered")

        # 1. Within 24h before event_start -> reminder_attend (status stays registered)
        r1 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 10, 9, 15, 0))
        self.assertEqual(len(r1.notifications_created), 1)
        self.assertEqual(r1.status_transitions, {})

        # 2. At/during event_start -> reminder_event_start (different content) + registered -> in_progress
        r2 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 10, 10, 9, 30))
        self.assertEqual(len(r2.notifications_created), 1)
        self.assertEqual(r2.status_transitions, {ev: ("registered", "in_progress")})

        # 3. After event_end while in_progress -> reminder_evidence + confirm_completion prompt, row NOT deleted
        r3 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 10, 10, 14, 0))
        self.assertEqual(len(r3.notifications_created), 1)
        self.assertEqual(r3.status_transitions, {})
        self.assertTrue(any(p["prompt_type"] == "confirm_completion" and p["event_id"] == ev for p in r3.prompts))

        notifs = self.db.fetch_all(
            "SELECT type, content FROM notifications WHERE user_id = ? ORDER BY notification_id ASC;",
            ("u1",),
            table="notifications",
        )
        self.assertEqual(
            [n["type"] for n in notifs],
            [
                NotificationType.REMINDER_ATTEND,
                NotificationType.REMINDER_EVENT_START,
                NotificationType.REMINDER_EVIDENCE,
            ],
        )
        self.assertNotEqual(notifs[0]["content"], notifs[1]["content"])

    def test_prg_missed_event_when_still_registered_after_event_end(self) -> None:
        ev = self._insert_event(
            "Hội thảo An toàn thông tin",
            ev_start="2026-10-10T09:00:00+07:00",
            ev_end="2026-10-10T11:00:00+07:00",
        )
        ev_cancelled = self._insert_event(
            "Sự kiện đã hủy",
            ev_start="2026-10-10T09:00:00+07:00",
            ev_end="2026-10-10T11:00:00+07:00",
            is_cancelled=True,
        )
        self._subscribe("u1", ev, "registered")
        self._subscribe("u1", ev_cancelled, "registered")

        r = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 10, 11, 8, 0))
        self.assertEqual(r.status_transitions, {ev: ("registered", "in_progress")})
        self.assertEqual(len(r.notifications_created), 1)
        self.assertTrue(any(p["prompt_type"] == "confirm_completion" and p["event_id"] == ev for p in r.prompts))

        sub = self.db.fetch_one(
            "SELECT status FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u1", ev),
            table="event_subscription",
        )
        self.assertIsNotNone(sub)
        self.assertEqual(sub["status"], "in_progress")

        notifs = self.db.fetch_all(
            "SELECT event_id, type FROM notifications WHERE user_id = ?;",
            ("u1",),
            table="notifications",
        )
        self.assertEqual([(n["event_id"], n["type"]) for n in notifs], [(ev, NotificationType.REMINDER_EVIDENCE)])

        # Late-semester check can be skipped with `include_semester_end=False` and included with True
        r_no_sem = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 15, 9, 0), include_semester_end=False)
        self.assertEqual(r_no_sem.semester_notifications_created, [])
        r_with_sem = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 15, 9, 0), include_semester_end=True)
        self.assertGreaterEqual(len(r_with_sem.semester_notifications_created), 1)

    @unittest.skipUnless(
        importlib.util.find_spec("fastapi") is not None,
        "fastapi is not installed in this Python environment",
    )
    def test_login_endpoint_triggers_prg_and_ntf(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.backend.auth_controller import router as auth_router
        from src.model import register_user_account

        # Create a real registered user with hashed password in this test DB
        user = register_user_account(username="login_prg_user", password="secret123", start_year=2024)
        ev = self._insert_event(
            "Chiến dịch Mùa Hè Xanh",
            ev_start="2020-07-01T08:00:00+07:00",
            ev_end="2020-07-15T17:00:00+07:00",
        )
        self._subscribe(user.user_id, ev, "interested")

        app = FastAPI()
        app.include_router(auth_router)

        with TestClient(app) as client:
            resp = client.post(
                "/api/auth/login",
                json={"username": "login_prg_user", "password": "secret123"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["ok"])

        sub = self.db.fetch_one(
            "SELECT status FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, ev),
            table="event_subscription",
        )
        self.assertEqual(sub["status"], "missed")

        notifs = get_user_notifications(user.user_id, db=self.db)
        self.assertIn(NotificationType.MISSED_EVENT, [n["type"] for n in notifs["items"]])

    def test_semester_progress_for_de_an_and_dai_tra(self) -> None:
        from database import get_semester_progress

        # de_an HK1 (Sep 16 - Dec 31): Dec 15 is >= 80%, Nov 01 is < 80%
        p_de_an_early = get_semester_progress(_dt(2026, 11, 1, 9, 0), program="de_an")
        self.assertIsNotNone(p_de_an_early)
        self.assertFalse(p_de_an_early["is_past_threshold"])
        self.assertEqual(p_de_an_early["semester"], "HK1, 26-27")

        p_de_an_late = get_semester_progress(_dt(2026, 12, 15, 9, 0), program="de_an")
        self.assertIsNotNone(p_de_an_late)
        self.assertTrue(p_de_an_late["is_past_threshold"])
        self.assertGreaterEqual(p_de_an_late["pct"], 80)

        # dai_tra HK1 (Sep 15 - Jan 31): Dec 15 is still < 80%, Jan 15 is >= 80%
        p_dai_tra_dec = get_semester_progress(_dt(2026, 12, 15, 9, 0), program="dai_tra")
        self.assertIsNotNone(p_dai_tra_dec)
        self.assertFalse(p_dai_tra_dec["is_past_threshold"])

        p_dai_tra_jan = get_semester_progress(_dt(2027, 1, 15, 9, 0), program="dai_tra")
        self.assertIsNotNone(p_dai_tra_jan)
        self.assertTrue(p_dai_tra_jan["is_past_threshold"])
        self.assertEqual(p_dai_tra_jan["semester"], "HK1, 26-27")

    def test_score_cap_before_penalty_and_option_a_with_graduated(self) -> None:
        from src.progress_tracking import (
            check_user_semester_end_notifications,
            compute_user_semester_score_projection,
        )

        # Cap raw_sum to 100 BEFORE adding negative penalty:
        # credits=[30, 20, 25, 25, 10] -> raw_sum=110 -> min(100, 110) + (-10) = 90
        self.db.update_records(
            "users",
            {
                "credits": [30, 20, 25, 25, 10],
                "manual_penalty": -10,
                "target_score": 95,
                "program": "de_an",
                "graduated": False,
            },
            {"user_id": "u1"},
        )
        u1 = self.db.fetch_one("SELECT * FROM users WHERE user_id = ?;", ("u1",), table="users")
        assert u1 is not None
        proj_u1 = compute_user_semester_score_projection(
            u1, semester_label="HK1, 26-27", program="de_an", db=self.db
        )
        self.assertEqual(proj_u1["current_score"], 90)
        self.assertEqual(proj_u1["expected_score"], 0)
        self.assertEqual(proj_u1["target_score"], 95)

        # Floor at 0 when penalty exceeds raw_sum
        self.db.update_records(
            "users",
            {"credits": [5, 0, 0, 0, 0], "manual_penalty": -20, "target_score": 80, "graduated": False},
            {"user_id": "u2"},
        )
        u2 = self.db.fetch_one("SELECT * FROM users WHERE user_id = ?;", ("u2",), table="users")
        assert u2 is not None
        proj_u2 = compute_user_semester_score_projection(
            u2, semester_label="HK1, 26-27", program="de_an", db=self.db
        )
        self.assertEqual(proj_u2["current_score"], 0)

        # Option A: registered + in_progress count toward expected_score; interested is ignored
        ev_reg = self._insert_event(
            "Hội thảo Học thuật",
            ev_start="2026-12-20T08:00:00+07:00",
            ev_end="2026-12-20T11:00:00+07:00",
        )
        ev_int = self._insert_event(
            "Sự kiện chỉ quan tâm",
            ev_start="2026-12-21T08:00:00+07:00",
            ev_end="2026-12-21T11:00:00+07:00",
        )
        self.db.update_records("events", {"category": 5, "min_credit": 8}, {"event_id": ev_reg})
        self.db.update_records("events", {"category": 5, "min_credit": 10}, {"event_id": ev_int})
        self._subscribe("u1", ev_reg, "registered")
        self._subscribe("u1", ev_int, "interested")

        # u1: current=90, expected=+8 (ev_reg only; ev_int ignored) -> projected=98 >= target(95)
        # => receives ONLY semester_summary_reminder (no low_score_warning)
        dec15 = _dt(2026, 12, 15, 9, 0)
        created_u1 = check_user_semester_end_notifications("u1", db=self.db, now_dt=dec15)
        self.assertEqual(len(created_u1), 1)
        u1_notifs = get_user_notifications("u1", db=self.db)["items"]
        self.assertEqual([n["type"] for n in u1_notifs], [NotificationType.SEMESTER_SUMMARY_REMINDER])
        self.assertEqual(
            u1_notifs[0]["content"],
            "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây.",
        )

        # u2: current=0, expected=0 < target(80) => receives BOTH notifications separately
        created_u2 = check_user_semester_end_notifications("u2", db=self.db, now_dt=dec15)
        self.assertEqual(len(created_u2), 2)
        u2_types = {n["type"]: n["content"] for n in get_user_notifications("u2", db=self.db)["items"]}
        self.assertIn(NotificationType.SEMESTER_SUMMARY_REMINDER, u2_types)
        self.assertIn(NotificationType.SEMESTER_LOW_SCORE_WARNING, u2_types)
        self.assertEqual(
            u2_types[NotificationType.SEMESTER_LOW_SCORE_WARNING],
            "Sắp hết học kì, bạn cần tham gia thêm hoạt động để đạt mục tiêu điểm rèn luyện.",
        )

        # Graduated user receives NEITHER notification even with low score
        self.db.insert_record(
            "users",
            {
                "user_id": "u_grad",
                "username": "grad_sv",
                "password": "pw",
                "email": "grad@hcmus.edu.vn",
                "school_id": self.school_id,
                "program": "de_an",
                "start_year": 2021,
                "credits": [0, 0, 0, 0, 0],
                "target_score": 90,
                "graduated": True,
            },
            raise_on_error=True,
        )
        created_grad = check_user_semester_end_notifications("u_grad", db=self.db, now_dt=dec15)
        self.assertEqual(created_grad, [])
        self.assertEqual(get_user_notifications("u_grad", db=self.db)["items"], [])

    def test_semester_end_trigger_once_and_late_registered_user_after_80_pct(self) -> None:
        from src.progress_tracking import run_semester_end_notification_check

        # u1 & u2 are de_an (graduated=False), zero subscriptions
        dec15 = _dt(2026, 12, 15, 8, 0)
        stats1 = run_semester_end_notification_check(db=self.db, now_dt=dec15)
        self.assertEqual(stats1["users_checked"], 2)
        self.assertEqual(stats1["notifications_created"], 4)  # 2 users x (summary + low_score)

        # Re-running in the same semester -> 0 users checked, 0 duplicates
        stats2 = run_semester_end_notification_check(db=self.db, now_dt=_dt(2026, 12, 16, 8, 0))
        self.assertEqual(stats2["users_checked"], 0)
        self.assertEqual(stats2["notifications_created"], 0)

        # New non-graduated user registers AFTER the 80% threshold already fired
        self.db.insert_record(
            "users",
            {
                "user_id": "u_late",
                "username": "late_sv",
                "password": "pw",
                "email": "late@hcmus.edu.vn",
                "school_id": self.school_id,
                "program": "de_an",
                "start_year": 2026,
                "credits": [0, 0, 0, 0, 0],
                "target_score": 85,
                "graduated": False,
            },
            raise_on_error=True,
        )
        # Next daily run (or login check_user_progress) notifies ONLY u_late, 0 duplicates for u1/u2
        stats3 = run_semester_end_notification_check(db=self.db, now_dt=_dt(2026, 12, 17, 8, 0))
        self.assertEqual(stats3["users_checked"], 1)
        self.assertEqual(stats3["notifications_created"], 2)
        late_types = {n["type"] for n in get_user_notifications("u_late", db=self.db)["items"]}
        self.assertEqual(
            late_types,
            {NotificationType.SEMESTER_SUMMARY_REMINDER, NotificationType.SEMESTER_LOW_SCORE_WARNING},
        )
        # Existing users still have only 2 notifications each (no duplicates)
        self.assertEqual(len(get_user_notifications("u1", db=self.db)["items"]), 2)
        self.assertEqual(len(get_user_notifications("u2", db=self.db)["items"]), 2)

        # Another late user logging in via check_user_progress also gets notified immediately
        self.db.insert_record(
            "users",
            {
                "user_id": "u_late_login",
                "username": "late_login_sv",
                "password": "pw",
                "email": "latelogin@hcmus.edu.vn",
                "school_id": self.school_id,
                "program": "de_an",
                "start_year": 2026,
                "credits": [0, 0, 0, 0, 0],
                "target_score": 85,
                "graduated": False,
            },
            raise_on_error=True,
        )
        res_login = check_user_progress("u_late_login", db=self.db, now_dt=_dt(2026, 12, 18, 10, 0))
        self.assertEqual(len(res_login.notifications_created), 2)

        # Next semester (HK2, 26-27 >= 80% on Apr 25, 2027) fires cleanly again
        stats_next_sem = run_semester_end_notification_check(db=self.db, now_dt=_dt(2027, 4, 25, 8, 0))
        self.assertEqual(stats_next_sem["users_checked"], 4)

    def test_email_whitelist_and_summary_hyperlink(self) -> None:
        from src.notification.dispatcher import (
            EMAIL_ALLOWED_NOTIFICATION_TYPES,
            build_email_html,
            dispatch_notification_email_sync,
            is_email_allowed_type,
        )

        allowed = {
            "update",
            "cancellation",
            "mandatory_deadline_warning",
            "semester_summary_reminder",
            "semester_low_score_warning",
        }
        blocked = {
            "reminder_reg",
            "missed_registration",
            "reminder_attend",
            "reminder_event_start",
            "reminder_evidence",
            "missed_event",
        }
        self.assertEqual(EMAIL_ALLOWED_NOTIFICATION_TYPES, allowed)
        for t in allowed:
            self.assertTrue(is_email_allowed_type(t))
        for t in blocked:
            self.assertFalse(is_email_allowed_type(t))

        real_nid = int(
            self.db.insert_record(
                "notifications",
                {
                    "user_id": "u1",
                    "type": "semester_summary_reminder",
                    "content": "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây.",
                    "event_id": None,
                    "is_read": False,
                    "created_at": self._now,
                },
                raise_on_error=True,
            )
        )
        with patch("src.notification.dispatcher.is_smtp_configured", return_value=True), patch(
            "src.notification.dispatcher.send_notification_email", return_value=(True, None)
        ) as mock_send:
            # Blocked type never sends email
            ok_blocked = dispatch_notification_email_sync(
                real_nid, "u1", "reminder_reg", "Test blocked", db=self.db
            )
            self.assertFalse(ok_blocked)
            mock_send.assert_not_called()

            # Allowed type sends email
            ok_allowed = dispatch_notification_email_sync(
                real_nid,
                "u1",
                "semester_summary_reminder",
                "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây.",
                db=self.db,
            )
            self.assertTrue(ok_allowed)
            self.assertEqual(mock_send.call_count, 1)

        # Summary email HTML hyperlinks 'đây' -> /client/summary
        html = build_email_html(
            "Nhắc nhở tổng kết",
            "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây.",
            "https://noledrl.example.com",
            notif_type="semester_summary_reminder",
        )
        self.assertIn('href="https://noledrl.example.com/client/summary"', html)
        self.assertIn(">đây</a>", html)

    def test_email_dedup_across_duplicate_user_emails_and_concurrent_dispatch(self) -> None:
        import threading
        import time
        from src.notification.dispatcher import dispatch_notification_email_sync
        from src.notification.service import notify_semester_milestone

        # Two separate accounts sharing the exact same email address (case-insensitive)
        self.db.insert_record(
            "users",
            {
                "user_id": "u_dup_a",
                "username": "dup_a",
                "password": "pw",
                "email": "SameUser@gmail.com",
                "school_id": self.school_id,
                "program": "de_an",
                "start_year": 2025,
                "credits": [0, 0, 0, 0, 0],
                "email_notifications_enabled": True,
            },
            raise_on_error=True,
        )
        self.db.insert_record(
            "users",
            {
                "user_id": "u_dup_b",
                "username": "dup_b",
                "password": "pw",
                "email": "sameuser@gmail.com",
                "school_id": self.school_id,
                "program": "de_an",
                "start_year": 2025,
                "credits": [0, 0, 0, 0, 0],
                "email_notifications_enabled": True,
            },
            raise_on_error=True,
        )

        content = "Sắp hết học kì, hãy điền phiếu khảo sát tổng kết tại đây."
        nid_a = int(
            self.db.insert_record(
                "notifications",
                {
                    "user_id": "u_dup_a",
                    "type": "semester_summary_reminder",
                    "content": content,
                    "event_id": None,
                    "is_read": False,
                    "created_at": self._now,
                },
                raise_on_error=True,
            )
        )
        nid_b = int(
            self.db.insert_record(
                "notifications",
                {
                    "user_id": "u_dup_b",
                    "type": "semester_summary_reminder",
                    "content": content,
                    "event_id": None,
                    "is_read": False,
                    "created_at": self._now,
                },
                raise_on_error=True,
            )
        )

        def _slow_send(*args, **kwargs):
            time.sleep(0.05)
            return True, None

        # Race 4 concurrent threads: 2 for nid_a and 2 for nid_b (same email inbox)
        results: list[bool] = []
        res_lock = threading.Lock()
        barrier = threading.Barrier(4)

        with patch("src.notification.dispatcher.is_smtp_configured", return_value=True), patch(
            "src.notification.dispatcher.send_notification_email", side_effect=_slow_send
        ) as mock_send:
            def _worker(nid: int, uid: str) -> None:
                try:
                    barrier.wait()
                    ok = dispatch_notification_email_sync(
                        nid, uid, "semester_summary_reminder", content, db=self.db
                    )
                    with res_lock:
                        results.append(ok)
                finally:
                    self.db.close_connection()

            threads = [
                threading.Thread(target=_worker, args=(nid_a, "u_dup_a")),
                threading.Thread(target=_worker, args=(nid_a, "u_dup_a")),
                threading.Thread(target=_worker, args=(nid_b, "u_dup_b")),
                threading.Thread(target=_worker, args=(nid_b, "u_dup_b")),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(mock_send.call_count, 1)
            self.assertEqual(results.count(True), 1)

        # Also verify concurrent notify_semester_milestone creates only 1 notification row
        sem_start = _dt(2026, 9, 16, 0, 0)
        dec14 = _dt(2026, 12, 14, 20, 0)
        created_nids: list[int] = []
        barrier2 = threading.Barrier(4)

        def _create_worker() -> None:
            try:
                barrier2.wait()
                nid = notify_semester_milestone(
                    "u1",
                    NotificationType.SEMESTER_LOW_SCORE_WARNING,
                    sem_start,
                    db=self.db,
                    now_dt=dec14,
                )
                if nid is not None:
                    with res_lock:
                        created_nids.append(nid)
            finally:
                self.db.close_connection()

        t_create = [threading.Thread(target=_create_worker) for _ in range(4)]
        for t in t_create:
            t.start()
        for t in t_create:
            t.join()

        self.assertEqual(len(created_nids), 1)


if __name__ == "__main__":
    unittest.main()
