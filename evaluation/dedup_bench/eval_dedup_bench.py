"""
Sequential Deduplication, Update, Soft-Cancellation & Notification Benchmark
for `src/utility/extraction/deduplicator.py` (`persist_extracted_draft`).

Tests on isolated temp SQLite `DRLDatabaseManager`:
  - `created` vs `duplicate` vs `updated` vs `cancelled`
  - Bracket prefix updates, reschedules changing anchor fields
  - Soft-cancellation (`is_cancelled=1`) + subscriber notifications in `notifications`
  - Series episode non-collision (`Số [10]` vs `Số [12]`)

Usage:
  python3 evaluation/dedup_bench/eval_dedup_bench.py --smoke
  python3 evaluation/dedup_bench/eval_dedup_bench.py --input evaluation/datasets/dedup_101_150.json
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import DRLDatabaseManager  # noqa: E402
from src.utility.extraction.contracts import ExtractedEventDraft, RawIngestionItem  # noqa: E402
from src.utility.extraction.deduplicator import persist_extracted_draft  # noqa: E402
from src.utility.extraction.heuristics import heuristic_extract_item, sanitize_and_enrich_draft  # noqa: E402

ACTIONS = ("created", "duplicate", "updated", "cancelled")

SMOKE_SEQUENCE: List[Dict[str, Any]] = [
    {
        "sample_id": "seq_01_initial_create",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "source_id": "post_101",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/101",
        "subscribe_test_user_after": True,
        "draft": {
            "classification": "new_or_active_event",
            "title": "Workshop AI & Agentic Systems 2026",
            "description": "Workshop giới thiệu kiến trúc Agentic Systems cho sinh viên.",
            "event_start_datetime": "2026-11-20T14:00:00+07:00",
            "reg_end_datetime": "2026-11-18T23:59:00+07:00",
            "location": "Hội trường I, 227 Nguyễn Văn Cừ",
            "registration_url": "https://forms.gle/ws_ai_2026",
            "topic": ["AI", "học thuật"],
            "format": ["workshop", "offline"],
        },
        "ground_truth": {"action": "created", "expect_notification": False},
    },
    {
        "sample_id": "seq_02_same_post_url_dup",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "source_id": "post_101_recrawl",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/101",
        "draft": {
            "classification": "new_or_active_event",
            "title": "Workshop AI & Agentic Systems 2026",
            "description": "Workshop giới thiệu kiến trúc Agentic Systems cho sinh viên.",
            "event_start_datetime": "2026-11-20T14:00:00+07:00",
            "reg_end_datetime": "2026-11-18T23:59:00+07:00",
            "location": "Hội trường I, 227 Nguyễn Văn Cừ",
            "registration_url": "https://forms.gle/ws_ai_2026",
        },
        "ground_truth": {"action": "duplicate", "expect_notification": False},
    },
    {
        "sample_id": "seq_03_cross_channel_email_dup",
        "source_type": "email",
        "source_name": "FIT CTSV",
        "source_id": "email_102",
        "post_url": None,
        "draft": {
            "classification": "new_or_active_event",
            "title": "Workshop AI & Agentic Systems 2026",
            "description": "Email thông báo lại Workshop AI & Agentic Systems 2026.",
            "event_start_datetime": "2026-11-20T14:00:00+07:00",
            "reg_end_datetime": "2026-11-18T23:59:00+07:00",
            "location": "Hội trường I, 227 Nguyễn Văn Cừ",
            "registration_url": "https://forms.gle/ws_ai_2026",
        },
        "ground_truth": {"action": "duplicate", "expect_notification": False},
    },
    {
        "sample_id": "seq_04_deadline_extension_update",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "source_id": "post_103",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/103",
        "draft": {
            "classification": "event_update",
            "title": "[HCMUS][NHẮC LỊCH] Workshop AI & Agentic Systems 2026",
            "description": "Gia hạn thời gian đăng ký đến 19/11/2026.",
            "event_start_datetime": "2026-11-20T14:00:00+07:00",
            "reg_end_datetime": "2026-11-19T23:59:00+07:00",
            "location": "Hội trường I, 227 Nguyễn Văn Cừ",
            "registration_url": "https://forms.gle/ws_ai_2026",
        },
        "ground_truth": {"action": "updated", "expect_notification": True},
    },
    {
        "sample_id": "seq_05_reschedule_date_and_room",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "source_id": "post_104",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/104",
        "draft": {
            "classification": "event_update",
            "title": "[THÔNG BÁO] Dời lịch Workshop AI & Agentic Systems 2026",
            "description": "Workshop dời sang ngày 25/11 tại Phòng E.102.",
            "event_start_datetime": "2026-11-25T14:00:00+07:00",
            "location": "Phòng E.102, 227 Nguyễn Văn Cừ",
        },
        "ground_truth": {"action": "updated", "expect_notification": True},
    },
    {
        "sample_id": "seq_06_soft_cancellation",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "source_id": "post_105",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/105",
        "draft": {
            "classification": "event_cancellation",
            "title": "Thông báo tạm hoãn Workshop AI & Agentic Systems 2026",
            "description": "Ban tổ chức tạm hoãn workshop vì lý do khách quan.",
        },
        "ground_truth": {"action": "cancelled", "expect_notification": True, "expect_is_cancelled": True},
    },
    {
        "sample_id": "seq_07_series_episode_10",
        "source_type": "facebook",
        "source_name": "NVHSV",
        "source_id": "post_106",
        "post_url": "https://www.facebook.com/nvhsv/posts/106",
        "draft": {
            "classification": "new_or_active_event",
            "title": 'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [10]: QUẢNG NINH',
            "description": "Số thứ 10 giới thiệu nét văn hóa tỉnh Quảng Ninh.",
            "location": "Fanpage Nhà Văn hóa Sinh viên TP. Hồ Chí Minh",
            "is_online": True,
        },
        "ground_truth": {"action": "created", "expect_notification": False},
    },
    {
        "sample_id": "seq_08_series_episode_12_no_collision",
        "source_type": "facebook",
        "source_name": "NVHSV",
        "source_id": "post_107",
        "post_url": "https://www.facebook.com/nvhsv/posts/107",
        "draft": {
            "classification": "new_or_active_event",
            "title": 'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [12]: CÀ MAU',
            "description": "Số thứ 12 giới thiệu nét văn hóa tỉnh Cà Mau.",
            "location": "Fanpage Nhà Văn hóa Sinh viên TP. Hồ Chí Minh",
            "is_online": True,
        },
        "ground_truth": {"action": "created", "expect_notification": False},
    },
]


@dataclass
class DedupRowResult:
    sample_id: str
    gt_action: str
    pred_action: str
    passed: bool
    event_id: Optional[int]
    changed_fields: List[str]
    notifications_created: int
    expect_notification: Optional[bool]
    notification_ok: bool
    title: str


def _build_draft_and_item(rec: Dict[str, Any], idx: int) -> Tuple[ExtractedEventDraft, RawIngestionItem]:
    sid = str(rec.get("sample_id") or rec.get("source_id") or f"seq_{idx:03d}")
    stype = str(rec.get("source_type") or "facebook").strip().lower()
    if stype not in ("facebook", "email", "manual"):
        stype = "facebook"
    raw_content = str(rec.get("content") or (rec.get("draft") or {}).get("description") or "")
    item = RawIngestionItem(
        source_type=stype,  # type: ignore[arg-type]
        source_id=str(rec.get("source_id") or sid),
        source_name=str(rec.get("source_name") or "Eval Source"),
        content=raw_content,
        published_at=rec.get("published_at") or "2026-11-10T09:00:00+07:00",
        subject=str(rec.get("subject") or (rec.get("draft") or {}).get("title") or ""),
        post_url=rec.get("post_url"),
        images_url=list(rec.get("images_url") or []),
    )

    draft_dict = rec.get("draft")
    if isinstance(draft_dict, dict):
        if raw_content:
            draft = sanitize_and_enrich_draft(draft_dict, item, method="gemini")
        else:
            draft = ExtractedEventDraft(
                source_id=item.source_id,
                classification=str(draft_dict.get("classification") or "new_or_active_event"),  # type: ignore[arg-type]
                title=str(draft_dict.get("title") or ""),
                description=str(draft_dict.get("description") or ""),
                is_online=bool(draft_dict.get("is_online", False)),
                reg_start_datetime=draft_dict.get("reg_start_datetime"),
                reg_end_datetime=draft_dict.get("reg_end_datetime"),
                event_start_datetime=draft_dict.get("event_start_datetime"),
                event_end_datetime=draft_dict.get("event_end_datetime"),
                location=str(draft_dict.get("location") or ""),
                topic=list(draft_dict.get("topic") or []),
                format=list(draft_dict.get("format") or []),
                registration_url=draft_dict.get("registration_url"),
                post_url=item.post_url,
                extraction_method="gemini",
            )
    else:
        draft = heuristic_extract_item(item)
    return draft, item


def run_dedup_benchmark(records: Sequence[Dict[str, Any]]) -> Tuple[List[DedupRowResult], Dict[str, Any], float]:
    t0 = time.monotonic()
    rows: List[DedupRowResult] = []
    DRLDatabaseManager.reset_instance()

    try:
        with tempfile.TemporaryDirectory(prefix="eval_dedup_") as tmp_dir:
            db = DRLDatabaseManager(db_path=Path(tmp_dir) / "eval_dedup.db")
            db.insert_record(
                "rubric",
                {
                    "school_id": 1,
                    "school_name": "HCMUS",
                    "max_credit": "[30, 20, 25, 25, 30]",
                },
                raise_on_error=True,
            )
            db.insert_record(
                "users",
                {
                    "user_id": "u_eval_sub",
                    "username": "u_eval_sub",
                    "password": "hashed_dummy_password",
                    "school_id": 1,
                },
                raise_on_error=True,
            )

            for idx, rec in enumerate(records):
                draft, item = _build_draft_and_item(rec, idx)
                gt = rec.get("ground_truth") or {}
                gt_action = str(gt.get("action") or "created")
                expect_notif = gt.get("expect_notification")

                action, event_id, changed_fields, notif_count = persist_extracted_draft(db, draft, item)

                if rec.get("subscribe_test_user_after") and event_id is not None:
                    db.insert_record(
                        "event_subscription",
                        {
                            "user_id": "u_eval_sub",
                            "event_id": int(event_id),
                            "status": "registered",
                            "role": "participant",
                        },
                        raise_on_error=True,
                    )

                notif_ok = True
                if expect_notif is True:
                    notif_ok = notif_count >= 1
                elif expect_notif is False:
                    notif_ok = notif_count == 0

                cancel_ok = True
                if gt.get("expect_is_cancelled") is True and event_id is not None:
                    ev = db.fetch_one("SELECT is_cancelled FROM events WHERE event_id = ?;", (event_id,), table="events")
                    cancel_ok = bool(ev and ev.get("is_cancelled"))

                passed = (action == gt_action) and notif_ok and cancel_ok
                rows.append(
                    DedupRowResult(
                        sample_id=str(rec.get("sample_id") or item.source_id),
                        gt_action=gt_action,
                        pred_action=action,
                        passed=passed,
                        event_id=event_id,
                        changed_fields=changed_fields,
                        notifications_created=notif_count,
                        expect_notification=expect_notif,
                        notification_ok=notif_ok,
                        title=draft.title,
                    )
                )
    finally:
        DRLDatabaseManager.reset_instance()

    elapsed_ms = (time.monotonic() - t0) * 1000.0
    metrics = _compute_dedup_metrics(rows)
    return rows, metrics, elapsed_ms


def _compute_dedup_metrics(rows: Sequence[DedupRowResult]) -> Dict[str, Any]:
    total = len(rows)
    exact_pass = sum(1 for r in rows if r.passed)
    action_correct = sum(1 for r in rows if r.gt_action == r.pred_action)

    per_action: Dict[str, Dict[str, Any]] = {}
    for act in ACTIONS:
        tp = sum(1 for r in rows if r.gt_action == act and r.pred_action == act)
        fp = sum(1 for r in rows if r.gt_action != act and r.pred_action == act)
        fn = sum(1 for r in rows if r.gt_action == act and r.pred_action != act)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        per_action[act] = {
            "support": tp + fn,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    return {
        "total": total,
        "passed_all_assertions": exact_pass,
        "action_accuracy": round(action_correct / total if total else 0.0, 4),
        "per_action": per_action,
    }


def _write_csv(rows: Sequence[DedupRowResult], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "sample_id",
        "gt_action",
        "pred_action",
        "passed",
        "event_id",
        "changed_fields",
        "notifications_created",
        "expect_notification",
        "notification_ok",
        "title",
    ]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "sample_id": r.sample_id,
                "gt_action": r.gt_action,
                "pred_action": r.pred_action,
                "passed": r.passed,
                "event_id": r.event_id,
                "changed_fields": "; ".join(r.changed_fields),
                "notifications_created": r.notifications_created,
                "expect_notification": r.expect_notification,
                "notification_ok": r.notification_ok,
                "title": r.title,
            })


def _render_markdown(
    rows: Sequence[DedupRowResult],
    metrics: Dict[str, Any],
    dataset_label: str,
    elapsed_ms: float,
) -> str:
    now_str = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")
    lines = [
        "# Deduplication & Lifecycle Benchmark Report",
        "",
        f"- **Generated at:** `{now_str}`",
        f"- **Dataset:** `{dataset_label}` ({metrics['total']} sequential items)",
        f"- **Runtime:** `{elapsed_ms:.1f} ms`",
        f"- **Overall Action Accuracy:** **{metrics['action_accuracy']:.1%}** "
        f"({metrics['passed_all_assertions']}/{metrics['total']} full lifecycle assertions passed)",
        "",
        "## Per-Action Metrics",
        "",
        "| Action | Support | Precision | Recall | F1 |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for act, st in metrics["per_action"].items():
        lines.append(
            f"| `{act}` | {st['support']} | {st['precision']:.1%} | {st['recall']:.1%} | {st['f1']:.1%} |"
        )

    lines.extend([
        "",
        "## Sequence Trace",
        "",
        "| Sample ID | GT Action | Pred Action | Event ID | Changed Fields | Notifs | Status |",
        "| :--- | :--- | :--- | ---: | :--- | ---: | :--- |",
    ])
    for r in rows:
        status = "PASS" if r.passed else "FAIL"
        lines.append(
            f"| `{r.sample_id}` | `{r.gt_action}` | `{r.pred_action}` | `{r.event_id or '-'}` | "
            f"`{', '.join(r.changed_fields) or '-'}` | {r.notifications_created} | **{status}** |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark deduplicator actions & subscriber notifications.")
    parser.add_argument("--input", type=Path, default=None, help="Path to dedup sequence dataset JSON")
    parser.add_argument("--smoke", action="store_true", help="Run built-in 8-item lifecycle smoke sequence")
    parser.add_argument("--csv-out", type=Path, default=EVAL_DIR / "results.csv")
    parser.add_argument("--md-out", type=Path, default=EVAL_DIR / "REPORT.md")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    use_smoke = args.smoke or (args.input is None)
    records = SMOKE_SEQUENCE if use_smoke else json.loads(args.input.read_text(encoding="utf-8"))
    dataset_label = "built-in smoke sequence (8 items)" if use_smoke else str(args.input)

    rows, metrics, elapsed_ms = run_dedup_benchmark(records)
    _write_csv(rows, args.csv_out)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(_render_markdown(rows, metrics, dataset_label, elapsed_ms), encoding="utf-8")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps({"metrics": metrics, "rows": [asdict(r) for r in rows]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(f"=== Dedup & Lifecycle Benchmark ({dataset_label}, {elapsed_ms:.1f} ms) ===")
    print(f"Action Accuracy: {metrics['action_accuracy']:.1%} ({metrics['passed_all_assertions']}/{metrics['total']} assertions passed)")
    for r in rows:
        tag = "PASS" if r.passed else "FAIL"
        print(f"  [{tag}] {r.sample_id}: gt={r.gt_action} pred={r.pred_action} event_id={r.event_id} notifs={r.notifications_created} changed={r.changed_fields}")
    print(f"Wrote CSV: {args.csv_out}")
    print(f"Wrote Report: {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
