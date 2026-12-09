"""Tests for multi-fanpage batch manual scrape on the admin page."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from src.backend import admin_controller
from src.model.schemas import RefetchExtractRequest


def _make_fp(fp_id: int, slug: str, name: str, url: str):
    fp = SimpleNamespace(id=fp_id, slug=slug, name=name, url=url)
    fp.to_dict = lambda: {"id": fp_id, "slug": slug, "name": name, "url": url}
    return fp


class TestAdminBatchScrape(unittest.TestCase):
    def setUp(self) -> None:
        self.fps = [
            (_make_fp(1, "fp-one", "Fanpage One", "https://facebook.com/fp-one"), 3),
            (_make_fp(2, "fp-two", "Fanpage Two", "https://facebook.com/fp-two"), 5),
            (_make_fp(3, "fp-three", "Fanpage Three", "https://facebook.com/fp-three"), 1),
        ]

    def test_batch_refetch_extract_selected_fanpages_with_per_page_limits(self) -> None:
        scraped_urls = []
        analyzed_calls = []

        async def fake_scrape(url: str, scroll_count: int = 2):
            scraped_urls.append((url, scroll_count))
            items = [{"post_id": f"{url}-{i}", "content": f"Post {i}"} for i in range(10)]
            return ("Resolved Title", items)

        def fake_analyze(fp_id: int, limit: int = 5, force_recheck: bool = True, scraped_items=None):
            analyzed_calls.append((fp_id, limit, len(scraped_items or []), force_recheck))
            return {"events": 1, "llm_calls": 1, "updated": 0, "errors": 0}

        body = RefetchExtractRequest(
            fanpages=["1", "3", "fp-one"],  # duplicate ID/slug should be deduplicated
            limit=5,
            fanpage_limits={"1": 2, "3": 4},
            force_recheck=False,
        )

        with (
            patch.object(admin_controller, "list_fanpages", return_value=self.fps),
            patch.object(admin_controller, "scrape_fanpage", side_effect=fake_scrape),
            patch.object(admin_controller, "update_fanpage_metadata", return_value=None),
            patch.object(admin_controller, "save_posts", side_effect=lambda fp_id, items: items),
            patch.object(admin_controller, "analyze_fanpage_posts", side_effect=fake_analyze),
            patch.object(admin_controller, "sync_all_event_folders", return_value=None),
            patch.object(admin_controller.asyncio, "sleep", new=AsyncMock()),
            patch.object(admin_controller.manager, "broadcast_to_all", new=AsyncMock()),
            patch.object(admin_controller.manager, "on_new_posts_scraped", new=AsyncMock()),
            patch.object(admin_controller.manager, "on_events_updated", new=AsyncMock()),
        ):
            res = asyncio.run(admin_controller.admin_refetch_and_extract(body))

        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["fanpages_processed"], 2)
        self.assertEqual(res["posts_fetched"], 6)  # 2 + 4
        self.assertEqual([u for u, _ in scraped_urls], [
            "https://facebook.com/fp-one",
            "https://facebook.com/fp-three",
        ])
        self.assertEqual(analyzed_calls, [
            (1, 2, 2, False),
            (3, 4, 4, False),
        ])

    def test_batch_refetch_empty_list_returns_400(self) -> None:
        body = RefetchExtractRequest(fanpages=[])
        with patch.object(admin_controller, "list_fanpages", return_value=self.fps):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(admin_controller.admin_refetch_and_extract(body))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_batch_refetch_unmatched_list_returns_404(self) -> None:
        body = RefetchExtractRequest(fanpages=["999", "nonexistent"])
        with patch.object(admin_controller, "list_fanpages", return_value=self.fps):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(admin_controller.admin_refetch_and_extract(body))
        self.assertEqual(ctx.exception.status_code, 404)

    def test_admin_frontend_has_multi_select_controls(self) -> None:
        root = Path(__file__).resolve().parents[1]
        html = (root / "src" / "frontend" / "admin.html").read_text(encoding="utf-8")
        js = (root / "src" / "frontend" / "admin.js").read_text(encoding="utf-8")

        self.assertIn('id="fpSelectAllCheckbox"', html)
        self.assertIn('id="queueSelectedScrapeBtn"', html)
        self.assertIn("rescrapeSelectedFanpages()", html)
        self.assertIn("loadFanpages({ force: true })", html)
        self.assertIn("function toggleFanpageSelection(", js)
        self.assertIn("function toggleSelectAllFanpages(", js)
        self.assertIn("async function rescrapeSelectedFanpages(", js)
        self.assertIn("ADMIN_FANPAGES_CACHE_KEY", js)
        self.assertIn("function invalidateFanpagesCache(", js)

    def test_admin_list_fanpages_caches_and_invalidates(self) -> None:
        admin_controller.invalidate_fanpages_cache()
        mock_list = MagicMock(return_value=self.fps)
        mock_events = MagicMock(return_value=[])
        mock_count = MagicMock(return_value=2)

        with (
            patch.object(admin_controller, "list_fanpages", mock_list),
            patch.object(admin_controller, "get_all_events", mock_events),
            patch.object(admin_controller, "count_fanpage_events_file", mock_count),
        ):
            first = admin_controller.admin_list_fanpages(force=False)
            second = admin_controller.admin_list_fanpages(force=False)
            self.assertEqual(len(first), 3)
            self.assertEqual(first, second)
            self.assertEqual(mock_list.call_count, 1)
            self.assertEqual(mock_events.call_count, 1)

            # force=True bypasses cache
            admin_controller.admin_list_fanpages(force=True)
            self.assertEqual(mock_list.call_count, 2)

            # invalidate_fanpages_cache forces reload on next non-forced call
            admin_controller.invalidate_fanpages_cache()
            admin_controller.admin_list_fanpages(force=False)
            self.assertEqual(mock_list.call_count, 3)

        admin_controller.invalidate_fanpages_cache()


if __name__ == "__main__":
    unittest.main()
