"""Deterministic Tier-1 URL safety and SSRF guard (`src/extraction/url_safety.py`).

Zero-latency static checks for extracted registration URLs and poster QR URLs,
plus DNS/IP SSRF protection for outbound image fetches in `media_qr.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
import socket
from typing import Any, Optional
from urllib.parse import unquote, urlparse

ALLOWED_URL_SCHEMES = frozenset({"http", "https"})

BLOCKED_HOST_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".lan",
    ".arpa",
    ".home",
    ".localdomain",
)

BLOCKED_EXACT_HOSTS = frozenset(
    {
        "localhost",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
    }
)

DANGEROUS_FILE_EXTENSIONS = frozenset(
    {
        ".exe",
        ".msi",
        ".apk",
        ".dmg",
        ".pkg",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".scr",
        ".pif",
        ".jar",
        ".sh",
        ".iso",
        ".hta",
        ".lnk",
        ".dll",
        ".cpl",
        ".docm",
        ".xlsm",
        ".pptm",
    }
)

_CONTROL_OR_WHITESPACE_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_NUMERIC_LABEL_RE = re.compile(r"^(?:\d+|0x[0-9a-f]+|0[0-7]+)$", re.IGNORECASE)


@dataclass(frozen=True)
class UrlSafetyDecision:
    is_safe: bool
    reason: str
    normalized_url: Optional[str] = None


def _is_ip_or_obfuscated_ip(host: str) -> bool:
    """Return True if `host` is an IPv4/IPv6 literal or decimal/hex/octal obfuscated IP."""
    cleaned = (host or "").strip("[]")
    if not cleaned:
        return True
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        pass
    labels = [lbl for lbl in cleaned.split(".") if lbl]
    if not labels:
        return True
    return all(_NUMERIC_LABEL_RE.match(lbl) for lbl in labels)


def validate_external_url(raw_url: Any, *, check_dangerous_ext: bool = True) -> UrlSafetyDecision:
    """Run deterministic Tier-1 URL structural and extension safety checks."""
    if raw_url is None:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:empty_url")
    text = str(raw_url).strip()
    if not text:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:empty_url")
    if _CONTROL_OR_WHITESPACE_RE.search(text):
        return UrlSafetyDecision(is_safe=False, reason="unsafe:control_or_whitespace")

    try:
        parsed = urlparse(text)
    except ValueError:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:malformed_url")

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_URL_SCHEMES:
        return UrlSafetyDecision(is_safe=False, reason=f"unsafe:scheme ({scheme or 'none'})")

    netloc = parsed.netloc or ""
    if not netloc or "\\" in netloc:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:malformed_authority")

    if parsed.username is not None or parsed.password is not None or "@" in netloc:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:userinfo_in_url")

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:local_or_internal_host")

    if _is_ip_or_obfuscated_ip(host):
        return UrlSafetyDecision(is_safe=False, reason="unsafe:raw_ip_host")

    if "." not in host or host in BLOCKED_EXACT_HOSTS or any(host.endswith(suf) for suf in BLOCKED_HOST_SUFFIXES):
        return UrlSafetyDecision(is_safe=False, reason="unsafe:local_or_internal_host")

    if not host.isascii() or any(lbl.startswith("xn--") for lbl in host.split(".")):
        return UrlSafetyDecision(is_safe=False, reason="unsafe:idn_or_punycode_host")

    try:
        port = parsed.port
    except ValueError:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:invalid_port")
    if port not in (None, 80, 443):
        return UrlSafetyDecision(is_safe=False, reason=f"unsafe:non_standard_port ({port})")

    if check_dangerous_ext:
        path_lower = unquote(parsed.path or "").strip().lower()
        for ext in DANGEROUS_FILE_EXTENSIONS:
            if path_lower.endswith(ext):
                return UrlSafetyDecision(is_safe=False, reason=f"unsafe:dangerous_file_extension ({ext})")

    return UrlSafetyDecision(is_safe=True, reason="ok", normalized_url=text)


def validate_fetchable_image_url(raw_url: Any, *, resolve_dns: bool = True) -> UrlSafetyDecision:
    """Validate an image URL statically and guard against SSRF to non-public IPs."""
    base = validate_external_url(raw_url, check_dangerous_ext=True)
    if not base.is_safe or not base.normalized_url:
        return base

    if not resolve_dns:
        return base

    parsed = urlparse(base.normalized_url)
    host = (parsed.hostname or "").rstrip(".")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:dns_resolution_failed")

    if not addr_infos:
        return UrlSafetyDecision(is_safe=False, reason="unsafe:dns_resolution_failed")

    for info in addr_infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return UrlSafetyDecision(is_safe=False, reason="unsafe:dns_resolution_failed")
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return UrlSafetyDecision(is_safe=False, reason="unsafe:ssrf_non_public_ip")

    return base
