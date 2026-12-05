"""Tests for the 'Đang theo dõi' (`/client/following`) tab and 'Online' filter in 'Khám phá'."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import DRLDatabaseManager
from src.backend import client_controller as client_ctrl
from src.backend import page_controller as page_ctrl
from src.model import User, require_current_user

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ClientFollowingAndOnlineFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_following_test_"))
        self.db_path = self.tmp_dir / "test_following.db"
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
                "username": "sv_test",
                "school_id": 1,
                "start_year": 2025,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "credits": [0, 0, 0, 0, 0],
            },
            raise_on_error=True,
        )

        self.active_user = User(user_id="U1", username="sv_test", school_id=1)
        self.app = FastAPI()
        self.app.include_router(page_ctrl.router)
        self.app.include_router(client_ctrl.router)
        self.app.dependency_overrides[require_current_user] = lambda: self.active_user

    def tearDown(self) -> None:
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _insert_event(
        self,
        title: str,
        *,
        is_online: bool = False,
        formats: list[str] | None = None,
        registration_url: str | None = None,
        semester: str = "HK1, 26-27",
        min_credit: int = 5,
        reg_end_iso: str = "2026-12-20T23:59:00+07:00",
        start_iso: str = "2026-12-25T08:00:00+07:00",
        end_iso: str = "2026-12-25T11:00:00+07:00",
    ) -> int:
        eid = self.db.insert_record(
            "events",
            {
                "title": title,
                "description": f"Mô tả {title}",
                "category": 1,
                "min_credit": min_credit,
                "is_online": is_online,
                "format": formats or [],
                "registration_url": registration_url,
                "semester": semester,
                "reg_end_datetime": reg_end_iso,
                "event_start_datetime": start_iso,
                "event_end_datetime": end_iso,
                "is_cancelled": False,
            },
            raise_on_error=True,
        )
        assert eid is not None
        return int(eid)

    def test_client_following_route_auth_and_html_markup(self) -> None:
        with TestClient(self.app) as client:
            with patch.object(page_ctrl, "get_current_user_optional", return_value=None):
                res_unauth = client.get("/client/following", follow_redirects=False)
                self.assertEqual(res_unauth.status_code, 302)
                self.assertEqual(res_unauth.headers["location"], "/login")

            with patch.object(page_ctrl, "get_current_user_optional", return_value=self.active_user):
                res_auth = client.get("/client/following")
                self.assertEqual(res_auth.status_code, 200)
                html = res_auth.text
                self.assertIn('/client.css?v=16"', html)
                self.assertIn('/client.js?v=16"', html)
                self.assertNotIn('id="navTabFollowing"', html)
                self.assertNotIn('id="tab-following"', html)

                idx_discover = html.index('id="tab-discover"')
                idx_discover_end = html.index("</section>", idx_discover)
                discover_section = html[idx_discover:idx_discover_end]

                self.assertIn('id="discoverSubTabAll"', discover_section)
                self.assertIn('id="discoverSubTabFollowing"', discover_section)
                self.assertIn('id="navFollowingBadge"', discover_section)
                self.assertIn('id="discoverSubViewAll"', discover_section)
                self.assertIn('id="discoverSubViewFollowing"', discover_section)
                self.assertIn('id="followingSemesterSelect"', discover_section)
                self.assertIn('id="followingStatusSelect"', discover_section)
                self.assertIn('id="followingIncludeMissedCheck"', discover_section)
                self.assertIn('id="followingSortSelect"', discover_section)
                self.assertIn('id="followingSearchInput"', discover_section)
                self.assertIn('id="followingFeedList"', discover_section)
                self.assertIn('id="onlineOnlyCheck"', discover_section)
                self.assertIn("Chỉ hiện hoạt động Online", discover_section)

    def test_following_subscription_lifecycle_and_discover_online_fields(self) -> None:
        ev_online = self._insert_event(
            "Webinar AI Online",
            is_online=True,
            formats=["Online"],
            registration_url="https://forms.gle/ai-webinar",
            min_credit=6,
        )
        ev_hybrid = self._insert_event(
            "Hội thảo Hybrid KHTN",
            is_online=False,
            formats=["Online", "Offline"],
            min_credit=4,
        )
        ev_offline = self._insert_event(
            "Ngày hội Offline Linh Trung",
            is_online=False,
            formats=["Offline"],
            min_credit=8,
        )

        with patch.object(client_ctrl, "get_drl_db", return_value=self.db):
            with TestClient(self.app) as client:
                # Subscribe to online event (has registration_url -> defaults to 'interested')
                sub_res = client.post("/api/client/subscriptions", json={"event_id": ev_online})
                self.assertEqual(sub_res.status_code, 200)
                self.assertEqual(sub_res.json()["subscription_status"], "interested")

                # Subscribe to hybrid event (no registration_url -> defaults to 'registered')
                sub_res2 = client.post("/api/client/subscriptions", json={"event_id": ev_hybrid})
                self.assertEqual(sub_res2.status_code, 200)
                self.assertEqual(sub_res2.json()["subscription_status"], "registered")

                dash = client.get("/api/client/dashboard").json()
                subs_by_id = {int(s["event_id"]): s for s in dash["subscriptions"]}
                self.assertEqual(subs_by_id[ev_online]["status"], "interested")
                self.assertEqual(subs_by_id[ev_hybrid]["status"], "registered")

                # Discover returns online/format metadata for all non-done events
                disc = client.post(
                    "/api/client/discover",
                    json={"reference_now": "2026-12-05T12:00:00+07:00"},
                ).json()
                disc_by_id = {int(e["event_id"]): e for e in disc["events"]}
                self.assertTrue(disc_by_id[ev_online]["is_online"])
                self.assertEqual(disc_by_id[ev_hybrid]["format"], ["Online", "Offline"])
                self.assertFalse(disc_by_id[ev_offline]["is_online"])

                # Unfollow (`DELETE /api/client/subscriptions/{id}`) removes from dashboard subscriptions
                del_res = client.delete(f"/api/client/subscriptions/{ev_online}")
                self.assertEqual(del_res.status_code, 200)
                remaining_ids = {int(s["event_id"]) for s in del_res.json()["dashboard"]["subscriptions"]}
                self.assertNotIn(ev_online, remaining_ids)
                self.assertIn(ev_hybrid, remaining_ids)

    def test_frontend_js_following_tab_and_online_filter_logic(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js not available in PATH")

        js_path = PROJECT_ROOT / "src" / "frontend" / "client.js"
        harness = r"""
const fs = require('fs');
const vm = require('vm');

const code = fs.readFileSync(process.argv[1], 'utf8');

const elements = new Map();
function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains: (c) => set.has(c),
  };
}

function getEl(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      id,
      value: '',
      checked: false,
      disabled: false,
      hidden: false,
      innerHTML: '',
      textContent: '',
      style: {},
      classList: makeClassList(),
      addEventListener: () => {},
      setAttribute: () => {},
      removeAttribute: () => {},
    });
  }
  return elements.get(id);
}

// Seed default control values matching client.html
getEl('catCheckAll').checked = true;
getEl('discoverSemesterSelect').value = 'all';
getEl('discoverSortSelect').value = 'newest';
getEl('onlineOnlyCheck').checked = false;
getEl('followingSemesterSelect').value = 'all';
getEl('followingStatusSelect').value = 'active';
getEl('followingSortSelect').value = 'deadline';
getEl('followingIncludeMissedCheck').checked = false;
getEl('navFollowingBadge').hidden = true;

const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Set,
  Map,
  JSON,
  Promise,
  encodeURIComponent,
  decodeURIComponent,
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: () => 1,
  cancelAnimationFrame: () => {},
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  history: { pushState: () => {} },
  location: { pathname: '/client/following', href: 'http://localhost/client/following' },
  window: null,
  document: {
    getElementById: (id) => getEl(id),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    body: { appendChild: () => {} },
    createElement: () => ({ style: {}, click: () => {}, remove: () => {} }),
  },
  fetch: async () => ({ ok: true, status: 200, json: async () => ({}) }),
};
sandbox.window = {
  location: sandbox.location,
  history: sandbox.history,
  addEventListener: () => {},
  scrollTo: () => {},
  innerWidth: 1280,
  innerHeight: 800,
};

vm.createContext(sandbox);
vm.runInContext(code, sandbox);

// 1. Route resolution & sub-tab UI inside Discover
const resolvedTab = vm.runInContext("_resolveClientTabFromPath('/client/following')", sandbox);
const tabPath = vm.runInContext("CLIENT_TAB_PATHS.following", sandbox);
vm.runInContext("switchDiscoverSubTab('following');", sandbox);
const subFollowingState = {
  activeTab: vm.runInContext("state.activeTab", sandbox),
  discoverSubTab: vm.runInContext("state.discoverSubTab", sandbox),
  navDiscoverActive: getEl('navTabDiscover').classList.contains('active'),
  tabDiscoverActive: getEl('tab-discover').classList.contains('active'),
  subFolBtnActive: getEl('discoverSubTabFollowing').classList.contains('active'),
  subAllBtnActive: getEl('discoverSubTabAll').classList.contains('active'),
  subFolViewActive: getEl('discoverSubViewFollowing').classList.contains('active'),
  subAllViewActive: getEl('discoverSubViewAll').classList.contains('active'),
};
vm.runInContext("switchDiscoverSubTab('all');", sandbox);
const subAllState = {
  activeTab: vm.runInContext("state.activeTab", sandbox),
  discoverSubTab: vm.runInContext("state.discoverSubTab", sandbox),
  subFolViewActive: getEl('discoverSubViewFollowing').classList.contains('active'),
  subAllViewActive: getEl('discoverSubViewAll').classList.contains('active'),
};

// 2. Discover Online filter (online + hybrid kept, offline excluded, reset clears)
vm.runInContext(`
  state.allEvents = [
    { event_id: 101, title: 'Evt Online', is_online: true, format: ['Online'], is_open: true, is_ended: false, category: 1, min_credit: 5 },
    { event_id: 102, title: 'Evt Hybrid', is_online: false, format: ['Online', 'Offline'], is_open: true, is_ended: false, category: 3, min_credit: 4 },
    { event_id: 103, title: 'Evt Offline', is_online: false, format: ['Offline'], is_open: true, is_ended: false, category: 2, min_credit: 6 }
  ];
  document.getElementById('onlineOnlyCheck').checked = true;
  onOnlineOnlyToggle(true);
`, sandbox);
const onlineFilteredIds = vm.runInContext("state.filteredEvents.map(e => e.event_id)", sandbox);

vm.runInContext("resetDiscoverFilters();", sandbox);
const afterResetIds = vm.runInContext("state.filteredEvents.map(e => e.event_id)", sandbox);
const onlineCheckboxAfterReset = getEl('onlineOnlyCheck').checked;

// 3. Following tab filtering, sorting, badge count, expected points, and CTA rendering
vm.runInContext(`
  state.dashboard = {
    summary: { total_score: 20, categories: [] },
    subscriptions: [
      {
        event_id: 1,
        status: 'interested',
        role: 'participant',
        display_points: 5,
        event: {
          event_id: 1,
          title: 'Talkshow AI',
          organizer: 'Khoa CNTT',
          semester: 'HK1, 26-27',
          is_online: true,
          is_open: true,
          is_ended: false,
          registration_url: 'https://forms.gle/talkshow',
          reg_end_datetime: '2026-12-18T23:59:00+07:00',
          event_start_datetime: '2026-12-20T09:00:00+07:00'
        }
      },
      {
        event_id: 2,
        status: 'registered',
        role: 'participant',
        display_points: 8,
        event: {
          event_id: 2,
          title: 'Hiến máu tình nguyện',
          organizer: 'Hội Sinh viên',
          semester: 'HK2, 25-26',
          is_online: false,
          is_open: true,
          is_ended: false,
          reg_end_datetime: '2026-12-10T23:59:00+07:00',
          event_start_datetime: '2026-12-12T07:30:00+07:00'
        }
      },
      {
        event_id: 3,
        status: 'missed',
        role: 'participant',
        display_points: 4,
        event: {
          event_id: 3,
          title: 'Sự kiện Đã Bỏ Lỡ',
          organizer: 'CLB Học thuật',
          semester: 'HK1, 26-27',
          is_online: false,
          is_open: false,
          is_ended: true,
          reg_end_datetime: '2026-11-01T23:59:00+07:00'
        }
      },
      {
        event_id: 4,
        status: 'done',
        role: 'participant',
        display_points: 10,
        event: {
          event_id: 4,
          title: 'Sự kiện Đã Hoàn Thành',
          organizer: 'Đoàn Trường',
          semester: 'HK1, 26-27',
          is_online: false,
          is_open: false,
          is_ended: true
        }
      }
    ]
  };
  updateFollowingNavBadge();
  renderFollowingTab();
`, sandbox);

const navBadgeText = getEl('navFollowingBadge').textContent;
const navBadgeHidden = getEl('navFollowingBadge').hidden;
const summaryCountDefault = getEl('followingSummaryCount').textContent;
const summaryPointsDefault = getEl('followingSummaryPoints').textContent;
const feedHtmlDefault = getEl('followingFeedList').innerHTML;

// Toggle include missed
getEl('followingIncludeMissedCheck').checked = true;
vm.runInContext("onFollowingIncludeMissedToggle(true);", sandbox);
const summaryCountWithMissed = getEl('followingSummaryCount').textContent;
const summaryPointsWithMissed = getEl('followingSummaryPoints').textContent;
const feedHtmlWithMissed = getEl('followingFeedList').innerHTML;

console.log(JSON.stringify({
  resolvedTab,
  tabPath,
  subFollowingState,
  subAllState,
  onlineFilteredIds,
  afterResetIds,
  onlineCheckboxAfterReset,
  navBadgeText,
  navBadgeHidden,
  summaryCountDefault,
  summaryPointsDefault,
  feedHtmlDefault,
  summaryCountWithMissed,
  summaryPointsWithMissed,
  feedHtmlWithMissed,
}));
"""
        proc = subprocess.run(
            [node_bin, "-e", harness, str(js_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        out = json.loads(proc.stdout.strip().splitlines()[-1])

        self.assertEqual(out["resolvedTab"], "following")
        self.assertEqual(out["tabPath"], "/client/following")
        self.assertEqual(out["subFollowingState"]["activeTab"], "discover")
        self.assertEqual(out["subFollowingState"]["discoverSubTab"], "following")
        self.assertTrue(out["subFollowingState"]["navDiscoverActive"])
        self.assertTrue(out["subFollowingState"]["tabDiscoverActive"])
        self.assertTrue(out["subFollowingState"]["subFolBtnActive"])
        self.assertFalse(out["subFollowingState"]["subAllBtnActive"])
        self.assertTrue(out["subFollowingState"]["subFolViewActive"])
        self.assertFalse(out["subFollowingState"]["subAllViewActive"])

        self.assertEqual(out["subAllState"]["activeTab"], "discover")
        self.assertEqual(out["subAllState"]["discoverSubTab"], "all")
        self.assertFalse(out["subAllState"]["subFolViewActive"])
        self.assertTrue(out["subAllState"]["subAllViewActive"])

        # Online filter keeps Online (101) and Hybrid (102), excludes Offline (103)
        self.assertEqual(sorted(out["onlineFilteredIds"]), [101, 102])
        self.assertEqual(sorted(out["afterResetIds"]), [101, 102, 103])
        self.assertFalse(out["onlineCheckboxAfterReset"])

        # Following badge & default view: includes interested (1) + registered (2); excludes missed (3) & done (4)
        self.assertEqual(out["navBadgeText"], "2")
        self.assertFalse(out["navBadgeHidden"])
        self.assertEqual(out["summaryCountDefault"], "2")
        self.assertEqual(out["summaryPointsDefault"], "Dự kiến +13 điểm ĐRL")
        self.assertIn("Talkshow AI", out["feedHtmlDefault"])
        self.assertIn("Hiến máu tình nguyện", out["feedHtmlDefault"])
        self.assertNotIn("Sự kiện Đã Bỏ Lỡ", out["feedHtmlDefault"])
        self.assertNotIn("Sự kiện Đã Hoàn Thành", out["feedHtmlDefault"])
        self.assertIn("Đăng ký ↗", out["feedHtmlDefault"])
        self.assertIn("Bỏ theo dõi", out["feedHtmlDefault"])
        # Sorted by nearest deadline first: event 2 (12-10) appears before event 1 (12-18)
        self.assertLess(
            out["feedHtmlDefault"].index("Hiến máu tình nguyện"),
            out["feedHtmlDefault"].index("Talkshow AI"),
        )

        # Including missed adds event 3 to list count (3), but does NOT inflate expected points (+13) and still excludes done (4)
        self.assertEqual(out["summaryCountWithMissed"], "3")
        self.assertEqual(out["summaryPointsWithMissed"], "Dự kiến +13 điểm ĐRL")
        self.assertIn("Sự kiện Đã Bỏ Lỡ", out["feedHtmlWithMissed"])
        self.assertNotIn("Sự kiện Đã Hoàn Thành", out["feedHtmlWithMissed"])


if __name__ == "__main__":
    unittest.main()
