"""
Zero-cost deterministic sanity evaluation for `email_ingestion/`
(`privacy_filter.py`, `gmail/gmail.py`, `outlook/outlook.py`, `run_ingestion.py`,
and `filter_config.json`) driven by shared JSON fixtures (`fixtures.json`).

Usage:
  python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py
  python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py --report-only
  python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py --json-out /tmp/email_sanity.json
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
import types
from typing import Any, Dict, List

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_DIR.parent.parent
EMAIL_INGESTION_DIR = PROJECT_ROOT / "email_ingestion"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(EMAIL_INGESTION_DIR) not in sys.path:
    sys.path.insert(0, str(EMAIL_INGESTION_DIR))

# Allow importing pure query helpers from outlook/outlook.py even if `msal` is not installed locally
if "msal" not in sys.modules:
    try:
        __import__("msal")
    except ImportError:
        _msal_stub = types.ModuleType("msal")
        _msal_stub.SerializableTokenCache = object
        _msal_stub.PublicClientApplication = object
        sys.modules["msal"] = _msal_stub

import privacy_filter  # noqa: E402
from gmail.gmail import build_gmail_query  # noqa: E402
from outlook.outlook import _collapse_sender_domains, build_graph_search_query  # noqa: E402
from run_ingestion import to_server_schema  # noqa: E402

DEFAULT_FIXTURES_PATH = EVAL_DIR / "fixtures.json"
DEFAULT_FILTER_CONFIG_PATH = EMAIL_INGESTION_DIR / "filter_config.json"


@dataclass
class CheckCaseResult:
    suite: str
    name: str
    passed: bool
    expected: str
    actual: str
    detail: str = ""


def run_sender_allowlist_suite(fixtures: Dict[str, Any], cfg: Dict[str, Any]) -> List[CheckCaseResult]:
    allowed = cfg.get("allowed_senders", [])
    results: List[CheckCaseResult] = []
    for case in fixtures.get("sender_allowlist", []):
        actual = privacy_filter.is_sender_allowed(case["sender"], allowed)
        exp = bool(case["expected"])
        results.append(
            CheckCaseResult(
                suite="1_sender_allowlist",
                name=case["name"],
                passed=(actual == exp),
                expected=f"allowed={exp}",
                actual=f"allowed={actual}",
                detail=f"sender={case['sender']!r}",
            )
        )
    return results


def run_privacy_gate_suite(fixtures: Dict[str, Any], cfg: Dict[str, Any]) -> List[CheckCaseResult]:
    results: List[CheckCaseResult] = []
    for case in fixtures.get("privacy_and_keyword_gate", []):
        passed, reason, matched_kw = privacy_filter.passes_privacy_and_keyword_gate(
            from_addr=case["sender"],
            subject=case["subject"],
            body_text=case["body"],
            config=cfg,
        )
        exp = bool(case["expected_passed"])
        results.append(
            CheckCaseResult(
                suite="2_privacy_and_keyword_gate",
                name=case["name"],
                passed=(passed == exp),
                expected=f"passed={exp}",
                actual=f"passed={passed}",
                detail=f"reason={reason}, matched_kw={matched_kw[:4]}",
            )
        )
    return results


def run_html_media_and_links_suite(fixtures: Dict[str, Any]) -> List[CheckCaseResult]:
    suite_data = fixtures.get("html_media_and_links", {})
    results: List[CheckCaseResult] = []

    c1 = suite_data["strip_html_preserves_anchor_and_drops_script"]
    stripped = privacy_filter.strip_html(c1["html"])
    c1_ok = all(s in stripped for s in c1["must_contain"]) and all(s not in stripped for s in c1["must_not_contain"])
    results.append(
        CheckCaseResult(
            suite="3_html_media_and_links",
            name="strip_html_preserves_anchor_and_drops_script",
            passed=c1_ok,
            expected=f"contains={c1['must_contain']}",
            actual=repr(stripped),
        )
    )

    c2 = suite_data["strip_html_avoids_duplicate_bare_url"]
    stripped2 = privacy_filter.strip_html(c2["html"])
    results.append(
        CheckCaseResult(
            suite="3_html_media_and_links",
            name="strip_html_avoids_duplicate_bare_url",
            passed=(stripped2 == c2["expected_exact"]),
            expected=repr(c2["expected_exact"]),
            actual=repr(stripped2),
        )
    )

    c3 = suite_data["extract_html_media_filters_pixels_and_assets"]
    media_urls = privacy_filter.extract_html_media_urls(c3["html"])
    results.append(
        CheckCaseResult(
            suite="3_html_media_and_links",
            name="extract_html_media_filters_pixels_and_assets",
            passed=(media_urls == c3["expected_urls"]),
            expected=repr(c3["expected_urls"]),
            actual=repr(media_urls),
        )
    )

    for sub in suite_data.get("has_registration_link_cases", []):
        actual = privacy_filter.has_registration_link(sub["text"])
        exp = bool(sub["expected"])
        results.append(
            CheckCaseResult(
                suite="3_html_media_and_links",
                name=f"has_reg_link_{sub['name']}",
                passed=(actual == exp),
                expected=f"has_link={exp}",
                actual=f"has_link={actual}",
                detail=f"text={sub['text']!r}",
            )
        )

    c5 = suite_data["append_qr_links_deduplication"]
    appended = privacy_filter.append_qr_links_to_text(c5["body"], c5["qr_links"])
    occ = appended.count("https://forms.gle/already")
    c5_ok = all(s in appended for s in c5["must_contain"]) and occ == int(c5["expected_occurrences_of_already"]) and "javascript:" not in appended
    results.append(
        CheckCaseResult(
            suite="3_html_media_and_links",
            name="append_qr_links_deduplication",
            passed=c5_ok,
            expected=f"contains={c5['must_contain']}, already_occ={c5['expected_occurrences_of_already']}",
            actual=f"already_occ={occ}, out={appended!r}",
        )
    )
    return results


def run_content_hash_and_date_suite(fixtures: Dict[str, Any]) -> List[CheckCaseResult]:
    suite_data = fixtures.get("content_hash_and_date", {})
    results: List[CheckCaseResult] = []

    h1 = suite_data["hash_identical_across_display_name_and_whitespace"]
    ha, _ = privacy_filter.compute_content_hash(h1["from_a"], h1["subject_a"], h1["body_a"])
    hb, _ = privacy_filter.compute_content_hash(h1["from_b"], h1["subject_b"], h1["body_b"])
    results.append(
        CheckCaseResult(
            suite="4_content_hash_and_date",
            name="hash_identical_across_display_name_and_whitespace",
            passed=((ha == hb) == bool(h1["expect_same"])),
            expected=f"same={h1['expect_same']}",
            actual=f"same={ha == hb}",
        )
    )

    h2 = suite_data["hash_identical_across_nfc_and_nfd"]
    h2a, _ = privacy_filter.compute_content_hash(h2["from"], h2["subject_nfc"], h2["body_nfc"])
    h2b, _ = privacy_filter.compute_content_hash(h2["from"], h2["subject_nfd"], h2["body_nfd"])
    results.append(
        CheckCaseResult(
            suite="4_content_hash_and_date",
            name="hash_identical_across_nfc_and_nfd",
            passed=((h2a == h2b) == bool(h2["expect_same"])),
            expected=f"same={h2['expect_same']}",
            actual=f"same={h2a == h2b}",
        )
    )

    h3 = suite_data["hash_differs_when_schedule_tail_changes_after_35_words"]
    body3a = f"{h3['shared_opening_35_words']} {h3['tail_a']}"
    body3b = f"{h3['shared_opening_35_words']} {h3['tail_b']}"
    h3a, _ = privacy_filter.compute_content_hash(h3["from"], h3["subject"], body3a)
    h3b, _ = privacy_filter.compute_content_hash(h3["from"], h3["subject"], body3b)
    results.append(
        CheckCaseResult(
            suite="4_content_hash_and_date",
            name="hash_differs_when_schedule_tail_changes_after_35_words",
            passed=((h3a == h3b) == bool(h3["expect_same"])),
            expected=f"same={h3['expect_same']}",
            actual=f"same={h3a == h3b}",
        )
    )

    for dc in suite_data.get("date_normalization_cases", []):
        actual = privacy_filter.normalize_date_to_iso(dc["raw"])
        results.append(
            CheckCaseResult(
                suite="4_content_hash_and_date",
                name=f"date_{dc['name']}",
                passed=(actual == dc["expected"]),
                expected=repr(dc["expected"]),
                actual=repr(actual),
            )
        )
    return results


def run_provider_query_builders_suite(fixtures: Dict[str, Any]) -> List[CheckCaseResult]:
    suite_data = fixtures.get("provider_query_builders", {})
    results: List[CheckCaseResult] = []

    c_dom = suite_data["collapse_sender_domains"]
    collapsed = _collapse_sender_domains(c_dom["input"])
    results.append(
        CheckCaseResult(
            suite="5_provider_query_builders",
            name="outlook_collapse_sender_domains",
            passed=(collapsed == c_dom["expected"]),
            expected=repr(c_dom["expected"]),
            actual=repr(collapsed),
        )
    )

    c_out = suite_data["outlook_graph_query"]
    q_out = build_graph_search_query(
        allowed_senders=c_out["allowed_senders"],
        keywords=["workshop"],
        newer_than_days=c_out["newer_than_days"],
    )
    out_ok = (
        q_out.startswith('"')
        and q_out.endswith('"')
        and all(s in q_out for s in c_out["must_contain"])
        and all(s not in q_out for s in c_out["must_not_contain"])
    )
    results.append(
        CheckCaseResult(
            suite="5_provider_query_builders",
            name="outlook_graph_search_query_omits_keyword_ceiling",
            passed=out_ok,
            expected=f"quoted KQL containing {c_out['must_contain']} without {c_out['must_not_contain']}",
            actual=repr(q_out),
        )
    )

    c_gm = suite_data["gmail_query"]
    q_gm = build_gmail_query(
        allowed_senders=c_gm["allowed_senders"],
        keywords=c_gm["keywords"],
        excluded_keywords=c_gm["excluded_keywords"],
        newer_than_days=c_gm["newer_than_days"],
    )
    gm_ok = all(s in q_gm for s in c_gm["must_contain"])
    results.append(
        CheckCaseResult(
            suite="5_provider_query_builders",
            name="gmail_search_query_builder",
            passed=gm_ok,
            expected=f"contains {c_gm['must_contain']}",
            actual=repr(q_gm),
        )
    )

    c_sch = suite_data["to_server_schema"]
    mapped = to_server_schema(c_sch["verified_item"], client_id=c_sch["client_id"])
    missing_keys = [k for k in c_sch["expected_keys"] if k not in mapped]
    results.append(
        CheckCaseResult(
            suite="5_provider_query_builders",
            name="to_server_schema_fields_complete",
            passed=(not missing_keys and mapped["sender"] == "ctsv@hcmus.edu.vn"),
            expected=f"keys={c_sch['expected_keys']}",
            actual=f"missing={missing_keys}, keys={list(mapped.keys())}",
        )
    )
    return results


def run_filter_config_audit_suite(cfg: Dict[str, Any]) -> List[CheckCaseResult]:
    results: List[CheckCaseResult] = []

    has_core = all(isinstance(cfg.get(k), list) and len(cfg.get(k) or []) > 0 for k in ("allowed_senders", "keywords", "excluded_keywords"))
    results.append(
        CheckCaseResult(
            suite="6_filter_config_audit",
            name="filter_config_non_empty_core_lists",
            passed=has_core,
            expected="non-empty allowed_senders, keywords, excluded_keywords",
            actual=f"counts={{senders:{len(cfg.get('allowed_senders') or [])}, kws:{len(cfg.get('keywords') or [])}, excl:{len(cfg.get('excluded_keywords') or [])}}}",
        )
    )

    cfg_excl_low = {str(x).strip().lower() for x in (cfg.get("excluded_keywords") or [])}
    missing_floor = [kw for kw in privacy_filter.BASELINE_EXCLUDED_KEYWORDS if kw.lower() not in cfg_excl_low]
    results.append(
        CheckCaseResult(
            suite="6_filter_config_audit",
            name="baseline_privacy_exclusion_floor_present",
            passed=(not missing_floor),
            expected="0 missing BASELINE_EXCLUDED_KEYWORDS",
            actual=f"missing={missing_floor}",
        )
    )

    unsafe_senders = {"*", ".", "gmail.com", "yahoo.com", "outlook.com", "hotmail.com"}
    found_unsafe = [s for s in (cfg.get("allowed_senders") or []) if str(s).strip().lower() in unsafe_senders]
    results.append(
        CheckCaseResult(
            suite="6_filter_config_audit",
            name="no_wildcard_or_webmail_in_allowed_senders",
            passed=(not found_unsafe),
            expected="0 wildcard/public webmail senders",
            actual=f"found={found_unsafe}",
        )
    )

    ep = str(cfg.get("ingest_endpoint") or "")
    results.append(
        CheckCaseResult(
            suite="6_filter_config_audit",
            name="ingest_endpoint_matches_batch_payload",
            passed=ep.endswith("/api/inbox/batch"),
            expected="ends with '/api/inbox/batch'",
            actual=repr(ep),
        )
    )
    return results


def _render_markdown_report(
    by_suite: Dict[str, List[CheckCaseResult]],
    total_pass: int,
    total_fail: int,
    elapsed_ms: float,
    fixtures_path: Path,
) -> str:
    now_str = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")
    lines: List[str] = [
        "# Email Ingestion Regex & Privacy Sanity Report",
        "",
        f"- **Generated at:** `{now_str}`",
        f"- **Fixtures:** `{fixtures_path.name}`",
        f"- **Runtime:** `{elapsed_ms:.1f} ms` (0 OAuth / network / LLM calls)",
        f"- **Score:** **{total_pass} PASS / {total_fail} FAIL** ({total_pass + total_fail} checks)",
        "",
        "## Summary by Suite",
        "",
        "| Suite | Passed | Failed | Total |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for suite, items in by_suite.items():
        p = sum(1 for i in items if i.passed)
        f = len(items) - p
        lines.append(f"| `{suite}` | {p} | {f} | {len(items)} |")

    failures = [item for items in by_suite.values() for item in items if not item.passed]
    lines.extend(["", "## Failed Checks to Fix", ""])
    if not failures:
        lines.append("All email ingestion sanity checks passed.")
    else:
        lines.extend([
            "| Suite | Check | Expected | Actual | Detail |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ])
        for item in failures:
            det = (item.detail or "").replace("|", "\\|")
            exp = item.expected.replace("|", "\\|")
            act = item.actual.replace("|", "\\|")
            lines.append(f"| `{item.suite}` | `{item.name}` | `{exp}` | `{act}` | {det} |")

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-cost sanity checks for co-located email_ingestion/.")
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES_PATH)
    parser.add_argument("--config", type=Path, default=DEFAULT_FILTER_CONFIG_PATH)
    parser.add_argument("--report-only", action="store_true", help="Exit 0 even if sanity checks fail")
    parser.add_argument("--md-out", type=Path, default=EVAL_DIR / "REPORT.md")
    parser.add_argument("--no-md", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    fixtures = json.loads(args.fixtures.read_text(encoding="utf-8"))
    cfg = json.loads(args.config.read_text(encoding="utf-8"))

    t0 = time.monotonic()
    all_results: List[CheckCaseResult] = []
    all_results.extend(run_sender_allowlist_suite(fixtures, cfg))
    all_results.extend(run_privacy_gate_suite(fixtures, cfg))
    all_results.extend(run_html_media_and_links_suite(fixtures))
    all_results.extend(run_content_hash_and_date_suite(fixtures))
    all_results.extend(run_provider_query_builders_suite(fixtures))
    all_results.extend(run_filter_config_audit_suite(cfg))
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    by_suite: Dict[str, List[CheckCaseResult]] = {}
    for r in all_results:
        by_suite.setdefault(r.suite, []).append(r)

    print(f"=== Email Ingestion Sanity Evaluation ({elapsed_ms:.1f} ms) ===")
    total_pass = 0
    total_fail = 0
    for suite, items in by_suite.items():
        p = sum(1 for i in items if i.passed)
        f = len(items) - p
        total_pass += p
        total_fail += f
        print(f"\n[{suite}] {p}/{len(items)} passed ({f} failed)")
        for item in items:
            tag = "PASS" if item.passed else "FAIL"
            line = f"  [{tag}] {item.name}: expected={item.expected} | actual={item.actual}"
            if item.detail and not item.passed:
                line += f" ({item.detail})"
            print(line)

    print(f"\n=== Summary: {total_pass} PASS, {total_fail} FAIL ===")

    if not args.no_md and args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(
            _render_markdown_report(by_suite, total_pass, total_fail, elapsed_ms, args.fixtures),
            encoding="utf-8",
        )
        print(f"Saved Markdown report to {args.md_out}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(
                {
                    "elapsed_ms": round(elapsed_ms, 2),
                    "passed": total_pass,
                    "failed": total_fail,
                    "results": [asdict(r) for r in all_results],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"Saved JSON report to {args.json_out}")

    if args.report_only:
        return 0
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
