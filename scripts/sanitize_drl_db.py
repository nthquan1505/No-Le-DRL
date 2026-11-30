"""One-shot SQLite cleaner bringing historical `drl_database.db` rows up to `[EXT]` hygiene rules.

Fixes pre-fix extraction debt audited by `evaluation/regex_sanity/eval_regex_sanity.py` (`5_db_audit`):
  1. Mis-geocoded HCMUS CS1 (`227 Nguyễn Văn Cừ`) rows tagged with CS2 (`Linh Trung`) coordinates.
  2. False `"AI"` topic tags injected by case-insensitive `"ai"` pronoun matching.
  3. Out-of-vocabulary `topic` / `format` entries not in `ALLOWED_TOPICS` / `ALLOWED_FORMATS`.
  4. Raw `http://` / `https://` URLs inside `events.keywords`.
  5. Inverted deadlines where `reg_end_datetime > event_start_datetime`.
  6. Malformed `rubric.max_credit` values if any row fails JSON list parsing.

Usage:
  python3 scripts/sanitize_drl_db.py --dry-run
  python3 scripts/sanitize_drl_db.py --apply
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import DRLDatabaseManager  # noqa: E402
from src.extraction.contracts import ALLOWED_FORMATS, ALLOWED_TOPICS  # noqa: E402
from src.extraction.geocoder import EventGeocoder  # noqa: E402

CS2_COORD = "10.875809,106.799178"
AI_REAL_RE = re.compile(
    r"\b(?:AI|artificial intelligence|trí tuệ nhân tạo|machine learning|deep learning|llm|genai)\b"
)
_TOPIC_MAP = {t.lower(): t for t in ALLOWED_TOPICS}
_FORMAT_MAP = {f.lower(): f for f in ALLOWED_FORMATS}


def sanitize_database(db_path: Path, apply: bool = False) -> Dict[str, int]:
    db = DRLDatabaseManager(db_path=db_path)
    geo = EventGeocoder(cache_path=None, enable_network_geocoding=False)
    stats = {
        "events_scanned": 0,
        "events_updated": 0,
        "cs1_fixed": 0,
        "false_ai_removed": 0,
        "vocab_clamped": 0,
        "kw_urls_removed": 0,
        "reg_end_cleared": 0,
        "rubric_fixed": 0,
    }

    try:
        rows = db.fetch_all("SELECT * FROM events;", table="events")
        stats["events_scanned"] = len(rows)

        for r in rows:
            eid = int(r["event_id"])
            title = str(r.get("title") or "")
            desc = str(r.get("description") or "")
            loc = str(r.get("location") or "")
            coord = r.get("coordinate")
            sources = str(r.get("sources") or "")
            is_online = bool(r.get("is_online"))
            reg_end = r.get("reg_end_datetime")
            ev_start = r.get("event_start_datetime")

            topics: List[str] = list(r.get("topic") or [])
            formats: List[str] = list(r.get("format") or [])
            kws: List[str] = list(r.get("keywords") or [])

            updates: Dict[str, Any] = {}

            # 1. CS1 ("227 Nguyễn Văn Cừ") mis-geocoded to CS2
            if "227 nguyễn văn cừ" in loc.lower() and coord == CS2_COORD:
                new_coord, _ = geo.resolve(loc, sources=sources, is_online=is_online)
                if new_coord and new_coord != coord:
                    updates["coordinate"] = new_coord
                    stats["cs1_fixed"] += 1

            # 2 & 3. False "AI" + out-of-vocab topic/format clamping
            has_real_ai = bool(AI_REAL_RE.search(f"{title} {desc}"))
            clean_topics: List[str] = []
            seen_t: set[str] = set()
            for t in topics:
                canon = _TOPIC_MAP.get(str(t or "").strip().lower())
                if not canon:
                    stats["vocab_clamped"] += 1
                    continue
                if canon == "AI" and not has_real_ai:
                    stats["false_ai_removed"] += 1
                    continue
                if canon.lower() not in seen_t:
                    seen_t.add(canon.lower())
                    clean_topics.append(canon)
            if clean_topics != topics:
                updates["topic"] = clean_topics

            clean_formats: List[str] = []
            seen_f: set[str] = set()
            for f in formats:
                canon_f = _FORMAT_MAP.get(str(f or "").strip().lower())
                if not canon_f:
                    stats["vocab_clamped"] += 1
                    continue
                if canon_f.lower() not in seen_f:
                    seen_f.add(canon_f.lower())
                    clean_formats.append(canon_f)
            if clean_formats != formats:
                updates["format"] = clean_formats

            # 4. Raw URLs in keywords
            clean_kws = [
                k for k in kws if "http://" not in str(k).lower() and "https://" not in str(k).lower()
            ]
            if len(clean_kws) != len(kws):
                stats["kw_urls_removed"] += len(kws) - len(clean_kws)
                updates["keywords"] = clean_kws

            # 5. Inverted reg_end > event_start
            if reg_end and ev_start and str(reg_end) > str(ev_start):
                updates["reg_end_datetime"] = None
                stats["reg_end_cleared"] += 1

            if updates:
                stats["events_updated"] += 1
                if apply:
                    db.update_records("events", updates, {"event_id": eid})

        # 6. Rubric JSON check
        rubric_rows = db.fetch_all("SELECT school_id, max_credit FROM rubric;", table="rubric")
        for rr in rubric_rows:
            mc = rr.get("max_credit")
            if isinstance(mc, list):
                continue
            try:
                parsed = json.loads(str(mc))
                if not isinstance(parsed, list):
                    raise ValueError("not a list")
            except Exception:
                stats["rubric_fixed"] += 1
                if apply:
                    db.update_records("rubric", {"max_credit": "[30, 25, 25, 20, 30]"}, {"school_id": rr["school_id"]})
    finally:
        if hasattr(db, "close"):
            db.close()

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Sanitize legacy extraction anomalies in drl_database.db.")
    parser.add_argument("--db", type=Path, default=PROJECT_ROOT / "drl_database.db")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Report planned fixes without mutating the DB")
    group.add_argument("--apply", action="store_true", help="Apply fixes in place to drl_database.db")
    args = parser.parse_args()

    stats = sanitize_database(args.db, apply=bool(args.apply))
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] {args.db}: {json.dumps(stats, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
