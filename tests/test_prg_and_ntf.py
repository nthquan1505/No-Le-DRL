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
            ev_start="2026-12-10T09:00:00+07:00",
            ev_end="2026-12-10T12:00:00+07:00",
            location="Sân trường CS1",
        )
        self._subscribe("u1", ev, "registered")

        # 1. Within 24h before event_start -> reminder_attend (status stays registered)
        r1 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 9, 15, 0))
        self.assertEqual(len(r1.notifications_created), 1)
        self.assertEqual(r1.status_transitions, {})

        # 2. At/during event_start -> reminder_event_start (different content) + registered -> in_progress
        r2 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 10, 9, 30))
        self.assertEqual(len(r2.notifications_created), 1)
        self.assertEqual(r2.status_transitions, {ev: ("registered", "in_progress")})

        # 3. After event_end while in_progress -> reminder_evidence + confirm_completion prompt, row NOT deleted
        r3 = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 10, 14, 0))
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
            ev_start="2026-12-10T09:00:00+07:00",
            ev_end="2026-12-10T11:00:00+07:00",
        )
        ev_cancelled = self._insert_event(
            "Sự kiện đã hủy",
            ev_start="2026-12-10T09:00:00+07:00",
            ev_end="2026-12-10T11:00:00+07:00",
            is_cancelled=True,
        )
        self._subscribe("u1", ev, "registered")
        self._subscribe("u1", ev_cancelled, "registered")

        r = check_user_progress("u1", db=self.db, now_dt=_dt(2026, 12, 11, 8, 0))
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

    @unittest.skipUnless(
        importlib.util.find_spec("fastapi") is not None,
        "fastapi is not installed in this Python environment",
    )
    def test_login_endpoint_triggers_prg_and_ntf(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.backend.auth_controller import router as auth_router
        from src.model.repository import register_user_account

        # Create a real registered user with hashed password in this test DB
        user = register_user_account(username="login_prg_user", password="secret123", start_year=2024)
        ev = self._insert_event(
            "Chiến dịch Mùa Hè Xanh",
            ev_start="2020-07-01T08:00:00+07:00",
            ev_end="2020-07-15T17:00:00+07:00",
        )
        self._subscribe(user.user_id, ev, "registered")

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
        self.assertEqual(notifs["unread_count"], 1)
        self.assertEqual(notifs["items"][0]["type"], NotificationType.MISSED_EVENT)


if __name__ == "__main__":
    unittest.main()
