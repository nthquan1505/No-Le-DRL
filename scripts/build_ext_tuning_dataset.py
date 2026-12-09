#!/usr/bin/env python3
"""Build Gemini Vertex AI SFT & ChatML JSONL tuning datasets from `testing_data/posts/sample_*.txt`.

Usage:
    .venv/Scripts/python.exe scripts/build_ext_tuning_dataset.py --limit 250
    .venv/Scripts/python.exe scripts/build_ext_tuning_dataset.py --limit 250 --use-llm
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import random
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.extraction.contracts import RawIngestionItem, UTC7
from src.extraction.heuristics import heuristic_extract_item
from src.extraction.prompts import SYSTEM_INSTRUCTION, build_batch_prompt

SAMPLE_NUM_RE = re.compile(r"sample_(\d+)\.txt$", re.IGNORECASE)
YEAR_HINT_RE = re.compile(r"\b(?:0?[1-9]|[12]\d|3[01])[/\-\.](?:0?[1-9]|1[0-2])[/\-\.](202[4-7])\b")


def load_non_event_ids(posts_dir: Path) -> Set[int]:
    path = posts_dir / "non_event.txt"
    if not path.is_file():
        return set()
    ids: Set[int] = set()
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if s.isdigit():
            ids.add(int(s))
    return ids


def parse_sample_file(path: Path) -> Tuple[int, RawIngestionItem]:
    m = SAMPLE_NUM_RE.search(path.name)
    num = int(m.group(1)) if m else 0
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    lines = raw.splitlines()
    post_url: Optional[str] = None
    source_name = "Facebook Fanpage"
    body = raw

    if lines and lines[0].strip().startswith(("http://", "https://")):
        post_url = lines[0].strip()
        body = "\n".join(lines[1:]).strip()
        parsed = urlparse(post_url)
        segs = [s for s in (parsed.path or "").split("/") if s]
        if segs:
            source_name = segs[0]

    # Infer a realistic published_at year from explicit recent dates in the post (2024-2027)
    ref_year = 2025
    years = [int(y) for y in YEAR_HINT_RE.findall(body)]
    if years:
        ref_year = max(years)
    published_at = datetime(ref_year, 10, 1, 9, 0, tzinfo=UTC7)

    item = RawIngestionItem(
        source_id=f"sample_{num:03d}",
        source_type="facebook",
        source_name=source_name,
        published_at=published_at,
        subject="",
        content=body,
        post_url=post_url,
    )
    return num, item


def draft_to_schema_dict(item: RawIngestionItem, is_known_non_event: bool) -> Dict[str, Any]:
    if is_known_non_event:
        return {
            "source_id": item.source_id,
            "classification": "not_event",
            "reason": "non_event_announcement_or_recap",
            "title": "",
            "description": "",
            "keywords": [],
            "is_online": False,
            "reg_start_datetime": None,
            "reg_end_datetime": None,
            "event_start_datetime": None,
            "event_end_datetime": None,
            "location": "",
            "fee": "",
            "target_audience": [],
            "topic": [],
            "format": [],
            "award": "",
            "organizer": "",
            "registration_url": None,
        }

    draft = heuristic_extract_item(item)
    if draft.classification == "not_event":
        return {
            "source_id": item.source_id,
            "classification": "not_event",
            "reason": draft.reason or "not_event",
            "title": "",
            "description": "",
            "keywords": [],
            "is_online": False,
            "reg_start_datetime": None,
            "reg_end_datetime": None,
            "event_start_datetime": None,
            "event_end_datetime": None,
            "location": "",
            "fee": "",
            "target_audience": [],
            "topic": [],
            "format": [],
            "award": "",
            "organizer": "",
            "registration_url": None,
        }

    return {
        "source_id": item.source_id,
        "classification": draft.classification,
        "reason": draft.reason or "active_university_event",
        "title": draft.title,
        "description": draft.description,
        "keywords": list(draft.keywords),
        "is_online": bool(draft.is_online),
        "reg_start_datetime": draft.reg_start_datetime,
        "reg_end_datetime": draft.reg_end_datetime,
        "event_start_datetime": draft.event_start_datetime,
        "event_end_datetime": draft.event_end_datetime,
        "location": draft.location,
        "fee": draft.fee,
        "target_audience": list(draft.target_audience),
        "topic": list(draft.topic),
        "format": list(draft.format),
        "award": draft.award,
        "organizer": draft.organizer,
        "registration_url": draft.registration_url,
    }


def build_vertex_record(user_prompt: str, target_json_str: str) -> Dict[str, Any]:
    return {
        "systemInstruction": {
            "role": "system",
            "parts": [{"text": SYSTEM_INSTRUCTION}],
        },
        "contents": [
            {"role": "user", "parts": [{"text": user_prompt}]},
            {"role": "model", "parts": [{"text": target_json_str}]},
        ],
    }


def build_chatml_record(user_prompt: str, target_json_str: str) -> Dict[str, Any]:
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": target_json_str},
        ]
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export EXT tuning JSONL datasets from testing_data/posts.")
    parser.add_argument("--posts-dir", type=Path, default=PROJECT_ROOT / "testing_data" / "posts")
    parser.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "data" / "generated")
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--val-ratio", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    sample_files = sorted(
        (p for p in args.posts_dir.glob("sample_*.txt") if SAMPLE_NUM_RE.search(p.name)),
        key=lambda p: int(SAMPLE_NUM_RE.search(p.name).group(1)),  # type: ignore[union-attr]
    )[: args.limit]

    if not sample_files:
        print(f"No sample_*.txt files found in {args.posts_dir}")
        return 1

    non_event_ids = load_non_event_ids(args.posts_dir)
    pairs: List[Tuple[str, str, str]] = []  # (classification, user_prompt, target_json_str)

    stats = {"total": 0, "events": 0, "not_event": 0, "with_start_dt": 0, "with_reg_url": 0}
    for path in sample_files:
        num, item = parse_sample_file(path)
        target_obj = draft_to_schema_dict(item, is_known_non_event=(num in non_event_ids))
        user_prompt = build_batch_prompt([item])
        target_json_str = json.dumps([target_obj], ensure_ascii=False)

        cls = target_obj["classification"]
        stats["total"] += 1
        if cls == "not_event":
            stats["not_event"] += 1
        else:
            stats["events"] += 1
            if target_obj.get("event_start_datetime"):
                stats["with_start_dt"] += 1
            if target_obj.get("registration_url"):
                stats["with_reg_url"] += 1
        pairs.append((cls, user_prompt, target_json_str))

    # Stratified train/val split
    rng = random.Random(args.seed)
    pos = [p for p in pairs if p[0] != "not_event"]
    neg = [p for p in pairs if p[0] == "not_event"]
    rng.shuffle(pos)
    rng.shuffle(neg)

    n_val_pos = max(1, int(round(len(pos) * args.val_ratio))) if pos else 0
    n_val_neg = max(1, int(round(len(neg) * args.val_ratio))) if neg else 0

    val_set = pos[:n_val_pos] + neg[:n_val_neg]
    train_set = pos[n_val_pos:] + neg[n_val_neg:]
    rng.shuffle(train_set)
    rng.shuffle(val_set)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    vertex_train = args.out_dir / "ext_train.jsonl"
    vertex_val = args.out_dir / "ext_val.jsonl"
    chatml_train = args.out_dir / "ext_train_chatml.jsonl"
    chatml_val = args.out_dir / "ext_val_chatml.jsonl"

    def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
        with path.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    _write_jsonl(vertex_train, [build_vertex_record(u, t) for _, u, t in train_set])
    _write_jsonl(vertex_val, [build_vertex_record(u, t) for _, u, t in val_set])
    _write_jsonl(chatml_train, [build_chatml_record(u, t) for _, u, t in train_set])
    _write_jsonl(chatml_val, [build_chatml_record(u, t) for _, u, t in val_set])

    print(f"Processed {stats['total']} samples from {args.posts_dir}")
    print(
        f"  Events: {stats['events']} (with event_start_datetime: {stats['with_start_dt']}, "
        f"with registration_url: {stats['with_reg_url']}) | not_event: {stats['not_event']}"
    )
    print(f"  Train split: {len(train_set)} | Val split: {len(val_set)}")
    print(f"  Vertex AI JSONL: {vertex_train} , {vertex_val}")
    print(f"  ChatML JSONL:    {chatml_train} , {chatml_val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
