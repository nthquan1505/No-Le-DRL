"""Deterministic Tier-1 + Tier-2A URL safety and SSRF guard (`src/extraction/url_safety.py`).

Tier 1: Zero-latency static checks for extracted registration URLs and poster QR URLs,
plus DNS/IP SSRF protection for outbound image fetches in `media_qr.py`.
Tier 2A: Cached shortener/redirect expansion & HTTP response header inspection
(`Content-Type` and `Content-Disposition` filename validation).
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import logging
from pathlib import Path
import re
import socket
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
import urllib.error
from urllib.parse import unquote, urljoin, urlparse
import urllib.request

logger = logging.getLogger(__name__)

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

SHORTENER_HOSTS = frozenset(
    {
        "bit.ly",
        "bitly.com",
        "tinyurl.com",
        "t.co",
        "t.ly",
        "rebrand.ly",
        "rb.gy",
        "cutt.ly",
        "shorturl.at",
        "s.net.vn",
        "s.id",
        "rg.link",
        "goo.gl",
        "is.gd",
        "v.gd",
        "ow.ly",
        "buff.ly",
        "by.com.vn",
        "by.tn",
        "bom.so",
        "bom.to",
        "link.hcmus.edu.vn",
        "t.sab.edu.vn",
    }
)

TRUSTED_DESTINATION_SUFFIXES: Tuple[str, ...] = (
    "edu.vn",
    "forms.gle",
    "docs.google.com",
    "forms.office.com",
    "myaloha.vn",
    "lu.ma",
    "eventbrite.com",
)

DANGEROUS_CONTENT_TYPES: Tuple[str, ...] = (
    "application/vnd.android.package-archive",
    "application/x-msdownload",
    "application/x-dosexec",
    "application/x-msi",
    "application/x-apple-diskimage",
    "application/x-sh",
    "application/x-shellscript",
    "application/x-bat",
    "application/x-csh",
    "application/java-archive",
    "application/x-iso9660-image",
    "application/vnd.ms-word.document.macroenabled.12",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "application/vnd.ms-powerpoint.presentation.macroenabled.12",
)

DEFAULT_URL_CACHE_PATH = Path(__file__).resolve().parents[2] / "data" / "url_safety_cache.json"
DEFAULT_INSPECT_TIMEOUT = 3.5
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_CACHE_TTL_SECONDS = 86400

_CONTROL_OR_WHITESPACE_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_NUMERIC_LABEL_RE = re.compile(r"^(?:\d+|0x[0-9a-f]+|0[0-7]+)$", re.IGNORECASE)
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_CONTENT_DISP_RFC5987_RE = re.compile(r"filename\*\s*=\s*(?:[^']*)'[^']*'([^;\s]+)", re.IGNORECASE)
_CONTENT_DISP_BASIC_RE = re.compile(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)', re.IGNORECASE)

HttpProbeCallable = Callable[[str, str, float], Tuple[int, Mapping[str, str]]]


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
    """Validate an outbound URL statically and guard against SSRF to non-public IPs."""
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


def is_shortener_url(raw_url: Any) -> bool:
    """Return True if the URL hostname belongs to a known link shortener."""
    if not raw_url:
        return False
    host = (urlparse(str(raw_url).strip()).hostname or "").rstrip(".").lower()
    return host in SHORTENER_HOSTS


def is_trusted_registration_host(host: str) -> bool:
    """Return True for verified academic/form hosts (excluding shorteners)."""
    cleaned = (host or "").rstrip(".").lower()
    if not cleaned or cleaned in SHORTENER_HOSTS:
        return False
    return any(cleaned == suffix or cleaned.endswith(f".{suffix}") for suffix in TRUSTED_DESTINATION_SUFFIXES)


def extract_filename_from_content_disposition(header_value: Optional[str]) -> Optional[str]:
    """Extract sanitized filename from RFC 5987 or quoted/unquoted Content-Disposition."""
    if not header_value:
        return None
    raw = str(header_value)
    match = _CONTENT_DISP_RFC5987_RE.search(raw)
    if match:
        candidate = unquote(match.group(1)).strip(" \"'")
    else:
        basic = _CONTENT_DISP_BASIC_RE.search(raw)
        if not basic:
            return None
        candidate = unquote(basic.group(1) or basic.group(2) or "").strip(" \"'")
    if not candidate:
        return None
    return candidate.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip() or None


def validate_response_headers(
    content_type: Optional[str],
    content_disposition: Optional[str],
) -> UrlSafetyDecision:
    """Check Content-Type and Content-Disposition filename for executable/macro payloads."""
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    if ctype and ctype in DANGEROUS_CONTENT_TYPES:
        return UrlSafetyDecision(is_safe=False, reason=f"unsafe:dangerous_content_type ({ctype})")

    filename = extract_filename_from_content_disposition(content_disposition)
    if filename:
        low_name = filename.lower()
        for ext in DANGEROUS_FILE_EXTENSIONS:
            if low_name.endswith(ext):
                return UrlSafetyDecision(
                    is_safe=False,
                    reason=f"unsafe:dangerous_content_disposition ({ext})",
                )
    return UrlSafetyDecision(is_safe=True, reason="ok")


class _NoAutoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop urllib from following redirects automatically so each hop is SSRF-checked."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _default_http_probe(url: str, method: str, timeout: float) -> Tuple[int, Mapping[str, str]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    if method.upper() == "GET":
        headers["Range"] = "bytes=0-0"
    req = urllib.request.Request(url, headers=headers, method=method.upper())
    opener = urllib.request.build_opener(_NoAutoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as err:
        resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        return int(err.code), resp_headers


def inspect_and_expand_url(
    raw_url: Any,
    *,
    timeout: float = DEFAULT_INSPECT_TIMEOUT,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    resolve_dns: bool = True,
    http_probe: Optional[HttpProbeCallable] = None,
) -> UrlSafetyDecision:
    """Expand shorteners/redirects hop-by-hop with SSRF & header inspection.

    Confirmed unsafe hops or dangerous response headers fail closed (`is_safe=False`).
    Transient network timeouts or connection errors fail open (`ok:network_unavailable_fallback`).
    """
    base = validate_external_url(raw_url, check_dangerous_ext=True)
    if not base.is_safe or not base.normalized_url:
        return base

    probe = http_probe or _default_http_probe
    original_url = base.normalized_url
    current_url = original_url

    try:
        for hop in range(max_redirects + 1):
            hop_dec = validate_fetchable_image_url(current_url, resolve_dns=resolve_dns)
            if not hop_dec.is_safe:
                if hop == 0:
                    return hop_dec
                return UrlSafetyDecision(is_safe=False, reason=f"unsafe:redirect_target:{hop_dec.reason}")

            status, raw_headers = probe(current_url, "HEAD", timeout)
            if status in (405, 501):
                status, raw_headers = probe(current_url, "GET", timeout)

            headers = {str(k).lower(): str(v) for k, v in (raw_headers or {}).items()}
            location = headers.get("location", "").strip()

            if status in _REDIRECT_CODES and location:
                if hop == max_redirects:
                    return UrlSafetyDecision(is_safe=False, reason="unsafe:too_many_redirects")
                current_url = urljoin(current_url, location)
                continue

            header_dec = validate_response_headers(
                headers.get("content-type"),
                headers.get("content-disposition"),
            )
            if not header_dec.is_safe:
                return header_dec

            expanded = current_url != original_url
            return UrlSafetyDecision(
                is_safe=True,
                reason="ok:expanded" if expanded else "ok:header_checked",
                normalized_url=current_url,
            )
    except OSError as exc:
        logger.debug("URL inspection network fallback for %s: %s", original_url, exc)
        return UrlSafetyDecision(
            is_safe=True,
            reason="ok:network_unavailable_fallback",
            normalized_url=original_url,
        )

    return UrlSafetyDecision(is_safe=False, reason="unsafe:too_many_redirects")


class RegistrationUrlInspector:
    """Cached Tier-2A inspector for registration URLs in `ExtractionPipeline`."""

    def __init__(
        self,
        cache_path: Optional[Path] = DEFAULT_URL_CACHE_PATH,
        enable_network_inspection: bool = True,
        timeout: float = DEFAULT_INSPECT_TIMEOUT,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        resolve_dns: bool = True,
        http_probe: Optional[HttpProbeCallable] = None,
    ) -> None:
        self.cache_path = cache_path
        self.enable_network_inspection = enable_network_inspection
        self.timeout = timeout
        self.max_redirects = max_redirects
        self.cache_ttl_seconds = max(0, int(cache_ttl_seconds))
        self.resolve_dns = resolve_dns
        self.http_probe = http_probe
        self._cache: Dict[str, Dict[str, Any]] = self._load_cache()

    def _load_cache(self) -> Dict[str, Dict[str, Any]]:
        if not self.cache_path or not self.cache_path.is_file():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(
                json.dumps(self._cache, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass

    def inspect(self, raw_url: Any) -> UrlSafetyDecision:
        base = validate_external_url(raw_url, check_dangerous_ext=True)
        if not base.is_safe or not base.normalized_url:
            return base

        url = base.normalized_url
        if not self.enable_network_inspection:
            return base

        host = (urlparse(url).hostname or "").rstrip(".").lower()
        if is_trusted_registration_host(host):
            return UrlSafetyDecision(is_safe=True, reason="ok:trusted_host", normalized_url=url)

        now = time.time()
        cached = self._cache.get(url)
        if cached is not None:
            cached_ts = float(cached.get("ts") or 0.0)
            if self.cache_ttl_seconds == 0 or (now - cached_ts) <= self.cache_ttl_seconds:
                return UrlSafetyDecision(
                    is_safe=bool(cached.get("is_safe")),
                    reason=str(cached.get("reason") or "ok:cached"),
                    normalized_url=cached.get("normalized_url"),
                )

        decision = inspect_and_expand_url(
            url,
            timeout=self.timeout,
            max_redirects=self.max_redirects,
            resolve_dns=self.resolve_dns,
            http_probe=self.http_probe,
        )
        if decision.reason != "ok:network_unavailable_fallback":
            self._cache[url] = {
                "is_safe": decision.is_safe,
                "reason": decision.reason,
                "normalized_url": decision.normalized_url,
                "ts": round(now, 2),
            }
            self._save_cache()
        return decision
