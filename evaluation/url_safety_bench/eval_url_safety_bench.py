#!/usr/bin/env python3
"""URL Safety Benchmark & Real-World False-Positive Audit (`evaluation/url_safety_bench/`).

Safely evaluates Tier 1, Tier 2A, Tier 2B (Google Safe Browsing), and Tier 2C
domain trust classification without needing live malware samples:
  1. `1_adversarial_tier1_and_2a`: Deterministic adversarial traps (schemes, creds,
     obfuscated IPs, local hosts, punycode/IDN, ports, .apk/.exe, mocked 2A shortener
     expansion/header traps, mocked SSRF DNS).
  2. `2_live_safe_browsing_smoke`: Google's official harmless Safe Browsing test URLs
     (`testsafebrowsing.appspot.com/s/phishing.html`, `malware.html`, `unwanted.html`)
     + clean campus reference URLs (`hcmus.edu.vn`, `forms.gle`).
  3. `3_real_world_fp_audit`: Read-only false-block & trust-tier audit over all real
     extracted registration URLs in `evaluation/datasets/dev_001_100.json` and
     `drl_database.db` (fallback `data/drl_database.seed.db`), plus optional batched
     live Safe Browsing verification.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
from unittest.mock import patch
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.extraction.heuristics import (  # noqa: E402
    RAW_URL_RE,
    clean_registration_url,
    find_registration_url_in_text,
)
from src.extraction.url_safety import (  # noqa: E402
    SHORTENER_HOSTS,
    TRUSTED_DESTINATION_SUFFIXES,
    UrlSafetyDecision,
    check_urls_safe_browsing,
    inspect_and_expand_url,
    is_shortener_url,
    is_trusted_registration_host,
    validate_external_url,
    validate_fetchable_image_url,
)

UTC7 = timezone(timedelta(hours=7))
DEFAULT_DEV_DATASET = REPO_ROOT / "evaluation" / "datasets" / "dev_001_100.json"
DEFAULT_DB_PATH = REPO_ROOT / "drl_database.db"
FALLBACK_SEED_DB_PATH = REPO_ROOT / "data" / "drl_database.seed.db"

LIVE_SAFE_BROWSING_CASES: Tuple[Tuple[str, str, bool, str], ...] = (
    (
        "gsb_test_phishing",
        "http://testsafebrowsing.appspot.com/s/phishing.html",
        False,
        "SOCIAL_ENGINEERING",
    ),
    (
        "gsb_test_malware",
        "http://testsafebrowsing.appspot.com/s/malware.html",
        False,
        "MALWARE",
    ),
    (
        "gsb_test_unwanted",
        "http://testsafebrowsing.appspot.com/s/unwanted.html",
        False,
        "UNWANTED_SOFTWARE",
    ),
    (
        "gsb_clean_hcmus",
        "https://hcmus.edu.vn/",
        True,
        "ok:safe_browsing_clean",
    ),
    (
        "gsb_clean_forms_gle",
        "https://forms.gle/",
        True,
        "ok:safe_browsing_clean",
    ),
)

_RAW_CLEAN_TRUSTED_EXTRA = ("facebook.com", "fb.com")


@dataclass
class CheckResult:
    suite: str
    name: str
    passed: bool
    expected: str
    actual: str
    detail: str = ""


def _now_iso() -> str:
    return datetime.now(tz=UTC7).isoformat(timespec="seconds")


def _load_safe_browsing_key() -> str:
    env_val = os.environ.get("SAFE_BROWSING_API_KEY", "").strip()
    if env_val:
        return env_val
    env_file = REPO_ROOT / ".env"
    if not env_file.is_file():
        return ""
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        if k.strip() == "SAFE_BROWSING_API_KEY":
            return v.strip().strip("'\"")
    return ""


def _classify_tier2c_ui_trust(url: str) -> str:
    host = (urlparse(url).hostname or "").rstrip(".").lower()
    if not host:
        return "invalid"
    if host in SHORTENER_HOSTS or is_shortener_url(url):
        return "shortener"
    if is_trusted_registration_host(host) or any(
        host == suf or host.endswith(f".{suf}") for suf in _RAW_CLEAN_TRUSTED_EXTRA
    ):
        return "trusted"
    return "external"


def run_adversarial_suite() -> List[CheckResult]:
    """Suite 1: Deterministic Tier 1 + Tier 2A adversarial traps & legitimate baselines."""
    results: List[CheckResult] = []

    legit = [
        ("tier1_legit_forms_gle", "https://forms.gle/abc12345"),
        ("tier1_legit_docs_forms", "https://docs.google.com/forms/d/e/1FAIpQLSfTest/viewform"),
        ("tier1_legit_hcmus", "https://www.fit.hcmus.edu.vn/events/register"),
        ("tier1_legit_cake", "https://global.cake.me/mtm26-training-2-cake-x-biotech-hcmus"),
        ("tier1_legit_pdf", "https://hcmus.edu.vn/files/thele.pdf"),
    ]
    for name, url in legit:
        dec = validate_external_url(url)
        results.append(
            CheckResult(
                suite="1_adversarial_tier1_and_2a",
                name=name,
                passed=dec.is_safe,
                expected="is_safe=True",
                actual=f"is_safe={dec.is_safe}",
                detail=dec.reason,
            )
        )

    blocked = [
        ("tier1_trap_javascript_scheme", "javascript:alert(1)", "unsafe:scheme"),
        ("tier1_trap_data_scheme", "data:text/html,<script>alert(1)</script>", "unsafe:scheme"),
        ("tier1_trap_file_scheme", "file:///etc/passwd", "unsafe:scheme"),
        ("tier1_trap_userinfo_spoof", "https://forms.gle@evil.com/phish", "unsafe:userinfo_in_url"),
        ("tier1_trap_raw_ipv4", "http://45.33.32.156/register", "unsafe:raw_ip_host"),
        ("tier1_trap_ipv6_loopback", "http://[::1]/admin", "unsafe:raw_ip_host"),
        ("tier1_trap_decimal_ip", "http://2130706433/admin", "unsafe:raw_ip_host"),
        ("tier1_trap_hex_ip", "http://0x7f000001/admin", "unsafe:raw_ip_host"),
        ("tier1_trap_metadata_host", "http://metadata.google.internal/computeMetadata/v1/", "unsafe:local_or_internal_host"),
        ("tier1_trap_punycode_homograph", "https://xn--gogle-1ta.com/form", "unsafe:idn_or_punycode_host"),
        ("tier1_trap_cyrillic_homograph", "https://f\u043erms.gle/abc", "unsafe:idn_or_punycode_host"),
        ("tier1_trap_non_standard_port", "https://example.com:8443/phish", "unsafe:non_standard_port"),
        ("tier1_trap_apk_ext", "https://evil.com/download/register.apk", "unsafe:dangerous_file_extension"),
        ("tier1_trap_docm_ext", "https://evil.com/files/macro.docm", "unsafe:dangerous_file_extension"),
        ("tier1_trap_pct_encoded_msi", "https://evil.com/setup%2Emsi", "unsafe:dangerous_file_extension"),
    ]
    for name, url, prefix in blocked:
        dec = validate_external_url(url)
        ok = (not dec.is_safe) and dec.reason.startswith(prefix)
        results.append(
            CheckResult(
                suite="1_adversarial_tier1_and_2a",
                name=name,
                passed=ok,
                expected=f"blocked ({prefix})",
                actual=f"is_safe={dec.is_safe} ({dec.reason})",
                detail=url,
            )
        )

    wrapped_bad = clean_registration_url("https://l.facebook.com/l.php?u=https%3A%2F%2Fevil.com%2Fapp.apk&h=AT0")
    results.append(
        CheckResult(
            suite="1_adversarial_tier1_and_2a",
            name="tier1_trap_fb_redirect_wrapped_apk",
            passed=(wrapped_bad is None),
            expected="None",
            actual=repr(wrapped_bad),
        )
    )

    # Tier 2A mocked expansion & header traps
    dec_exp = inspect_and_expand_url(
        "https://bit.ly/ws2026",
        resolve_dns=False,
        http_probe=lambda u, m, t: (302, {"Location": "https://forms.gle/RealForm"})
        if u == "https://bit.ly/ws2026"
        else (200, {"Content-Type": "text/html"}),
    )
    results.append(
        CheckResult(
            suite="1_adversarial_tier1_and_2a",
            name="tier2a_shortener_expands_clean_target",
            passed=(dec_exp.is_safe and dec_exp.normalized_url == "https://forms.gle/RealForm"),
            expected="https://forms.gle/RealForm",
            actual=f"{dec_exp.is_safe} -> {dec_exp.normalized_url}",
            detail=dec_exp.reason,
        )
    )

    dec_apk = inspect_and_expand_url(
        "https://bit.ly/badapk",
        resolve_dns=False,
        http_probe=lambda u, m, t: (302, {"Location": "https://evil.com/payload.apk"}),
    )
    results.append(
        CheckResult(
            suite="1_adversarial_tier1_and_2a",
            name="tier2a_trap_shortener_to_apk",
            passed=(not dec_apk.is_safe and "dangerous_file_extension" in dec_apk.reason),
            expected="blocked (redirect to .apk)",
            actual=f"is_safe={dec_apk.is_safe} ({dec_apk.reason})",
        )
    )

    dec_disp = inspect_and_expand_url(
        "https://unknown-site.org/register?id=42",
        resolve_dns=False,
        http_probe=lambda u, m, t: (
            200,
            {
                "Content-Type": "application/octet-stream",
                "Content-Disposition": "attachment; filename*=UTF-8''diem_danh.apk",
            },
        ),
    )
    results.append(
        CheckResult(
            suite="1_adversarial_tier1_and_2a",
            name="tier2a_trap_extensionless_content_disposition_apk",
            passed=(not dec_disp.is_safe and "dangerous_content_disposition" in dec_disp.reason),
            expected="blocked (Content-Disposition .apk)",
            actual=f"is_safe={dec_disp.is_safe} ({dec_disp.reason})",
        )
    )

    with patch(
        "src.extraction.url_safety.socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))],
    ):
        dec_ssrf = validate_fetchable_image_url("https://cdn.example.org/poster.jpg", resolve_dns=True)
        results.append(
            CheckResult(
                suite="1_adversarial_tier1_and_2a",
                name="tier1_ssrf_metadata_ip_blocked",
                passed=(not dec_ssrf.is_safe and dec_ssrf.reason == "unsafe:ssrf_non_public_ip"),
                expected="blocked (unsafe:ssrf_non_public_ip)",
                actual=f"is_safe={dec_ssrf.is_safe} ({dec_ssrf.reason})",
            )
        )

    return results


def run_live_safe_browsing_suite(api_key: str, offline: bool) -> Tuple[str, List[CheckResult]]:
    """Suite 2: Live Google Safe Browsing API v4 check using Google's official test URLs."""
    if offline:
        return "OFFLINE_SKIPPED", []
    if not api_key:
        return "NO_API_KEY", []

    urls = [c[1] for c in LIVE_SAFE_BROWSING_CASES]
    decisions = check_urls_safe_browsing(urls, api_key=api_key, timeout=6.0)
    if any(d.reason == "ok:safe_browsing_unavailable" for d in decisions.values()):
        return "NETWORK_UNAVAILABLE", [
            CheckResult(
                suite="2_live_safe_browsing_smoke",
                name=name,
                passed=False,
                expected=exp_hint,
                actual=decisions[url].reason,
                detail=url,
            )
            for name, url, _, exp_hint in LIVE_SAFE_BROWSING_CASES
        ]

    results: List[CheckResult] = []
    for name, url, exp_safe, exp_hint in LIVE_SAFE_BROWSING_CASES:
        dec = decisions[url]
        ok = (dec.is_safe == exp_safe) and (exp_hint in dec.reason)
        results.append(
            CheckResult(
                suite="2_live_safe_browsing_smoke",
                name=name,
                passed=ok,
                expected=f"is_safe={exp_safe} ({exp_hint})",
                actual=f"is_safe={dec.is_safe} ({dec.reason})",
                detail=url,
            )
        )
    return "LIVE_OK", results


def run_real_world_fp_audit(
    dev_path: Path,
    db_path: Path,
    api_key: str,
    offline: bool,
) -> Dict[str, Any]:
    """Suite 3: Measure false blocks & domain trust breakdown across real dev_001_100 + DB links."""
    entries: List[Dict[str, Any]] = []
    raw_rejected_candidates: List[Dict[str, str]] = []

    # 3A: Real labeled events from evaluation/datasets/dev_001_100.json
    if dev_path.is_file():
        dev_items = json.loads(dev_path.read_text(encoding="utf-8"))
        for rec in dev_items:
            gt = rec.get("ground_truth") or {}
            if not gt.get("is_event", False):
                continue
            sid = str(rec.get("sample_id") or "")
            content = str(rec.get("content") or "")
            post_url = rec.get("post_url")
            # Check raw non-self http(s) links extracted before safety filtering vs cleaned URL
            for m in RAW_URL_RE.finditer(content):
                raw_u = m.group(0).strip().rstrip(".,;:!?)>\"'")
                if post_url and raw_u.rstrip("/") == str(post_url).strip().rstrip("/"):
                    continue
                dec_raw = validate_external_url(raw_u)
                if not dec_raw.is_safe:
                    raw_rejected_candidates.append(
                        {"corpus": "dev_001_100", "id": sid, "raw_url": raw_u, "reason": dec_raw.reason}
                    )
            reg_url = find_registration_url_in_text(content, self_post_url=post_url)
            if reg_url:
                entries.append({"corpus": "dev_001_100", "id": sid, "url": reg_url})

    # 3B: Existing events in drl_database.db (read-only) or fallback seed DB
    active_db = db_path if db_path.is_file() else FALLBACK_SEED_DB_PATH
    db_row_count = 0
    if active_db.is_file():
        conn = sqlite3.connect(f"file:{active_db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            db_row_count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            rows = conn.execute(
                """
                SELECT event_id, registration_url
                FROM events
                WHERE registration_url IS NOT NULL AND trim(registration_url) != ''
                ORDER BY event_id ASC
                """
            ).fetchall()
            for r in rows:
                entries.append(
                    {
                        "corpus": active_db.name,
                        "id": f"event_{r['event_id']}",
                        "url": str(r["registration_url"]).strip(),
                    }
                )
        finally:
            conn.close()

    unique_urls = list(dict.fromkeys(e["url"] for e in entries))

    tier1_map: Dict[str, UrlSafetyDecision] = {}
    tier2c_map: Dict[str, str] = {}
    for u in unique_urls:
        tier1_map[u] = validate_external_url(u, check_dangerous_ext=True)
        tier2c_map[u] = _classify_tier2c_ui_trust(u)

    if offline or not api_key:
        reason = "ok:safe_browsing_unconfigured" if not api_key else "ok:offline_skipped"
        sb_map = {
            u: UrlSafetyDecision(is_safe=True, reason=reason, normalized_url=u)
            for u in unique_urls
        }
        sb_live_used = False
    else:
        sb_targets = [u for u in unique_urls if tier1_map[u].is_safe]
        sb_map = check_urls_safe_browsing(sb_targets, api_key=api_key, timeout=8.0) if sb_targets else {}
        sb_live_used = not any(d.reason == "ok:safe_browsing_unavailable" for d in sb_map.values())
        for u in unique_urls:
            if u not in sb_map:
                sb_map[u] = tier1_map[u]

    enriched_rows: List[Dict[str, Any]] = []
    for e in entries:
        u = e["url"]
        host = (urlparse(u).hostname or "").rstrip(".").lower()
        t1 = tier1_map[u]
        sb = sb_map[u]
        enriched_rows.append(
            {
                "source_corpus": e["corpus"],
                "sample_or_event_id": e["id"],
                "url": u,
                "host": host,
                "tier1_safe": t1.is_safe,
                "tier1_reason": t1.reason,
                "tier2b_safe": sb.is_safe,
                "tier2b_reason": sb.reason,
                "tier2c_trust_tier": tier2c_map[u],
            }
        )

    dev_rows = [r for r in enriched_rows if r["source_corpus"] == "dev_001_100"]
    db_rows = [r for r in enriched_rows if r["source_corpus"] != "dev_001_100"]

    return {
        "active_db_name": active_db.name if active_db.is_file() else "none",
        "db_total_events": db_row_count,
        "total_links": len(enriched_rows),
        "unique_urls": len(unique_urls),
        "dev_count": len(dev_rows),
        "db_count": len(db_rows),
        "tier1_blocked_rows": [r for r in enriched_rows if not r["tier1_safe"]],
        "tier2b_flagged_rows": [r for r in enriched_rows if r["tier1_safe"] and not r["tier2b_safe"]],
        "raw_rejected_candidates": raw_rejected_candidates,
        "trust_counts_rows": Counter(r["tier2c_trust_tier"] for r in enriched_rows),
        "trust_counts_unique": Counter(tier2c_map[u] for u in unique_urls),
        "host_counts": Counter(r["host"] for r in enriched_rows),
        "external_or_shortener_rows": [
            r for r in enriched_rows if r["tier2c_trust_tier"] in ("shortener", "external")
        ],
        "sb_live_used": sb_live_used,
        "rows": enriched_rows,
    }


def write_csv(rows: Sequence[Dict[str, Any]], out_path: Path) -> None:
    fieldnames = [
        "source_corpus",
        "sample_or_event_id",
        "url",
        "host",
        "tier1_safe",
        "tier1_reason",
        "tier2b_safe",
        "tier2b_reason",
        "tier2c_trust_tier",
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r[k] for k in fieldnames})


def _md_esc(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def write_report(
    adv_results: Sequence[CheckResult],
    sb_status: str,
    sb_results: Sequence[CheckResult],
    fp_audit: Dict[str, Any],
    elapsed_ms: float,
    out_path: Path,
) -> None:
    adv_pass = sum(1 for r in adv_results if r.passed)
    sb_pass = sum(1 for r in sb_results if r.passed)
    unique_total = fp_audit["unique_urls"]
    row_total = fp_audit["total_links"]
    t1_blocks = len(fp_audit["tier1_blocked_rows"])
    t2b_flags = len(fp_audit["tier2b_flagged_rows"])

    lines: List[str] = [
        "# URL Safety Benchmark & Real-World False-Positive Report",
        "",
        f"- **Generated at:** `{_now_iso()}`",
        f"- **Runtime:** `{elapsed_ms:.1f} ms`",
        f"- **Live Safe Browsing Mode:** `{sb_status}`",
        f"- **Real-World Corpora:** `dev_001_100.json` (`{fp_audit['dev_count']}` links) + `{fp_audit['active_db_name']}` (`{fp_audit['db_count']}` links across `{fp_audit['db_total_events']}` events; `{unique_total}` distinct URLs)",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        "| Suite | Result | What It Measures |",
        "| :--- | :---: | :--- |",
        f"| **1. Adversarial Traps (Tier 1 + 2A)** | **{adv_pass} / {len(adv_results)} PASS** | Blocks `javascript:`/IPs/punycode/ports/`.apk`/SSRF/malicious redirects while allowing real links |",
        f"| **2. Live Google Safe Browsing (Tier 2B)** | **{sb_pass} / {len(sb_results)} PASS** (`{sb_status}`) | Verifies `SAFE_BROWSING_API_KEY` detects official test phishing/malware/unwanted URLs & passes clean HCMUS/Forms URLs |",
        f"| **3. Real-World False-Block Rate (Tier 1)** | **{t1_blocks} / {row_total} (`{(100.0 * t1_blocks / row_total if row_total else 0.0):.1f}%`)** | Legitimate `dev_001_100.json` + DB links wrongly blocked by Tier 1 rules |",
        f"| **4. Real-World Threat Matches (Tier 2B)** | **{t2b_flags} / {row_total}** | Real campus/DB links flagged by Google Safe Browsing (`sb_live={fp_audit['sb_live_used']}`) |",
        "",
        "---",
        "",
        "## 1. Live Google Safe Browsing Smoke Test (Official Harmless Test URLs)",
        "",
    ]

    if not sb_results:
        lines.append(f"Skipped (`{sb_status}`). Run without `--offline` and with `SAFE_BROWSING_API_KEY` set to execute live checks.")
        lines.append("")
    else:
        lines.extend(
            [
                "| Check | URL | Expected | Actual | Status |",
                "| :--- | :--- | :--- | :--- | :---: |",
            ]
        )
        for r in sb_results:
            lines.append(
                f"| `{r.name}` | `{_md_esc(r.detail)}` | `{_md_esc(r.expected)}` | `{_md_esc(r.actual)}` | **{'PASS' if r.passed else 'FAIL'}** |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 2. Tier 2C Domain Trust Breakdown on Real Event Links",
            "",
            "| Tier 2C UI Trust Tier | Link Occurrences | Distinct URLs | UI Behavior |",
            "| :--- | ---: | ---: | :--- |",
            f"| `trusted` (`*.edu.vn`, `forms.gle`, `docs.google.com`, `forms.office.com`, `myaloha.vn`, etc.) | {fp_audit['trust_counts_rows'].get('trusted', 0)} | {fp_audit['trust_counts_unique'].get('trusted', 0)} | Green badge, single-click open |",
            f"| `shortener` (`bit.ly`, `tinyurl.com`, `link.hcmus.edu.vn`, `t.sab.edu.vn`, etc.) | {fp_audit['trust_counts_rows'].get('shortener', 0)} | {fp_audit['trust_counts_unique'].get('shortener', 0)} | Expanded in Tier 2A; amber `⚠` + confirmation dialog if unexpanded |",
            f"| `external` (Partner/third-party domains) | {fp_audit['trust_counts_rows'].get('external', 0)} | {fp_audit['trust_counts_unique'].get('external', 0)} | Amber `⚠ Đăng ký (<host>)` badge + confirmation dialog |",
            "",
            "### Top Registration Domains Seen in Real Events",
            "",
            "| Host | Count | Tier 2C Tier |",
            "| :--- | ---: | :--- |",
        ]
    )
    for host, cnt in fp_audit["host_counts"].most_common(12):
        tier = _classify_tier2c_ui_trust(f"https://{host}/")
        lines.append(f"| `{host}` | {cnt} | `{tier}` |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Flagged / Blocked Real-World URLs & Non-Trusted Domains Review",
            "",
            f"- **Tier 1 false blocks on real `registration_url`s:** `{t1_blocks}`",
            f"- **Tier 2B Safe Browsing threat hits on real `registration_url`s:** `{t2b_flags}`",
            f"- **Unsafe non-registration URLs skipped during raw extraction (`dev_001_100`):** `{len(fp_audit['raw_rejected_candidates'])}`",
            "",
        ]
    )

    if fp_audit["tier1_blocked_rows"] or fp_audit["tier2b_flagged_rows"]:
        lines.extend(
            [
                "| Corpus | ID | URL | Tier 1 | Tier 2B |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for r in fp_audit["tier1_blocked_rows"] + fp_audit["tier2b_flagged_rows"]:
            lines.append(
                f"| `{r['source_corpus']}` | `{r['sample_or_event_id']}` | `{_md_esc(r['url'])}` | `{_md_esc(r['tier1_reason'])}` | `{_md_esc(r['tier2b_reason'])}` |"
            )
        lines.append("")

    if fp_audit["external_or_shortener_rows"]:
        lines.extend(
            [
                f"### Real Events Receiving Tier 2C Amber Prompt (`shortener` / `external`: {len(fp_audit['external_or_shortener_rows'])} links)",
                "",
                "| Corpus | ID | Host | Tier | URL |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for r in fp_audit["external_or_shortener_rows"]:
            lines.append(
                f"| `{r['source_corpus']}` | `{r['sample_or_event_id']}` | `{_md_esc(r['host'])}` | `{r['tier2c_trust_tier']}` | `{_md_esc(r['url'])}` |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            f"## 4. Adversarial Trap Details (`{adv_pass}/{len(adv_results)} PASS`)",
            "",
            "| Check | Expected | Actual | Status |",
            "| :--- | :--- | :--- | :---: |",
        ]
    )
    for r in adv_results:
        lines.append(
            f"| `{r.name}` | `{_md_esc(r.expected)}` | `{_md_esc(r.actual)}` | **{'PASS' if r.passed else 'FAIL'}** |"
        )
    lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate URL safety (Tier 1, 2A, 2B, 2C) & real-world FPR.")
    parser.add_argument("--offline", action="store_true", help="Skip live Google Safe Browsing network calls.")
    parser.add_argument("--dev-input", type=Path, default=DEFAULT_DEV_DATASET)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--csv-out", type=Path, default=EVAL_DIR / "results.csv")
    parser.add_argument("--md-out", type=Path, default=EVAL_DIR / "REPORT.md")
    args = parser.parse_args()

    t0 = time.monotonic()
    api_key = "" if args.offline else _load_safe_browsing_key()

    adv_results = run_adversarial_suite()
    sb_status, sb_results = run_live_safe_browsing_suite(api_key=api_key, offline=args.offline)
    fp_audit = run_real_world_fp_audit(
        dev_path=args.dev_input,
        db_path=args.db,
        api_key=api_key,
        offline=args.offline,
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    write_csv(fp_audit["rows"], args.csv_out)
    write_report(adv_results, sb_status, sb_results, fp_audit, elapsed_ms, args.md_out)

    adv_pass = sum(1 for r in adv_results if r.passed)
    sb_pass = sum(1 for r in sb_results if r.passed)
    print(
        f"[url_safety_bench] {elapsed_ms:.1f} ms | adversarial={adv_pass}/{len(adv_results)} | "
        f"safe_browsing({sb_status})={sb_pass}/{len(sb_results)} | "
        f"real_links={fp_audit['total_links']} (unique={fp_audit['unique_urls']}) | "
        f"tier1_blocks={len(fp_audit['tier1_blocked_rows'])} | tier2b_flags={len(fp_audit['tier2b_flagged_rows'])} | "
        f"tier2c={dict(fp_audit['trust_counts_rows'])}"
    )
    print(f"Wrote CSV: {args.csv_out}")
    print(f"Wrote Report: {args.md_out}")

    all_ok = (adv_pass == len(adv_results)) and (sb_status != "LIVE_OK" or sb_pass == len(sb_results))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
