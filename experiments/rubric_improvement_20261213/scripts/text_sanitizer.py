"""Leakage-controlled text sanitization and canonical URL helpers."""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

# Explicit DRL criterion/point/group markers that leak the target label
EXPLICIT_DRL_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    (
        "criterion_code",
        re.compile(
            r"(?i)(?:\b(?:mục|điều|tiêu\s*chí)\s*(?:[1-6]\.\d+|[1-9]|I{1,3}|IV|V|VI)\b"
            r"|\bmã\s*(?:mục|đrl)\s*[:=]?\s*[1-6]\.\d+\b)"
        ),
    ),
    (
        "drl_points_phrase",
        re.compile(
            r"(?i)(?:[+\-]?\s*\d+\s*(?:đ|điểm)\s*(?:rèn\s*luyện|đrl)"
            r"|(?:cộng|tính|nhận|được|hưởng|ghi\s*nhận|quy\s*đổi)\s*(?:thêm\s*)?(?:\d+\s*)?(?:điểm\s*rèn\s*luyện|đrl)"
            r"|\[[^\]]*(?:đrl|điểm\s*rèn\s*luyện)[^\]]*\]"
            r"|\([^\)]*(?:đrl|điểm\s*rèn\s*luyện)[^\)]*\)"
            r"|\bđrl\b\s*[:\-]?\s*[+\-]?\s*\d+(?:\s*(?:đ|điểm))?)"
        ),
    ),
    (
        "drl_mention",
        re.compile(r"(?i)(?:\bđiểm\s*rèn\s*luyện\b|\bđrl\b)"),
    ),
    (
        "organizer_pipe_tag",
        re.compile(r"\s*\|\s*organizer\s*:[^|\n]+", re.IGNORECASE),
    ),
]


def canonicalize_facebook_url(url: str) -> str:
    """Normalize Facebook post URLs deterministically for cross-source matching."""
    raw = unicodedata.normalize("NFC", str(url or "")).strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = "https"
    netloc = parsed.netloc.lower()
    if netloc in {"m.facebook.com", "mbasic.facebook.com", "web.facebook.com", "facebook.com"}:
        netloc = "www.facebook.com"
    path = re.sub(r"/+$", "", parsed.path)
    # Strip tracking params, preserve story_fbid/id/fbid when permalink.php
    qs = parse_qs(parsed.query, keep_blank_values=False)
    keep_keys = ("story_fbid", "id", "fbid", "v")
    kept = {k: sorted(qs[k]) for k in keep_keys if k in qs}
    query_str = urlencode(kept, doseq=True)
    return urlunparse((scheme, netloc, path, "", query_str, "")).lower()


def detect_explicit_drl_clues(title: str, description: str) -> Tuple[bool, List[str]]:
    """Detect explicit DRL/criterion/point references in title or description."""
    combined = f"{title or ''}\n{description or ''}"
    snippets: List[str] = []
    seen = set()
    for name, pat in EXPLICIT_DRL_PATTERNS:
        for m in pat.finditer(combined):
            snip = re.sub(r"\s+", " ", m.group(0)).strip()
            key = (name, snip.lower())
            if snip and key not in seen:
                seen.add(key)
                snippets.append(f"[{name}] {snip}")
    return (len(snippets) > 0, snippets)


def sanitize_event_text(title: str, description: str) -> Dict[str, str]:
    """Remove explicit DRL criterion codes/point promises while preserving activity semantics."""
    t_clean = unicodedata.normalize("NFC", str(title or ""))
    d_clean = unicodedata.normalize("NFC", str(description or ""))
    for _, pat in EXPLICIT_DRL_PATTERNS:
        t_clean = pat.sub(" ", t_clean)
        d_clean = pat.sub(" ", d_clean)
    t_clean = re.sub(r"\s+", " ", t_clean).strip(" -|•·,.;:")
    d_clean = re.sub(r"\s+", " ", d_clean).strip()
    return {"title": t_clean, "description": d_clean}
