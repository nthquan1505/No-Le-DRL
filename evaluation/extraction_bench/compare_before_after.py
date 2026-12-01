#!/usr/bin/env python3
"""Before (`4267a86`) vs. After (`HEAD`) extraction comparison on real posts
(`evaluation/datasets/dev_001_100.json` + unlabeled `posts/sample_101..250`).

Extracts `src/utility/extraction/*.py` at git commit `4267a86` into a temporary
directory, runs BOTH versions identically in isolated temporary SQLite DBs with
network geocoding disabled (`enable_network_geocoding=False`) and offline
`heuristic` / `prefilter_only` modes, and writes
`evaluation/extraction_bench/BEFORE_AFTER_POSTS_REPORT.md`.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Sequence, Tuple

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from database import DRLDatabaseManager  # noqa: E402
from eval_extraction_bench import (  # noqa: E402
    BenchRow,
    COMPLETENESS_FIELDS,
    _compute_metrics,
    _detect_row_anomalies,
    _load_dataset,
)
from evaluation.datasets.build_from_posts import build_dev_dataset  # noqa: E402

BASELINE_COMMIT = "4267a86"
BASELINE_TREE_DIR = "src/utility/extraction"
UTC7 = timezone(timedelta(hours=7))


def _materialize_commit_package(commit: str, tree_dir: str, tmp_root: Path) -> str:
    """Export Python modules from `commit:tree_dir` into `tmp_root/old_extraction`."""
    pkg_name = "old_extraction"
    pkg_dir = tmp_root / pkg_name
    pkg_dir.mkdir(parents=True, exist_ok=True)

    ls = subprocess.run(
        ["git", "-C", str(PROJECT_ROOT), "ls-tree", "--name-only", commit, f"{tree_dir}/"],
        capture_output=True,
        text=True,
        check=True,
    )
    for rel_path in ls.stdout.splitlines():
        rel_path = rel_path.strip()
        if not rel_path.endswith(".py"):
            continue
        blob = subprocess.run(
            ["git", "-C", str(PROJECT_ROOT), "show", f"{commit}:{rel_path}"],
            capture_output=True,
            text=True,
            check=True,
        )
        (pkg_dir / Path(rel_path).name).write_text(blob.stdout, encoding="utf-8")

    if str(tmp_root) not in sys.path:
        sys.path.insert(0, str(tmp_root))
    return pkg_name


def _run_package_benchmark(
    pkg_name: str,
    records: Sequence[Dict[str, Any]],
    mode: str,
) -> Tuple[List[BenchRow], Dict[str, Any], float]:
    """Run `eval_extraction_bench`-equivalent evaluation against any extraction package."""
    contracts_mod = importlib.import_module(f"{pkg_name}.contracts")
    geocoder_mod = importlib.import_module(f"{pkg_name}.geocoder")
    llm_mod = importlib.import_module(f"{pkg_name}.llm_client")
    pipeline_mod = importlib.import_module(f"{pkg_name}.pipeline")
    prefilter_mod = importlib.import_module(f"{pkg_name}.prefilter")

    RawIngestionItem = contracts_mod.RawIngestionItem
    EventGeocoder = geocoder_mod.EventGeocoder
    DirectLLMExtractor = llm_mod.DirectLLMExtractor
    GeminiKeyPool = llm_mod.GeminiKeyPool
    ExtractionPipeline = pipeline_mod.ExtractionPipeline
    reason_about_post = prefilter_mod.reason_about_post

    items = []
    for i, rec in enumerate(records):
        sid = str(rec.get("sample_id") or f"item_{i:03d}")
        stype = str(rec.get("source_type") or "facebook").strip().lower()
        if stype not in ("facebook", "email", "manual"):
            stype = "facebook"
        sname = str(rec.get("source_name") or "Unknown Source")
        items.append(
            RawIngestionItem(
                source_type=stype,
                source_id=sid,
                source_name=sname,
                content=str(rec.get("content") or ""),
                published_at=rec.get("published_at") or "2026-11-01T00:00:00+07:00",
                subject=str(rec.get("subject") or ""),
                post_url=rec.get("post_url"),
                images_url=list(rec.get("images_url") or []),
            )
        )

    t0 = time.monotonic()
    rows_out: List[BenchRow] = []

    DRLDatabaseManager.reset_instance()
    try:
        with tempfile.TemporaryDirectory(prefix=f"cmp_{pkg_name}_") as tmp_dir:
            db = DRLDatabaseManager(db_path=Path(tmp_dir) / "cmp.db")
            geocoder = EventGeocoder(cache_path=None, enable_network_geocoding=False)

            if mode == "prefilter_only":
                for rec, item in zip(records, items):
                    gt = rec.get("ground_truth") or {}
                    gt_cls = str(
                        gt.get("classification")
                        or ("new_or_active_event" if gt.get("is_event", True) else "not_event")
                    )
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
                llm = DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key="")
                pipeline = ExtractionPipeline(
                    db=db,
                    llm_extractor=llm,
                    geocoder=geocoder,
                    enable_qr_scan=False,
                )
                summary = pipeline.extract_items(items, skip_seen=False)

                for rec, item, res in zip(records, items, summary.results):
                    gt = rec.get("ground_truth") or {}
                    gt_cls = str(
                        gt.get("classification")
                        or ("new_or_active_event" if gt.get("is_event", True) else "not_event")
                    )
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
                    anomalies = (
                        _detect_row_anomalies(item.full_text, ev_row, pred_cls, res.action)
                        if ev_row
                        else []
                    )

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


def _run_unlabeled_prefilter_compare(
    old_pkg: str,
    new_pkg: str,
    posts_dir: Path,
) -> Dict[str, Any]:
    """Compare prefilter acceptance/rejection counts on unlabeled `sample_101..250`."""
    unlabeled = build_dev_dataset(posts_dir, start=101, end=250)
    old_pf = importlib.import_module(f"{old_pkg}.prefilter").reason_about_post
    new_pf = importlib.import_module(f"{new_pkg}.prefilter").reason_about_post

    old_pass = 0
    new_pass = 0
    old_reasons: Counter[str] = Counter()
    new_reasons: Counter[str] = Counter()
    changed_to_reject: List[Tuple[str, str, str]] = []
    changed_to_pass: List[Tuple[str, str, str]] = []

    for rec in unlabeled:
        sid = rec["sample_id"]
        text = rec["content"]
        first_line = " ".join((text.splitlines()[0] if text else "").split())[:90]
        d_old = old_pf(text)
        d_new = new_pf(text)
        if d_old.is_candidate:
            old_pass += 1
        else:
            old_reasons[d_old.reason.split(" (", 1)[0]] += 1
        if d_new.is_candidate:
            new_pass += 1
        else:
            new_reasons[d_new.reason.split(" (", 1)[0]] += 1

        if d_old.is_candidate and not d_new.is_candidate:
            changed_to_reject.append((sid, d_new.reason, first_line))
        elif not d_old.is_candidate and d_new.is_candidate:
            changed_to_pass.append((sid, d_old.reason, first_line))

    return {
        "total": len(unlabeled),
        "old_pass": old_pass,
        "old_reject": len(unlabeled) - old_pass,
        "new_pass": new_pass,
        "new_reject": len(unlabeled) - new_pass,
        "old_reject_reasons": dict(old_reasons),
        "new_reject_reasons": dict(new_reasons),
        "changed_to_reject": changed_to_reject,
        "changed_to_pass": changed_to_pass,
    }


def _first_line(rec: Dict[str, Any], limit: int = 95) -> str:
    lines = [l.strip() for l in (rec.get("content") or "").splitlines() if l.strip()]
    s = lines[0] if lines else ""
    if len(s) > limit:
        s = s[: limit - 3] + "..."
    return s.replace("|", "\\|")


def _fmt_pct_delta(before: float, after: float) -> str:
    diff_pp = (after - before) * 100.0
    sign = "+" if diff_pp > 0 else ""
    return f"{sign}{diff_pp:.1f} pp"


def _render_report(
    records: Sequence[Dict[str, Any]],
    old_pf_rows: Sequence[BenchRow],
    old_pf_m: Dict[str, Any],
    old_pf_ms: float,
    new_pf_rows: Sequence[BenchRow],
    new_pf_m: Dict[str, Any],
    new_pf_ms: float,
    old_he_rows: Sequence[BenchRow],
    old_he_m: Dict[str, Any],
    old_he_ms: float,
    new_he_rows: Sequence[BenchRow],
    new_he_m: Dict[str, Any],
    new_he_ms: float,
    unlabeled: Dict[str, Any],
) -> str:
    now_str = datetime.now(UTC7).isoformat(timespec="seconds")
    rec_by_id = {r["sample_id"]: r for r in records}

    n_ev = sum(1 for r in records if r["ground_truth"]["is_event"])
    n_non = len(records) - n_ev

    ocm_pf = old_pf_m["confusion_binary"]
    ncm_pf = new_pf_m["confusion_binary"]
    ocm_he = old_he_m["confusion_binary"]
    ncm_he = new_he_m["confusion_binary"]

    lines: List[str] = [
        "# Before vs. After Benchmark on Real Posts (`dev_001_100.json`)",
        "",
        f"- **Generated at:** `{now_str}`",
        f"- **Labeled Dataset:** `evaluation/datasets/dev_001_100.json` (**{len(records)}** Facebook posts from `posts/sample_001..100` labeled via `posts/non_event.txt`: **{n_ev} events**, **{n_non} non-events**)",
        f"- **Baseline (Before):** commit `{BASELINE_COMMIT}` (`src/utility/extraction/` prior to bugfixes)",
        "- **Current (After):** working tree `src/extraction/` (`HEAD`)",
        "- **Settings:** Offline (`prefilter_only` and full `heuristic` pipeline with `enable_network_geocoding=False`, 0 LLM/API calls)",
        "",
        "---",
        "",
        "## 1. Classification & Pre-filter Performance (Before vs. After)",
        "",
        "### A. Full `ExtractionPipeline` (`--mode heuristic`)",
        "",
        "| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| **Binary Precision (`is_event`)** | {old_he_m['precision']:.1%} | {new_he_m['precision']:.1%} | {_fmt_pct_delta(old_he_m['precision'], new_he_m['precision'])} |",
        f"| **Binary Recall (`is_event`)** | {old_he_m['recall']:.1%} | {new_he_m['recall']:.1%} | {_fmt_pct_delta(old_he_m['recall'], new_he_m['recall'])} |",
        f"| **Binary F1 (`is_event`)** | {old_he_m['f1']:.1%} | {new_he_m['f1']:.1%} | {_fmt_pct_delta(old_he_m['f1'], new_he_m['f1'])} |",
        f"| **False-Positive Rate (FPR)** | {old_he_m['fpr']:.1%} | {new_he_m['fpr']:.1%} | {_fmt_pct_delta(old_he_m['fpr'], new_he_m['fpr'])} |",
        f"| **4-Class Accuracy** | {old_he_m['class_accuracy']:.1%} ({old_he_m['class_correct']}/100) | {new_he_m['class_accuracy']:.1%} ({new_he_m['class_correct']}/100) | {_fmt_pct_delta(old_he_m['class_accuracy'], new_he_m['class_accuracy'])} |",
        f"| **Confusion (`TP / FP / FN / TN`)** | `{ocm_he['tp']} / {ocm_he['fp']} / {ocm_he['fn']} / {ocm_he['tn']}` | `{ncm_he['tp']} / {ncm_he['fp']} / {ncm_he['fn']} / {ncm_he['tn']}` | - |",
        f"| **Runtime** | `{old_he_ms:.1f} ms` | `{new_he_ms:.1f} ms` | - |",
        "",
        "### B. Stage-1 Pre-filter Only (`--mode prefilter_only`)",
        "",
        "| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| **Binary Precision** | {old_pf_m['precision']:.1%} | {new_pf_m['precision']:.1%} | {_fmt_pct_delta(old_pf_m['precision'], new_pf_m['precision'])} |",
        f"| **Binary Recall** | {old_pf_m['recall']:.1%} | {new_pf_m['recall']:.1%} | {_fmt_pct_delta(old_pf_m['recall'], new_pf_m['recall'])} |",
        f"| **Binary F1** | {old_pf_m['f1']:.1%} | {new_pf_m['f1']:.1%} | {_fmt_pct_delta(old_pf_m['f1'], new_pf_m['f1'])} |",
        f"| **False-Positive Rate (FPR)** | {old_pf_m['fpr']:.1%} | {new_pf_m['fpr']:.1%} | {_fmt_pct_delta(old_pf_m['fpr'], new_pf_m['fpr'])} |",
        f"| **Confusion (`TP / FP / FN / TN`)** | `{ocm_pf['tp']} / {ocm_pf['fp']} / {ocm_pf['fn']} / {ocm_pf['tn']}` | `{ncm_pf['tp']} / {ncm_pf['fp']} / {ncm_pf['fn']} / {ncm_pf['tn']}` | - |",
        f"| **Runtime** | `{old_pf_ms:.1f} ms` | `{new_pf_ms:.1f} ms` | - |",
        "",
        "---",
        "",
        "## 2. Extraction Anomalies & Field Quality (Before vs. After in `heuristic` Mode)",
        "",
        "| Anomaly Flag | Before (`4267a86`) | After (`HEAD`) | Delta |",
        "| :--- | ---: | ---: | ---: |",
    ]

    all_anomalies = sorted(set(old_he_m["anomaly_counts"]) | set(new_he_m["anomaly_counts"]))
    if not all_anomalies:
        lines.append("| *(none)* | 0 | 0 | 0 |")
    else:
        for flag in all_anomalies:
            b = old_he_m["anomaly_counts"].get(flag, 0)
            a = new_he_m["anomaly_counts"].get(flag, 0)
            lines.append(f"| `{flag}` | {b} | {a} | {a - b:+d} |")

    lines.extend(
        [
            "",
            "### Field Completeness on Predicted Events (%)",
            "",
            "| Field | Before (`4267a86`) | After (`HEAD`) | Delta |",
            "| :--- | ---: | ---: | ---: |",
        ]
    )
    for f in COMPLETENESS_FIELDS:
        b = old_he_m["field_completeness_pct"].get(f, 0.0)
        a = new_he_m["field_completeness_pct"].get(f, 0.0)
        lines.append(f"| `{f}` | {b:.1f}% | {a:.1f}% | {a - b:+.1f} pp |")

    # Per-post diffs between Before and After
    changed_pred: List[Tuple[str, BenchRow, BenchRow]] = []
    changed_coord: List[Tuple[str, BenchRow, BenchRow]] = []
    changed_anoms: List[Tuple[str, BenchRow, BenchRow]] = []
    changed_topics: List[Tuple[str, BenchRow, BenchRow]] = []

    for ob, nw in zip(old_he_rows, new_he_rows):
        if ob.pred_is_event != nw.pred_is_event:
            changed_pred.append((ob.sample_id, ob, nw))
        if ob.pred_is_event and nw.pred_is_event:
            if ob.coordinate != nw.coordinate:
                changed_coord.append((ob.sample_id, ob, nw))
            if ob.anomaly_flags != nw.anomaly_flags:
                changed_anoms.append((ob.sample_id, ob, nw))
            if sorted(ob.topic) != sorted(nw.topic):
                changed_topics.append((ob.sample_id, ob, nw))

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Exact Per-Post Changes (`4267a86` → `HEAD`)",
            "",
            f"- **Event/Non-event prediction flips:** {len(changed_pred)}",
            f"- **Coordinate changes (on matched events):** {len(changed_coord)}",
            f"- **Anomaly flag changes (on matched events):** {len(changed_anoms)}",
            f"- **Topic tag changes (on matched events):** {len(changed_topics)}",
            "",
        ]
    )

    if changed_pred:
        lines.extend(
            [
                "### Classification Changes",
                "",
                "| Sample | GT Event? | Before | After | Pre-filter Reason (After) | Headline |",
                "| :--- | :---: | :--- | :--- | :--- | :--- |",
            ]
        )
        for sid, ob, nw in changed_pred:
            lines.append(
                f"| `{sid}` | `{ob.gt_is_event}` | `{ob.action}` ({ob.prefilter_reason}) | `{nw.action}` | `{nw.prefilter_reason}` | {_first_line(rec_by_id[sid])} |"
            )
        lines.append("")

    if changed_coord:
        lines.extend(
            [
                "### Coordinate Changes (`geocoder.py` fixes on CS1 `227 Nguyễn Văn Cừ`, online events, etc.)",
                "",
                "| Sample | Location | Before Coord | After Coord |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for sid, ob, nw in changed_coord:
            loc = (nw.location or ob.location).replace("|", "\\|")
            lines.append(f"| `{sid}` | {loc} | `{ob.coordinate or '-'}` | `{nw.coordinate or '-'}` |")
        lines.append("")

    if changed_anoms:
        lines.extend(
            [
                "### Anomaly Flag Changes",
                "",
                "| Sample | Before Anomalies | After Anomalies | Title |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for sid, ob, nw in changed_anoms:
            lines.append(
                f"| `{sid}` | `{', '.join(ob.anomaly_flags) or '-'}` | `{', '.join(nw.anomaly_flags) or '-'}` | {nw.title.replace('|', '\\|')} |"
            )
        lines.append("")

    # Remaining errors in After (HEAD)
    after_errors = [r for r in new_he_rows if r.gt_is_event != r.pred_is_event]
    after_anoms = [r for r in new_he_rows if r.anomaly_flags]

    lines.extend(
        [
            "---",
            "",
            f"## 4. Remaining Misclassifications & Anomalies in Current `HEAD` (`{len(after_errors)}` FP/FN, `{len(after_anoms)}` anomalous rows)",
            "",
        ]
    )
    if after_errors:
        lines.extend(
            [
                "### Remaining False Positives / False Negatives",
                "",
                "| Type | Sample | GT | Pred | Reason | Headline |",
                "| :--- | :--- | :---: | :---: | :--- | :--- |",
            ]
        )
        for r in after_errors:
            err_type = "FP" if (not r.gt_is_event and r.pred_is_event) else "FN"
            lines.append(
                f"| **{err_type}** | `{r.sample_id}` | `{r.gt_is_event}` | `{r.pred_is_event}` | `{r.prefilter_reason}` | {_first_line(rec_by_id[r.sample_id])} |"
            )
        lines.append("")

    if after_anoms:
        lines.extend(
            [
                "### Remaining Row-Level Anomalies in `HEAD`",
                "",
                "| Sample | Anomalies | Topics | Title |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for r in after_anoms:
            lines.append(
                f"| `{r.sample_id}` | `{', '.join(r.anomaly_flags)}` | `{', '.join(r.topic)}` | {r.title.replace('|', '\\|')} |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 5. Unlabeled Corpus Shift (`posts/sample_101.txt .. sample_250.txt`, 150 posts)",
            "",
            "> Note: `posts/non_event.txt` stops at sample `99`, so `sample_101..250` have **no ground-truth labels**. This section shows pre-filter acceptance/rejection volume shift only.",
            "",
            "| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |",
            "| :--- | ---: | ---: | ---: |",
            f"| Passed Pre-filter (`is_candidate=True`) | {unlabeled['old_pass']} / {unlabeled['total']} | {unlabeled['new_pass']} / {unlabeled['total']} | {unlabeled['new_pass'] - unlabeled['old_pass']:+d} |",
            f"| Rejected (`is_candidate=False`) | {unlabeled['old_reject']} / {unlabeled['total']} | {unlabeled['new_reject']} / {unlabeled['total']} | {unlabeled['new_reject'] - unlabeled['old_reject']:+d} |",
            "",
        ]
    )

    if unlabeled["changed_to_reject"]:
        lines.extend(
            [
                f"### Posts newly rejected by `HEAD` on `101..250` ({len(unlabeled['changed_to_reject'])})",
                "",
                "| Sample | Reason | Headline |",
                "| :--- | :--- | :--- |",
            ]
        )
        for sid, reason, head in unlabeled["changed_to_reject"]:
            lines.append(f"| `{sid}` | `{reason}` | {head.replace('|', '\\|')} |")
        lines.append("")

    if unlabeled["changed_to_pass"]:
        lines.extend(
            [
                f"### Posts newly accepted by `HEAD` on `101..250` ({len(unlabeled['changed_to_pass'])})",
                "",
                "| Sample | Old Reject Reason | Headline |",
                "| :--- | :--- | :--- |",
            ]
        )
        for sid, old_reason, head in unlabeled["changed_to_pass"]:
            lines.append(f"| `{sid}` | `{old_reason}` | {head.replace('|', '\\|')} |")
        lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare Before (4267a86) vs After (HEAD) on dev_001_100.json")
    parser.add_argument("--input", type=Path, default=PROJECT_ROOT / "evaluation/datasets/dev_001_100.json")
    parser.add_argument("--md-out", type=Path, default=EVAL_DIR / "BEFORE_AFTER_POSTS_REPORT.md")
    args = parser.parse_args()

    records = _load_dataset(args.input, smoke=False)

    with tempfile.TemporaryDirectory(prefix="old_ext_pkg_") as td:
        old_pkg = _materialize_commit_package(BASELINE_COMMIT, BASELINE_TREE_DIR, Path(td))

        old_pf_rows, old_pf_m, old_pf_ms = _run_package_benchmark(old_pkg, records, mode="prefilter_only")
        new_pf_rows, new_pf_m, new_pf_ms = _run_package_benchmark("src.extraction", records, mode="prefilter_only")

        old_he_rows, old_he_m, old_he_ms = _run_package_benchmark(old_pkg, records, mode="heuristic")
        new_he_rows, new_he_m, new_he_ms = _run_package_benchmark("src.extraction", records, mode="heuristic")

        unlabeled = _run_unlabeled_prefilter_compare(old_pkg, "src.extraction", PROJECT_ROOT / "posts")

    report = _render_report(
        records=records,
        old_pf_rows=old_pf_rows,
        old_pf_m=old_pf_m,
        old_pf_ms=old_pf_ms,
        new_pf_rows=new_pf_rows,
        new_pf_m=new_pf_m,
        new_pf_ms=new_pf_ms,
        old_he_rows=old_he_rows,
        old_he_m=old_he_m,
        old_he_ms=old_he_ms,
        new_he_rows=new_he_rows,
        new_he_m=new_he_m,
        new_he_ms=new_he_ms,
        unlabeled=unlabeled,
    )

    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(report, encoding="utf-8")

    print(
        f"[BEFORE {BASELINE_COMMIT} heuristic] P={old_he_m['precision']:.1%} R={old_he_m['recall']:.1%} "
        f"F1={old_he_m['f1']:.1%} FPR={old_he_m['fpr']:.1%} anomalies={old_he_m['anomaly_counts']}"
    )
    print(
        f"[AFTER  HEAD    heuristic] P={new_he_m['precision']:.1%} R={new_he_m['recall']:.1%} "
        f"F1={new_he_m['f1']:.1%} FPR={new_he_m['fpr']:.1%} anomalies={new_he_m['anomaly_counts']}"
    )
    print(f"Wrote {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
