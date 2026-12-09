"""
End-to-end extraction benchmark for `src/utility/extraction/` (`ExtractionPipeline`)
on frozen datasets (`dev_001_100.json`, `test_151_250.json`, or built-in `--smoke`).

Computes:
  - Binary `is_event` confusion matrix (TP/FP/FN/TN), Precision, Recall, F1, FPR
  - 4-class `classification` accuracy (`new_or_active_event`, `event_update`, `event_cancellation`, `not_event`)
  - Field completeness across persisted event rows
  - Automated per-row anomaly flags (`cs1_misgeocoded_to_cs2`, `false_AI_topic`,
    `out_of_vocab_tag`, `raw_url_in_keywords`, `ungrounded_registration_url`,
    `reg_end_after_event_start`, `missing_vi_diacritics_in_desc`, `rubric_code_leak_in_desc`)
Outputs UTF-8-BOM `results.csv` and Markdown `REPORT.md` inside `evaluation/extraction_bench/`.

Usage:
  python3 evaluation/extraction_bench/eval_extraction_bench.py --smoke --mode heuristic
  python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode llm
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import DRLDatabaseManager  # noqa: E402
from src.extraction.contracts import (  # noqa: E402
    ALLOWED_FORMATS,
    ALLOWED_TOPICS,
    RawIngestionItem,
)
from src.extraction.geocoder import EventGeocoder  # noqa: E402
from src.extraction.llm_client import DirectLLMExtractor, GeminiKeyPool  # noqa: E402
from src.extraction.pipeline import ExtractionPipeline  # noqa: E402
from src.extraction.prefilter import reason_about_post  # noqa: E402

AI_REAL_RE = re.compile(
    r"\bAI\b|(?i:\b(?:artificial intelligence|trí tuệ nhân tạo|machine learning|deep learning|llm|genai)\b)"
)
VI_DIACRITIC_RE = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", re.I)
RUBRIC_LEAK_RE = re.compile(r"\b(?:mục\s+[1-6]|điều\s+\d+|tiêu\s+chí\s+[1-6](?:\.\d+)?|c[1-5]\b)", re.I)

COMPLETENESS_FIELDS = (
    "title",
    "description",
    "event_start_datetime",
    "reg_start_datetime",
    "reg_end_datetime",
    "location",
    "coordinate",
    "registration_url",
    "fee",
    "award",
    "topic",
    "format",
)

SMOKE_DATASET: List[Dict[str, Any]] = [
    {
        "sample_id": "smoke_001",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "published_at": "2026-11-01T09:00:00+07:00",
        "subject": "Workshop Kỹ năng Phỏng vấn IT 2026",
        "content": (
            "Khoa CNTT mở đơn đăng ký Workshop Kỹ năng Phỏng vấn IT 2026.\n"
            "Thời gian: 14:00 ngày 20/11/2026.\n"
            "Địa điểm: Hội trường I, Cơ sở 227 Nguyễn Văn Cừ, Quận 5.\n"
            "Hạn đăng ký: 18/11/2026 tại https://forms.gle/itinterview2026"
        ),
        "post_url": "https://www.facebook.com/fit.hcmus/posts/smoke_001",
        "images_url": [],
        "ground_truth": {"is_event": True, "classification": "new_or_active_event"},
    },
    {
        "sample_id": "smoke_002",
        "source_type": "email",
        "source_name": "FIT Seminar",
        "published_at": "2026-11-02T10:00:00+07:00",
        "subject": "Academic Seminar on Agentic AI",
        "content": (
            "FIT HCMUS invites students to join our Seminar on Agentic AI and Multiagent Systems. "
            "Time: 09:00 on 22/11/2026. Location: Room I.23, 227 Nguyen Van Cu. "
            "Register at https://forms.gle/agenticai2026"
        ),
        "post_url": None,
        "images_url": [],
        "ground_truth": {"is_event": True, "classification": "new_or_active_event"},
    },
    {
        "sample_id": "smoke_003",
        "source_type": "facebook",
        "source_name": "DoanHoiHCMUS",
        "published_at": "2026-11-03T08:00:00+07:00",
        "subject": "Chiến dịch Tình nguyện Mùa Thu 2026",
        "content": (
            "Mọi người ai cũng có thể tham gia Chiến dịch Tình nguyện Chủ nhật xanh cùng Đoàn Hội HCMUS! "
            "Thời gian: 07:30 ngày 25/11/2026 tại Cơ sở 2, Linh Trung, Thủ Đức. "
            "Link đăng ký: https://forms.gle/cnx2026"
        ),
        "post_url": "https://www.facebook.com/DoanHoiHCMUS/posts/smoke_003",
        "images_url": [],
        "ground_truth": {"is_event": True, "classification": "new_or_active_event"},
    },
    {
        "sample_id": "smoke_004",
        "source_type": "facebook",
        "source_name": "DoanHoiHCMUS",
        "published_at": "2026-11-05T19:00:00+07:00",
        "subject": "[RECAP] Ngày hội Việc làm 2026",
        "content": (
            "[RECAP] Ngày hội Việc làm 2026 đã diễn ra thành công rực rỡ tại 227 Nguyễn Văn Cừ "
            "với sự tham gia của hơn 1000 sinh viên. Cùng nhìn lại những khoảnh khắc vừa qua!"
        ),
        "post_url": "https://www.facebook.com/DoanHoiHCMUS/posts/smoke_004",
        "images_url": [],
        "ground_truth": {"is_event": False, "classification": "not_event"},
    },
    {
        "sample_id": "smoke_005",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "published_at": "2026-11-06T12:00:00+07:00",
        "subject": "Xin chúc mừng Đội tuyển Olympic Tin học HCMUS",
        "content": (
            "Xin chúc mừng các bạn sinh viên xuất sắc đạt giải Nhất cuộc thi Olympic Tin học toàn quốc 2026. "
            "Cảm ơn các giảng viên đã đồng hành cùng đội tuyển!"
        ),
        "post_url": "https://www.facebook.com/fit.hcmus/posts/smoke_005",
        "images_url": [],
        "ground_truth": {"is_event": False, "classification": "not_event"},
    },
    {
        "sample_id": "smoke_006",
        "source_type": "facebook",
        "source_name": "DoanHoiHCMUS",
        "published_at": "2026-11-07T15:00:00+07:00",
        "subject": "BEHIND THE FINAL STAGE",
        "content": (
            "Hậu trường những giờ luyện tập miệt mài của các thí sinh trước đêm chung kết.\n"
            "_______________________\n"
            "THÔNG TIN CUỘC THI:\n"
            "Thời gian: 18:00 ngày 28/11/2026\n"
            "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ\n"
            "Đăng ký cổ vũ tại: https://forms.gle/footeronly"
        ),
        "post_url": "https://www.facebook.com/DoanHoiHCMUS/posts/smoke_006",
        "images_url": [],
        "ground_truth": {"is_event": False, "classification": "not_event"},
    },
    {
        "sample_id": "smoke_007",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "published_at": "2026-11-10T09:00:00+07:00",
        "subject": "[CẬP NHẬT] Dời lịch Workshop Kỹ năng Phỏng vấn IT 2026",
        "content": (
            "Thông báo dời lịch & gia hạn đăng ký Workshop Kỹ năng Phỏng vấn IT 2026 sang 14:00 ngày 24/11/2026 "
            "tại Hội trường I, Cơ sở 227 Nguyễn Văn Cừ. Link đăng ký: https://forms.gle/itinterview2026"
        ),
        "post_url": "https://www.facebook.com/fit.hcmus/posts/smoke_007",
        "images_url": [],
        "ground_truth": {"is_event": True, "classification": "event_update"},
    },
    {
        "sample_id": "smoke_008",
        "source_type": "facebook",
        "source_name": "fit.hcmus",
        "published_at": "2026-11-11T09:00:00+07:00",
        "subject": "Thông báo tạm hoãn Workshop Kỹ năng Phỏng vấn IT 2026",
        "content": "Ban tổ chức thông báo tạm hoãn Workshop Kỹ năng Phỏng vấn IT 2026 do sự cố kỹ thuật.",
        "post_url": "https://www.facebook.com/fit.hcmus/posts/smoke_008",
        "images_url": [],
        "ground_truth": {"is_event": True, "classification": "event_cancellation"},
    },
]


@dataclass
class BenchRow:
    sample_id: str
    gt_is_event: bool
    gt_class: str
    pred_is_event: bool
    pred_class: str
    action: str
    extraction_method: str
    prefilter_reason: str
    title: str
    description: str
    event_start: str
    reg_start: str
    reg_end: str
    location: str
    coordinate: str
    registration_url: str
    topic: List[str]
    format: List[str]
    keywords: List[str]
    fee: str
    award: str
    anomaly_flags: List[str]


def _load_dataset(input_path: Optional[Path], smoke: bool) -> List[Dict[str, Any]]:
    if smoke or input_path is None:
        return SMOKE_DATASET
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "events" in raw:
        return list(raw["events"])
    if isinstance(raw, list):
        return raw
    raise ValueError(f"Unsupported dataset JSON structure in {input_path}")


def _to_raw_item(rec: Dict[str, Any], idx: int) -> RawIngestionItem:
    sid = str(rec.get("sample_id") or rec.get("source_id") or rec.get("post_id") or f"item_{idx:03d}")
    stype = str(rec.get("source_type") or "facebook").strip().lower()
    if stype not in ("facebook", "email", "manual"):
        stype = "facebook"
    sname = str(rec.get("source_name") or rec.get("fanpage_name") or "Unknown Source")
    return RawIngestionItem(
        source_type=stype,  # type: ignore[arg-type]
        source_id=sid,
        source_name=sname,
        content=str(rec.get("content") or rec.get("text") or ""),
        published_at=rec.get("published_at") or "2026-11-01T00:00:00+07:00",
        subject=str(rec.get("subject") or ""),
        post_url=rec.get("post_url"),
        images_url=list(rec.get("images_url") or rec.get("media_urls") or []),
    )


def _detect_row_anomalies(raw_text: str, ev_row: Dict[str, Any], pred_class: str, action: str) -> List[str]:
    flags: List[str] = []
    title = str(ev_row.get("title") or "")
    desc = str(ev_row.get("description") or "")
    loc = str(ev_row.get("location") or "")
    coord = ev_row.get("coordinate")
    reg_url = str(ev_row.get("registration_url") or "")
    reg_end = ev_row.get("reg_end_datetime")
    ev_start = ev_row.get("event_start_datetime")
    topics = ev_row.get("topic") or []
    formats = ev_row.get("format") or []
    kws = ev_row.get("keywords") or []

    if "227 nguyễn văn cừ" in loc.lower() and coord == "10.875809,106.799178":
        flags.append("cs1_misgeocoded_to_cs2")
    if "AI" in topics and not AI_REAL_RE.search(f"{title} {desc} {raw_text}"):
        flags.append("false_AI_topic")
    if any(t not in ALLOWED_TOPICS for t in topics) or any(f not in ALLOWED_FORMATS for f in formats):
        flags.append("out_of_vocab_tag")
    if any("http://" in str(k).lower() or "https://" in str(k).lower() for k in kws):
        flags.append("raw_url_in_keywords")
    if action == "created" and reg_url and reg_url.lower() not in raw_text.lower():
        flags.append("ungrounded_registration_url")
    if reg_end and ev_start and str(reg_end) > str(ev_start):
        flags.append("reg_end_after_event_start")
    if pred_class != "not_event" and desc and not VI_DIACRITIC_RE.search(desc):
        flags.append("missing_vi_diacritics_in_desc")
    if desc and RUBRIC_LEAK_RE.search(desc):
        flags.append("rubric_code_leak_in_desc")
    return flags


def run_benchmark(
    records: Sequence[Dict[str, Any]],
    mode: str,
) -> Tuple[List[BenchRow], Dict[str, Any], float]:
    t0 = time.monotonic()
    items = [_to_raw_item(r, i) for i, r in enumerate(records)]
    rows_out: List[BenchRow] = []

    DRLDatabaseManager.reset_instance()
    try:
        with tempfile.TemporaryDirectory(prefix="eval_ext_", ignore_cleanup_errors=True) as tmp_dir:
            db = DRLDatabaseManager(db_path=Path(tmp_dir) / "eval_ext.db")
            geocoder = EventGeocoder(cache_path=None, enable_network_geocoding=False)

            if mode == "prefilter_only":
                for rec, item in zip(records, items):
                    gt = rec.get("ground_truth") or {}
                    gt_cls = str(gt.get("classification") or ("new_or_active_event" if gt.get("is_event", True) else "not_event"))
                    gt_is_ev = bool(gt.get("is_event", gt_cls != "not_event"))
                    dec = reason_about_post(item.content, subject=item.subject)
                    pred_cls = (
                        "event_cancellation"
                        if (dec.is_lifecycle_signal and ("hoan" in dec.reason or "huy" in dec.reason))
                        else ("new_or_active_event" if dec.is_candidate else "not_event")
                    )
                    pred_is_ev = bool(dec.is_candidate)
                    rows_out.append(
                        BenchRow(
                            sample_id=item.source_id,
                            gt_is_event=gt_is_ev,
                            gt_class=gt_cls,
                            pred_is_event=pred_is_ev,
                            pred_class=pred_cls,
                            action="candidate" if pred_is_ev else "ignored",
                            extraction_method="prefilter",
                            prefilter_reason=dec.reason,
                            title="",
                            description="",
                            event_start="",
                            reg_start="",
                            reg_end="",
                            location="",
                            coordinate="",
                            registration_url="",
                            topic=[],
                            format=[],
                            keywords=[],
                            fee="",
                            award="",
                            anomaly_flags=[],
                        )
                    )
            else:
                if mode == "heuristic":
                    llm = DirectLLMExtractor(
                        key_pool=GeminiKeyPool(keys=[]),
                        groq_api_key="",
                        vertex_tuned_endpoint="",
                    )
                else:
                    llm = DirectLLMExtractor()
                pipeline = ExtractionPipeline(
                    db=db,
                    llm_extractor=llm,
                    geocoder=geocoder,
                    enable_qr_scan=False,
                )
                summary = pipeline.extract_items(items, skip_seen=False)

                for rec, item, res in zip(records, items, summary.results):
                    gt = rec.get("ground_truth") or {}
                    gt_cls = str(gt.get("classification") or ("new_or_active_event" if gt.get("is_event", True) else "not_event"))
                    gt_is_ev = bool(gt.get("is_event", gt_cls != "not_event"))

                    ev_row: Dict[str, Any] = {}
                    if res.event_id is not None:
                        fetched = db.fetch_one(
                            "SELECT * FROM events WHERE event_id = ?;",
                            (res.event_id,),
                            table="events",
                        )
                        if fetched:
                            ev_row = fetched

                    pred_cls = res.classification
                    pred_is_ev = pred_cls != "not_event"
                    anomalies = _detect_row_anomalies(item.full_text, ev_row, pred_cls, res.action) if ev_row else []

                    rows_out.append(
                        BenchRow(
                            sample_id=item.source_id,
                            gt_is_event=gt_is_ev,
                            gt_class=gt_cls,
                            pred_is_event=pred_is_ev,
                            pred_class=pred_cls,
                            action=res.action,
                            extraction_method=res.extraction_method,
                            prefilter_reason=res.reason,
                            title=str(ev_row.get("title") or ""),
                            description=str(ev_row.get("description") or ""),
                            event_start=str(ev_row.get("event_start_datetime") or ""),
                            reg_start=str(ev_row.get("reg_start_datetime") or ""),
                            reg_end=str(ev_row.get("reg_end_datetime") or ""),
                            location=str(ev_row.get("location") or ""),
                            coordinate=str(ev_row.get("coordinate") or ""),
                            registration_url=str(ev_row.get("registration_url") or ""),
                            topic=list(ev_row.get("topic") or []),
                            format=list(ev_row.get("format") or []),
                            keywords=list(ev_row.get("keywords") or []),
                            fee=str(ev_row.get("fee") or ""),
                            award=str(ev_row.get("award") or ""),
                            anomaly_flags=anomalies,
                        )
                    )
    finally:
        DRLDatabaseManager.reset_instance()

    elapsed_ms = (time.monotonic() - t0) * 1000.0
    metrics = _compute_metrics(rows_out)
    return rows_out, metrics, elapsed_ms


def _compute_metrics(rows: Sequence[BenchRow]) -> Dict[str, Any]:
    tp = sum(1 for r in rows if r.gt_is_event and r.pred_is_event)
    fp = sum(1 for r in rows if not r.gt_is_event and r.pred_is_event)
    fn = sum(1 for r in rows if r.gt_is_event and not r.pred_is_event)
    tn = sum(1 for r in rows if not r.gt_is_event and not r.pred_is_event)

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0

    cls_correct = sum(1 for r in rows if r.gt_class == r.pred_class)
    cls_acc = cls_correct / len(rows) if rows else 0.0

    pred_events = [r for r in rows if r.pred_is_event]
    completeness: Dict[str, float] = {}
    if pred_events:
        attr_map = {
            "event_start_datetime": "event_start",
            "reg_start_datetime": "reg_start",
            "reg_end_datetime": "reg_end",
        }
        for field in COMPLETENESS_FIELDS:
            attr = attr_map.get(field, field)
            filled = sum(1 for r in pred_events if bool(getattr(r, attr)))
            completeness[field] = round(100.0 * filled / len(pred_events), 1)

    anomaly_counts: Dict[str, int] = {}
    for r in rows:
        for fl in r.anomaly_flags:
            anomaly_counts[fl] = anomaly_counts.get(fl, 0) + 1

    return {
        "total": len(rows),
        "confusion_binary": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
        "class_accuracy": round(cls_acc, 4),
        "class_correct": cls_correct,
        "field_completeness_pct": completeness,
        "anomaly_counts": anomaly_counts,
    }


def _write_csv(rows: Sequence[BenchRow], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "sample_id",
        "gt_is_event",
        "gt_class",
        "pred_is_event",
        "pred_class",
        "action",
        "extraction_method",
        "prefilter_reason",
        "title",
        "description",
        "event_start",
        "reg_start",
        "reg_end",
        "location",
        "coordinate",
        "registration_url",
        "topic",
        "format",
        "anomaly_flags",
    ]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "sample_id": r.sample_id,
                "gt_is_event": r.gt_is_event,
                "gt_class": r.gt_class,
                "pred_is_event": r.pred_is_event,
                "pred_class": r.pred_class,
                "action": r.action,
                "extraction_method": r.extraction_method,
                "prefilter_reason": r.prefilter_reason,
                "title": r.title,
                "description": r.description,
                "event_start": r.event_start,
                "reg_start": r.reg_start,
                "reg_end": r.reg_end,
                "location": r.location,
                "coordinate": r.coordinate,
                "registration_url": r.registration_url,
                "topic": "; ".join(r.topic),
                "format": "; ".join(r.format),
                "anomaly_flags": "; ".join(r.anomaly_flags),
            })


def _render_markdown(
    rows: Sequence[BenchRow],
    metrics: Dict[str, Any],
    mode: str,
    dataset_label: str,
    elapsed_ms: float,
) -> str:
    now_str = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")
    cm = metrics["confusion_binary"]
    lines = [
        "# Extraction Benchmark Report",
        "",
        f"- **Generated at:** `{now_str}`",
        f"- **Dataset:** `{dataset_label}` ({metrics['total']} items)",
        f"- **Mode:** `{mode}` | **Runtime:** `{elapsed_ms:.1f} ms`",
        "",
        "## Metrics Summary",
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| **Binary Precision (`is_event`)** | {metrics['precision']:.1%} |",
        f"| **Binary Recall (`is_event`)** | {metrics['recall']:.1%} |",
        f"| **Binary F1 (`is_event`)** | {metrics['f1']:.1%} |",
        f"| **False-Positive Rate (FPR)** | {metrics['fpr']:.1%} |",
        f"| **4-Class Accuracy** | {metrics['class_accuracy']:.1%} ({metrics['class_correct']}/{metrics['total']}) |",
        f"| **Confusion (`TP / FP / FN / TN`)** | `{cm['tp']} / {cm['fp']} / {cm['fn']} / {cm['tn']}` |",
        "",
        "## Anomaly Flags Observed",
        "",
    ]
    if not metrics["anomaly_counts"]:
        lines.append("No row-level extraction anomalies detected.")
    else:
        lines.extend(["| Anomaly Flag | Count |", "| :--- | ---: |"])
        for k, v in sorted(metrics["anomaly_counts"].items()):
            lines.append(f"| `{k}` | {v} |")

    if metrics["field_completeness_pct"]:
        lines.extend(["", "## Field Completeness (Predicted Events)", "", "| Field | Populated % |", "| :--- | ---: |"])
        for f, pct in metrics["field_completeness_pct"].items():
            lines.append(f"| `{f}` | {pct:.1f}% |")

    lines.extend([
        "",
        "## Per-Item Results",
        "",
        "| ID | GT Class | Pred Class | Action | Title | Coordinate | Anomalies |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])
    for r in rows:
        match_tag = "OK" if r.gt_class == r.pred_class else "MISMATCH"
        lines.append(
            f"| `{r.sample_id}` | `{r.gt_class}` | `{r.pred_class}` ({match_tag}) | `{r.action}` | "
            f"{r.title.replace('|', '/')} | `{r.coordinate or '-'}` | `{', '.join(r.anomaly_flags) or '-'}` |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark ExtractionPipeline precision, recall, completeness & anomalies.")
    parser.add_argument("--input", type=Path, default=None, help="Path to frozen dataset JSON")
    parser.add_argument("--smoke", action="store_true", help="Run on built-in 8-sample Vietnamese/English smoke set")
    parser.add_argument("--mode", choices=["prefilter_only", "heuristic", "llm"], default=None)
    parser.add_argument("--csv-out", type=Path, default=EVAL_DIR / "results.csv")
    parser.add_argument("--md-out", type=Path, default=EVAL_DIR / "REPORT.md")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    use_smoke = args.smoke or (args.input is None)
    mode = args.mode or ("heuristic" if use_smoke else "llm")
    dataset_label = "built-in smoke (8 samples)" if use_smoke else str(args.input)

    records = _load_dataset(args.input, use_smoke)
    rows, metrics, elapsed_ms = run_benchmark(records, mode=mode)

    _write_csv(rows, args.csv_out)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(_render_markdown(rows, metrics, mode, dataset_label, elapsed_ms), encoding="utf-8")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps({"metrics": metrics, "rows": [asdict(r) for r in rows]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    cm = metrics["confusion_binary"]
    print(f"=== Extraction Benchmark ({mode}, {dataset_label}, {elapsed_ms:.1f} ms) ===")
    print(
        f"Binary: P={metrics['precision']:.1%} R={metrics['recall']:.1%} F1={metrics['f1']:.1%} "
        f"FPR={metrics['fpr']:.1%} (TP={cm['tp']} FP={cm['fp']} FN={cm['fn']} TN={cm['tn']})"
    )
    print(f"4-Class Accuracy: {metrics['class_accuracy']:.1%} ({metrics['class_correct']}/{metrics['total']})")
    print(f"Anomalies: {metrics['anomaly_counts']}")
    print(f"Wrote CSV: {args.csv_out}")
    print(f"Wrote Report: {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
