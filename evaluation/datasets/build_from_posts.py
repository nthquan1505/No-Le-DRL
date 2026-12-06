#!/usr/bin/env python3
"""Build frozen labeled benchmark JSON (`evaluation/datasets/dev_001_100.json`)
from `posts/sample_001.txt .. sample_100.txt` and `posts/non_event.txt`.

Note:
  `posts/non_event.txt` only labels samples within `001..100` (41 non-events,
  59 events; min ID = 25, max ID = 99). Samples `101..250` are unlabeled and
  excluded from ground-truth scoring.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Set
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POSTS_DIR = REPO_ROOT / "posts"
DEFAULT_OUT = Path(__file__).resolve().parent / "dev_001_100.json"

FIXED_PUBLISHED_AT = "2026-11-01T09:00:00+07:00"
SKIP_PATH_HEADS = {"permalink.php", "story.php", "groups", "watch", "reel", "events"}


def _parse_non_event_ids(non_event_path: Path) -> Set[int]:
    ids: Set[int] = set()
    for line in non_event_path.read_text(encoding="utf-8").splitlines():
        token = line.strip()
        if token.isdigit():
            ids.add(int(token))
    return ids


def _extract_source_name(post_url: str | None) -> str:
    if not post_url:
        return "facebook"
    parsed = urlparse(post_url)
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0].lower() not in SKIP_PATH_HEADS:
        return parts[0]
    return "facebook"


def build_dev_dataset(posts_dir: Path, start: int = 1, end: int = 100) -> List[Dict[str, Any]]:
    non_event_ids = _parse_non_event_ids(posts_dir / "non_event.txt")
    records: List[Dict[str, Any]] = []

    for num in range(start, end + 1):
        sample_path = posts_dir / f"sample_{num:03d}.txt"
        raw_lines = sample_path.read_text(encoding="utf-8", errors="replace").splitlines()

        post_url: str | None = None
        body_start_idx = 0
        for idx, line in enumerate(raw_lines):
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(("http://", "https://")):
                post_url = stripped
                body_start_idx = idx + 1
            break

        content = "\n".join(raw_lines[body_start_idx:]).strip()
        is_event = num not in non_event_ids
        classification = "new_or_active_event" if is_event else "not_event"

        records.append(
            {
                "sample_id": f"sample_{num:03d}",
                "source_type": "facebook",
                "source_name": _extract_source_name(post_url),
                "published_at": FIXED_PUBLISHED_AT,
                "subject": "",
                "content": content,
                "post_url": post_url,
                "images_url": [],
                "ground_truth": {
                    "is_event": is_event,
                    "classification": classification,
                    "notes": "labeled via posts/non_event.txt",
                },
            }
        )
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Build dev_001_100.json from posts/ and non_event.txt")
    parser.add_argument("--posts-dir", type=Path, default=DEFAULT_POSTS_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    records = build_dev_dataset(args.posts_dir, start=1, end=100)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    n_events = sum(1 for r in records if r["ground_truth"]["is_event"])
    n_non_events = len(records) - n_events
    print(
        f"[build_from_posts] wrote {len(records)} items to {args.out} "
        f"(events={n_events}, non_events={n_non_events}; samples 101..250 excluded as unlabeled)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
