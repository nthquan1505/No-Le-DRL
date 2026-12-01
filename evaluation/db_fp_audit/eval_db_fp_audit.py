#!/usr/bin/env python3
"""Read-only False-Positive Audit of existing `drl_database.db` rows (`evaluation/db_fp_audit/`).

Re-runs the updated Stage-1 `reason_about_post()` pre-filter on every event row
currently stored in `drl_database.db` in two modes:
  1. `strict`   — `title` + `description` only.
  2. `enriched` — `title` + `description` + stored `registration_url` / `location` / `event_start_datetime`.

This separates likely non-event false positives (honor-roll, recap, admin notice,
behind-the-scenes, pure job ad) from real events whose summarized DB description
simply omitted registration CTAs.

Methodological caveat:
  `drl_database.db` only stores rows accepted by earlier extraction runs (no raw
  original posts and no rejected negatives). This audit measures potential
  **false positives / precision drift** inside the DB, NOT Recall.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.extraction.prefilter import reason_about_post

UTC7 = timezone(timedelta(hours=7))

HARD_DISQ_PREFIXES = (
    "disqualified:hard_non_event",
    "disqualified:routine_admin_notice",
    "disqualified:behind_the_scenes_or_companion",
    "disqualified:companion_faq_or_album",
    "disqualified:recap_or_congrats",
    "disqualified:pure_job_ad",
)


def _now_iso() -> str:
    return datetime.now(tz=UTC7).isoformat(timespec="seconds")


def _reason_bucket(reason: str) -> str:
    """Normalize a prefilter reason like 'disqualified:recap_or_congrats (...)' to its key."""
    if not reason:
        return "unknown"
    return reason.split(" (", 1)[0].strip()


def _parse_sources(raw_sources: Any) -> str:
    if not raw_sources:
        return ""
    if isinstance(raw_sources, list):
        return ", ".join(str(x) for x in raw_sources)
    try:
        parsed = json.loads(str(raw_sources))
        if isinstance(parsed, list):
            return ", ".join(str(x) for x in parsed)
    except Exception:
        pass
    return str(raw_sources)


def _classify_fp_bucket(
    strict_ok: bool,
    strict_reason: str,
    enriched_ok: bool,
    enriched_reason: str,
) -> str:
    strict_key = _reason_bucket(strict_reason)
    enriched_key = _reason_bucket(enriched_reason)

    if strict_ok and enriched_ok:
        return "pass_both"
    if not enriched_ok and any(enriched_key.startswith(p) for p in HARD_DISQ_PREFIXES):
        return "strong_fp_suspect"
    if not strict_ok and any(strict_key.startswith(p) for p in HARD_DISQ_PREFIXES):
        return "fp_suspect_with_reg_url"
    if not strict_ok and enriched_ok:
        return "rescued_by_stored_metadata"
    return "weak_signal_both"


def run_db_fp_audit(db_path: Path) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT
                event_id,
                title,
                description,
                is_online,
                is_cancelled,
                reg_start_datetime,
                reg_end_datetime,
                event_start_datetime,
                location,
                registration_url,
                sources,
                post_url,
                category
            FROM events
            ORDER BY event_id ASC
            """
        ).fetchall()
    finally:
        conn.close()

    records: List[Dict[str, Any]] = []
    for r in rows:
        title = (r["title"] or "").strip()
        desc = (r["description"] or "").strip()
        reg_url = (r["registration_url"] or "").strip()
        location = (r["location"] or "").strip()
        event_start = (r["event_start_datetime"] or "").strip()
        reg_end = (r["reg_end_datetime"] or "").strip()
        post_url = (r["post_url"] or "").strip()
        sources = _parse_sources(r["sources"])

        strict_dec = reason_about_post(content=desc, subject=title)

        extra_parts: List[str] = [desc]
        if event_start:
            extra_parts.append(f"Thời gian: {event_start}")
        if reg_end:
            extra_parts.append(f"Hạn đăng ký: {reg_end}")
        if location:
            extra_parts.append(f"Địa điểm: {location}")
        if reg_url:
            extra_parts.append(f"Link đăng ký: {reg_url}")
        enriched_content = "\n".join(p for p in extra_parts if p)
        enriched_dec = reason_about_post(content=enriched_content, subject=title)

        fp_bucket = _classify_fp_bucket(
            strict_dec.is_candidate,
            strict_dec.reason,
            enriched_dec.is_candidate,
            enriched_dec.reason,
        )

        preview = " ".join(desc.split())
        if len(preview) > 160:
            preview = preview[:157] + "..."

        records.append(
            {
                "event_id": r["event_id"],
                "title": title,
                "category": r["category"] or "",
                "is_online": int(bool(r["is_online"])),
                "is_cancelled": int(bool(r["is_cancelled"])),
                "has_reg_url": bool(reg_url),
                "has_event_date": bool(event_start),
                "strict_is_candidate": strict_dec.is_candidate,
                "strict_reason": strict_dec.reason,
                "strict_reason_key": _reason_bucket(strict_dec.reason),
                "enriched_is_candidate": enriched_dec.is_candidate,
                "enriched_reason": enriched_dec.reason,
                "enriched_reason_key": _reason_bucket(enriched_dec.reason),
                "fp_bucket": fp_bucket,
                "sources": sources,
                "post_url": post_url,
                "description_preview": preview,
                "manual_gt_is_event": "",
            }
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    total = len(records)
    strict_pass = sum(1 for x in records if x["strict_is_candidate"])
    enriched_pass = sum(1 for x in records if x["enriched_is_candidate"])
    bucket_counts = Counter(x["fp_bucket"] for x in records)
    strict_reason_counts = Counter(x["strict_reason_key"] for x in records if not x["strict_is_candidate"])
    enriched_reason_counts = Counter(x["enriched_reason_key"] for x in records if not x["enriched_is_candidate"])

    return {
        "generated_at": _now_iso(),
        "db_path": str(db_path),
        "runtime_ms": round(elapsed_ms, 2),
        "total_events": total,
        "strict_pass": strict_pass,
        "strict_reject": total - strict_pass,
        "enriched_pass": enriched_pass,
        "enriched_reject": total - enriched_pass,
        "bucket_counts": dict(bucket_counts),
        "strict_reject_reasons": dict(strict_reason_counts),
        "enriched_reject_reasons": dict(enriched_reason_counts),
        "records": records,
    }


def write_csv(records: List[Dict[str, Any]], out_path: Path) -> None:
    fieldnames = [
        "event_id",
        "title",
        "category",
        "is_online",
        "is_cancelled",
        "has_reg_url",
        "has_event_date",
        "strict_is_candidate",
        "strict_reason",
        "enriched_is_candidate",
        "enriched_reason",
        "fp_bucket",
        "sources",
        "post_url",
        "description_preview",
        "manual_gt_is_event",
    ]
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rec in records:
            writer.writerow({k: rec[k] for k in fieldnames})


def _md_escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def write_report(summary: Dict[str, Any], out_path: Path) -> None:
    total = summary["total_events"]
    strict_pass = summary["strict_pass"]
    strict_reject = summary["strict_reject"]
    enriched_pass = summary["enriched_pass"]
    enriched_reject = summary["enriched_reject"]
    buckets = summary["bucket_counts"]
    records = summary["records"]

    def pct(n: int) -> str:
        return f"{(100.0 * n / total):.1f}%" if total else "0.0%"

    strong_fp = [r for r in records if r["fp_bucket"] == "strong_fp_suspect"]
    url_override_fp = [r for r in records if r["fp_bucket"] == "fp_suspect_with_reg_url"]
    weak_both = [r for r in records if r["fp_bucket"] == "weak_signal_both"]
    rescued = [r for r in records if r["fp_bucket"] == "rescued_by_stored_metadata"]

    lines: List[str] = [
        "# Database False-Positive Audit Report (`drl_database.db`)",
        "",
        f"- **Generated at:** `{summary['generated_at']}`",
        f"- **Database (read-only):** `{Path(summary['db_path']).name}` ({total} events)",
        f"- **Runtime:** `{summary['runtime_ms']} ms` (0 LLM / network calls)",
        "- **Scope Caveat:** `drl_database.db` only contains previously accepted event summaries (no raw posts and no rejected negatives). This audit measures **potential false positives / precision drift** inside the DB, **not Recall**.",
        "",
        "## Summary Metrics",
        "",
        "| Check Mode | Passed (`is_candidate=True`) | Flagged / Rejected (`is_candidate=False`) | Pass Rate |",
        "| :--- | ---: | ---: | ---: |",
        f"| **Strict (`title` + `description` only)** | {strict_pass} | {strict_reject} | {pct(strict_pass)} |",
        f"| **Enriched (`title` + `description` + stored date/location/reg URL)** | {enriched_pass} | {enriched_reject} | {pct(enriched_pass)} |",
        "",
        "## Breakdown by Audit Bucket",
        "",
        "| Bucket | Count | Share | Meaning |",
        "| :--- | ---: | ---: | :--- |",
        f"| `pass_both` | {buckets.get('pass_both', 0)} | {pct(buckets.get('pass_both', 0))} | Passes updated pre-filter on both summary text and metadata |",
        f"| `rescued_by_stored_metadata` | {buckets.get('rescued_by_stored_metadata', 0)} | {pct(buckets.get('rescued_by_stored_metadata', 0))} | Short DB summary lacked CTA/date, but passes once stored reg URL / date / location is included |",
        f"| `weak_signal_both` | {buckets.get('weak_signal_both', 0)} | {pct(buckets.get('weak_signal_both', 0))} | Weak/insufficient event signals even with stored metadata — review manually |",
        f"| `fp_suspect_with_reg_url` | {buckets.get('fp_suspect_with_reg_url', 0)} | {pct(buckets.get('fp_suspect_with_reg_url', 0))} | Triggered a non-event rule on summary text, overridden only because a stored reg URL existed |",
        f"| `strong_fp_suspect` | {buckets.get('strong_fp_suspect', 0)} | {pct(buckets.get('strong_fp_suspect', 0))} | Disqualified by an explicit non-event rule (honor-roll, recap, admin notice, behind-the-scenes, pure job ad) even with stored metadata |",
        "",
    ]

    if summary["strict_reject_reasons"]:
        lines.extend(
            [
                "## Rejection Reasons (Strict Mode)",
                "",
                "| Pre-filter Reason | Count |",
                "| :--- | ---: |",
            ]
        )
        for reason, cnt in sorted(summary["strict_reject_reasons"].items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"| `{reason}` | {cnt} |")
        lines.append("")

    def append_table(heading: str, rows_subset: List[Dict[str, Any]], empty_msg: str) -> None:
        lines.append(f"## {heading} ({len(rows_subset)})")
        lines.append("")
        if not rows_subset:
            lines.append(empty_msg)
            lines.append("")
            return
        lines.extend(
            [
                "| Event ID | Title | Strict Reason | Enriched Reason | Reg URL | Event Date | Source |",
                "| ---: | :--- | :--- | :--- | :---: | :---: | :--- |",
            ]
        )
        for r in rows_subset:
            lines.append(
                f"| `{r['event_id']}` | {_md_escape(r['title'])} | `{_md_escape(r['strict_reason'])}` "
                f"| `{_md_escape(r['enriched_reason'])}` | {'Yes' if r['has_reg_url'] else 'No'} "
                f"| {'Yes' if r['has_event_date'] else 'No'} | {_md_escape(r['sources'])} |"
            )
        lines.append("")

    append_table(
        "Strong False-Positive Suspects (`strong_fp_suspect`)",
        strong_fp,
        "No rows were disqualified by explicit non-event rules in enriched mode.",
    )
    append_table(
        "Non-Event Rule Triggered on Text (`fp_suspect_with_reg_url`)",
        url_override_fp,
        "None.",
    )
    append_table(
        "Weak-Signal Rows Even With Stored Metadata (`weak_signal_both`)",
        weak_both,
        "None.",
    )
    append_table(
        "Rescued by Stored Metadata (`rescued_by_stored_metadata`)",
        rescued,
        "None.",
    )

    lines.extend(
        [
            "## Manual Labeling Workflow",
            "",
            "Open `evaluation/db_fp_audit/results.csv` in Excel or Google Sheets and fill `manual_gt_is_event` (`true` / `false`) to compute human-verified DB precision on all rows.",
            "",
        ]
    )

    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only False-Positive Audit on drl_database.db")
    parser.add_argument(
        "--db",
        type=Path,
        default=REPO_ROOT / "drl_database.db",
        help="Path to SQLite database (opened read-only).",
    )
    args = parser.parse_args()

    summary = run_db_fp_audit(args.db)
    csv_path = EVAL_DIR / "results.csv"
    report_path = EVAL_DIR / "REPORT.md"
    write_csv(summary["records"], csv_path)
    write_report(summary, report_path)

    print(
        f"[db_fp_audit] {summary['total_events']} events audited in {summary['runtime_ms']} ms | "
        f"strict pass={summary['strict_pass']}/{summary['total_events']} | "
        f"enriched pass={summary['enriched_pass']}/{summary['total_events']} | "
        f"buckets={summary['bucket_counts']}"
    )
    print(f"Wrote {csv_path}")
    print(f"Wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
