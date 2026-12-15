"""Tests for the 'Khám phá' completed/ended events filter and user-completed exclusion."""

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
from src.model import User, require_current_user

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ClientDiscoverCompletedFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_discover_test_"))
        self.db_path = self.tmp_dir / "test_discover.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)
        self.db.initialize_schema()

        self.db.insert_record("rubric", {"school_id": 1, "school_name": "HCMUS", "max_credit": [20, 20, 20, 20, 20]})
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
        self.db.insert_record(
            "users",
            {
                "user_id": "U2",
                "username": "student_two",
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
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _insert_event(
        self,
        title: str,
        *,
        start_iso: str | None = None,
        end_iso: str | None = None,
        reg_end_iso: str | None = None,
        is_cancelled: bool = False,
        category: int = 1,
        semester: str | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
    ) -> int:
        event_data = {
            "title": title,
            "description": f"Mô tả cho {title}",
            "category": category,
            "min_credit": 5,
            "event_start_datetime": start_iso,
            "event_end_datetime": end_iso,
            "reg_end_datetime": reg_end_iso,
            "is_cancelled": is_cancelled,
        }
        if semester is not None:
            event_data["semester"] = semester
        if created_at is not None:
            event_data["created_at"] = created_at
        if updated_at is not None:
            event_data["updated_at"] = updated_at
        eid = self.db.insert_record(
            "events",
            event_data,
            raise_on_error=True,
        )
        assert eid is not None
        return int(eid)

    def test_sidebar_html_places_completed_toggle_after_rubric_criteria_section(self) -> None:
        html = (PROJECT_ROOT / "src" / "frontend" / "client.html").read_text(encoding="utf-8")
        idx_discover = html.index('id="tab-discover"')
        idx_rubric = html.index("Tiêu chí rèn luyện", idx_discover)
        idx_toggle = html.index('id="openOnlyCheck"', idx_discover)
        idx_aside_end = html.index("</aside>", idx_rubric)
        self.assertGreater(idx_toggle, idx_rubric)
        self.assertLess(idx_toggle, idx_aside_end)
        self.assertIn("Hiển thị hoạt động đang mở đăng ký", html[idx_rubric:idx_aside_end])

    def test_discover_fetches_all_matching_events_and_excludes_user_done_status(self) -> None:
        ref_now = "2026-12-04T12:00:00+07:00"

        # Bulk active & ended events to verify no artificial row cap / LIMIT
        active_bulk_ids = {
            self._insert_event(
                f"Active Bulk {i}",
                start_iso="2026-12-10T08:00:00+07:00",
                end_iso="2026-12-10T11:00:00+07:00",
            )
            for i in range(25)
        }
        event_with_update_times = self._insert_event(
            "Recently Updated Event",
            start_iso="2026-12-10T08:00:00+07:00",
            end_iso="2026-12-10T11:00:00+07:00",
            created_at="2026-12-01T10:00:00+07:00",
            updated_at="2026-12-03T10:00:00+07:00",
        )
        active_bulk_ids.add(event_with_update_times)
        ended_bulk_ids = {
            self._insert_event(
                f"Ended Bulk {i}",
                start_iso="2026-11-01T08:00:00+07:00",
                end_iso="2026-11-01T11:00:00+07:00",
            )
            for i in range(15)
        }

        ev_active_done_u1 = self._insert_event(
            "Active Completed By U1",
            start_iso="2026-12-15T08:00:00+07:00",
            end_iso="2026-12-15T11:00:00+07:00",
        )
        ev_ended_done_u1 = self._insert_event(
            "Ended Completed By U1",
            start_iso="2026-10-10T08:00:00+07:00",
            end_iso="2026-10-10T11:00:00+07:00",
        )
        ev_ended_missed_u1 = self._insert_event(
            "Ended Missed By U1",
            start_iso="2026-10-12T08:00:00+07:00",
            end_iso="2026-10-12T11:00:00+07:00",
        )
        ev_active_registered_u1 = self._insert_event(
            "Active Registered By U1",
            start_iso="2026-12-20T08:00:00+07:00",
            end_iso="2026-12-20T11:00:00+07:00",
        )
        ev_ended_done_u2_only = self._insert_event(
            "Ended Completed Only By U2",
            start_iso="2026-10-15T08:00:00+07:00",
            end_iso="2026-10-15T11:00:00+07:00",
        )
        ev_cancelled = self._insert_event(
            "Cancelled Event",
            start_iso="2026-12-22T08:00:00+07:00",
            end_iso="2026-12-22T11:00:00+07:00",
            is_cancelled=True,
        )

        # Subscriptions in event_subscription
        self.db.insert_record("event_subscription", {"user_id": "U1", "event_id": ev_active_done_u1, "status": "done"}, raise_on_error=True)
        self.db.insert_record("event_subscription", {"user_id": "U1", "event_id": ev_ended_done_u1, "status": "done"}, raise_on_error=True)
        self.db.insert_record("event_subscription", {"user_id": "U1", "event_id": ev_ended_missed_u1, "status": "missed"}, raise_on_error=True)
        self.db.insert_record("event_subscription", {"user_id": "U1", "event_id": ev_active_registered_u1, "status": "registered"}, raise_on_error=True)
        self.db.insert_record("event_subscription", {"user_id": "U2", "event_id": ev_ended_done_u2_only, "status": "done"}, raise_on_error=True)

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                # 1. Default (`include_ended = False`): all active non-cancelled events except U1's `done`
                res_active = client.post("/api/client/discover", json={"reference_now": ref_now})
                self.assertEqual(res_active.status_code, 200)
                body_active = res_active.json()
                ids_active = {int(e["event_id"]) for e in body_active["events"]}
                expected_active = active_bulk_ids | {ev_active_registered_u1}
                self.assertEqual(ids_active, expected_active)
                self.assertEqual(body_active["count"], len(expected_active))
                self.assertNotIn(ev_active_done_u1, ids_active)
                self.assertNotIn(ev_cancelled, ids_active)
                self.assertTrue(all(e["is_ended"] is False for e in body_active["events"]))
                updated_event = next(e for e in body_active["events"] if e["event_id"] == event_with_update_times)
                self.assertEqual(updated_event["created_at"], "2026-12-01T10:00:00+07:00")
                self.assertEqual(updated_event["updated_at"], "2026-12-03T10:00:00+07:00")

                # 2. `include_ended = True`: ALL matching active + ended events from DB, STILL excluding U1's `done`
                res_all = client.post(
                    "/api/client/discover",
                    json={"reference_now": ref_now, "include_ended": True},
                )
                self.assertEqual(res_all.status_code, 200)
                body_all = res_all.json()
                by_id_all = {int(e["event_id"]): e for e in body_all["events"]}
                expected_all = active_bulk_ids | ended_bulk_ids | {
                    ev_active_registered_u1,
                    ev_ended_missed_u1,
                    ev_ended_done_u2_only,
                }
                self.assertEqual(set(by_id_all.keys()), expected_all)
                self.assertEqual(body_all["count"], len(expected_all))
                # User U1's `done` events MUST NOT appear even when `include_ended = True`
                self.assertNotIn(ev_active_done_u1, by_id_all)
                self.assertNotIn(ev_ended_done_u1, by_id_all)
                # User U2's `done` event IS visible to U1
                self.assertIn(ev_ended_done_u2_only, by_id_all)
                self.assertTrue(by_id_all[ev_ended_done_u2_only]["is_ended"])
                # Ended `missed` event IS visible when `include_ended = True`
                self.assertIn(ev_ended_missed_u1, by_id_all)
                self.assertEqual(by_id_all[ev_ended_missed_u1]["subscription"]["status"], "missed")
                self.assertTrue(by_id_all[ev_ended_missed_u1]["is_ended"])
                # Cancelled never appears
                self.assertNotIn(ev_cancelled, by_id_all)

                # 3. Switch active user to U2 -> U2 does not see U2's done event, DOES see U1's done events
                self.active_user = User(user_id="U2", username="student_two", school_id=1)
                res_u2 = client.post(
                    "/api/client/discover",
                    json={"reference_now": ref_now, "include_completed": True},
                )
                self.assertEqual(res_u2.status_code, 200)
                ids_u2 = {int(e["event_id"]) for e in res_u2.json()["events"]}
                self.assertNotIn(ev_ended_done_u2_only, ids_u2)
                self.assertIn(ev_active_done_u1, ids_u2)
                self.assertIn(ev_ended_done_u1, ids_u2)

    def test_dashboard_returns_upcoming_3days_schedule_and_overview_cards(self) -> None:
        from datetime import datetime, timedelta
        from database.drl_db_manager import UTC7_TIMEZONE

        html = (PROJECT_ROOT / "src" / "frontend" / "client.html").read_text(encoding="utf-8")
        self.assertIn('id="overviewPetCard"', html)
        self.assertIn('id="overviewUpcomingAgenda"', html)
        self.assertNotIn('id="overviewCriteriaList"', html)

        now_dt = datetime.now(UTC7_TIMEZONE)
        d0 = now_dt.date()
        d1 = d0 + timedelta(days=1)
        d2 = d0 + timedelta(days=2)
        d3 = d0 + timedelta(days=3)
        d_prev = d0 - timedelta(days=1)

        ev_today = self._insert_event(
            "Event Today",
            start_iso=f"{d0.isoformat()}T09:00:00+07:00",
            end_iso=f"{d0.isoformat()}T11:00:00+07:00",
        )
        ev_multi = self._insert_event(
            "Event Tomorrow To DayAfter",
            start_iso=f"{d1.isoformat()}T14:00:00+07:00",
            end_iso=f"{d2.isoformat()}T17:00:00+07:00",
        )
        ev_too_far = self._insert_event(
            "Event Day +3",
            start_iso=f"{d3.isoformat()}T08:00:00+07:00",
            end_iso=f"{d3.isoformat()}T10:00:00+07:00",
        )
        ev_yesterday = self._insert_event(
            "Event Yesterday",
            start_iso=f"{d_prev.isoformat()}T08:00:00+07:00",
            end_iso=f"{d_prev.isoformat()}T10:00:00+07:00",
        )
        ev_untracked_today = self._insert_event(
            "Untracked Today Event",
            start_iso=f"{d0.isoformat()}T15:00:00+07:00",
            end_iso=f"{d0.isoformat()}T17:00:00+07:00",
        )
        for sub_eid in (ev_today, ev_multi, ev_too_far, ev_yesterday):
            self.db.insert_record(
                "event_subscription",
                {"user_id": "U1", "event_id": sub_eid, "status": "registered"},
                raise_on_error=True,
            )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                res = client.get("/api/client/dashboard")
                self.assertEqual(res.status_code, 200)
                up3 = res.json()["upcoming_3days"]
                self.assertEqual(len(up3["days"]), 3)
                self.assertEqual([d["label"] for d in up3["days"]], ["Hôm nay", "Ngày mai", "Ngày mốt"])
                self.assertEqual([e["event_id"] for e in up3["days"][0]["events"]], [ev_today])
                self.assertEqual([e["event_id"] for e in up3["days"][1]["events"]], [ev_multi])
                self.assertEqual([e["event_id"] for e in up3["days"][2]["events"]], [ev_multi])
                all_ids = {int(e["event_id"]) for e in up3["events"]}
                self.assertEqual(all_ids, {ev_today, ev_multi})
                self.assertNotIn(ev_too_far, all_ids)
                self.assertNotIn(ev_yesterday, all_ids)
                self.assertNotIn(ev_untracked_today, all_ids)

    def test_discover_hides_non_current_semester_events_by_default(self) -> None:
        ref_now = "2026-12-04T12:00:00+07:00"  # HK1, 26-27

        ev_cur_sem = self._insert_event(
            "Current Semester Active",
            start_iso="2026-12-10T08:00:00+07:00",
            end_iso="2026-12-10T11:00:00+07:00",
        )
        ev_old_sem_no_dates = self._insert_event(
            "Old Semester Without Dates",
            created_at="2026-03-10T08:00:00+07:00",
        )
        ev_old_sem_dated = self._insert_event(
            "Old Semester Dated",
            start_iso="2026-06-10T08:00:00+07:00",
            end_iso="2026-06-10T11:00:00+07:00",
        )
        ev_other_sem_future_end = self._insert_event(
            "Future Semester Upcoming",
            start_iso="2027-02-10T08:00:00+07:00",
            end_iso="2027-02-10T11:00:00+07:00",
        )
        ev_cur_sem_ended = self._insert_event(
            "Current Semester Ended",
            start_iso="2026-11-20T08:00:00+07:00",
            end_iso="2026-11-20T11:00:00+07:00",
        )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                # Default discover (`semester` omitted/`all`): hides strictly past semesters & ended events,
                # while keeping current active AND future-semester upcoming events visible.
                res = client.post("/api/client/discover", json={"reference_now": ref_now})
                self.assertEqual(res.status_code, 200)
                ids = {int(e["event_id"]) for e in res.json()["events"]}
                self.assertEqual(ids, {ev_cur_sem, ev_other_sem_future_end})

                # Explicit semester filter still restricts to HK1, 26-27 only
                res_hk1 = client.post(
                    "/api/client/discover",
                    json={"reference_now": ref_now, "semester": "HK1, 26-27"},
                )
                self.assertEqual(res_hk1.status_code, 200)
                self.assertEqual({int(e["event_id"]) for e in res_hk1.json()["events"]}, {ev_cur_sem})

                res_inc = client.post(
                    "/api/client/discover",
                    json={"reference_now": ref_now, "include_ended": True},
                )
                self.assertEqual(res_inc.status_code, 200)
                by_id = {int(e["event_id"]): e for e in res_inc.json()["events"]}
                self.assertEqual(
                    set(by_id.keys()),
                    {
                        ev_cur_sem,
                        ev_old_sem_no_dates,
                        ev_old_sem_dated,
                        ev_other_sem_future_end,
                        ev_cur_sem_ended,
                    },
                )
                self.assertFalse(by_id[ev_cur_sem]["is_ended"])
                self.assertTrue(by_id[ev_old_sem_no_dates]["is_ended"])
                self.assertTrue(by_id[ev_old_sem_dated]["is_ended"])
                self.assertFalse(by_id[ev_other_sem_future_end]["is_ended"])
                self.assertTrue(by_id[ev_cur_sem_ended]["is_ended"])


if __name__ == "__main__":
    unittest.main()
