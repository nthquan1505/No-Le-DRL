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
import os
from pathlib import Path
import re
import socket
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
import urllib.error
from urllib.parse import quote, unquote, urljoin, urlparse, urlunparse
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

SAFE_BROWSING_API_URL = "https://safebrowsing.googleapis.com/v4/threatMatches:find"
SAFE_BROWSING_THREAT_TYPES: Tuple[str, ...] = (
    "MALWARE",
    "SOCIAL_ENGINEERING",
    "UNWANTED_SOFTWARE",
    "POTENTIALLY_HARMFUL_APPLICATION",
)
SAFE_BROWSING_PLATFORM_TYPES: Tuple[str, ...] = ("ANY_PLATFORM",)
SAFE_BROWSING_ENTRY_TYPES: Tuple[str, ...] = ("URL",)
SAFE_BROWSING_CLIENT_ID = "no-le-drl-extractor"
SAFE_BROWSING_CLIENT_VERSION = "1.0"
SAFE_BROWSING_MAX_BATCH = 500
DEFAULT_SAFE_BROWSING_TIMEOUT = 4.0

_CONTROL_OR_WHITESPACE_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_NUMERIC_LABEL_RE = re.compile(r"^(?:\d+|0x[0-9a-f]+|0[0-7]+)$", re.IGNORECASE)
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_CONTENT_DISP_RFC5987_RE = re.compile(r"filename\*\s*=\s*(?:[^']*)'[^']*'([^;\s]+)", re.IGNORECASE)
_CONTENT_DISP_BASIC_RE = re.compile(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)', re.IGNORECASE)

HttpProbeCallable = Callable[[str, str, float], Tuple[int, Mapping[str, str]]]
SafeBrowsingPostCallable = Callable[[str, Dict[str, Any], float], Tuple[int, str]]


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


def _to_ascii_uri(url: str) -> str:
    """Percent-encode non-ASCII IRI characters so `urllib.request` never raises UnicodeEncodeError."""
    parsed = urlparse(url)
    netloc = parsed.netloc
    try:
        netloc.encode("ascii")
    except UnicodeEncodeError:
        host = parsed.hostname or ""
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except Exception:
            ascii_host = host
        netloc = f"{ascii_host}:{parsed.port}" if parsed.port else ascii_host
    return urlunparse(
        (
            parsed.scheme,
            netloc,
            quote(parsed.path, safe="/:@!$&'()*+,;=-._~%"),
            quote(parsed.params, safe=":@!$&'()*+,;=-._~%"),
            quote(parsed.query, safe=":@!$&'()*+,;=-._~/?=%"),
            quote(parsed.fragment, safe=":@!$&'()*+,;=-._~/?=%"),
        )
    )


def _default_http_probe(url: str, method: str, timeout: float) -> Tuple[int, Mapping[str, str]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    if method.upper() == "GET":
        headers["Range"] = "bytes=0-0"
    req = urllib.request.Request(_to_ascii_uri(url), headers=headers, method=method.upper())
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


def _default_safe_browsing_post(url: str, payload: Dict[str, Any], timeout: float) -> Tuple[int, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            body = resp.read().decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as err:
        err_body = ""
        try:
            err_body = err.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return int(err.code), err_body


def check_urls_safe_browsing(
    urls: Sequence[str],
    *,
    api_key: Optional[str] = None,
    timeout: float = DEFAULT_SAFE_BROWSING_TIMEOUT,
    http_post: Optional[SafeBrowsingPostCallable] = None,
) -> Dict[str, UrlSafetyDecision]:
    """Batch-check URLs against Google Safe Browsing API v4 (`threatMatches:find`).

    Fails closed (`is_safe=False`) on confirmed threat matches and fails open
    (`ok:safe_browsing_unavailable`) on transient errors or when no key is set.
    """
    unique_urls: List[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = str(raw or "").strip()
        if u and u not in seen:
            seen.add(u)
            unique_urls.append(u)

    if not unique_urls:
        return {}

    key = (api_key if api_key is not None else os.environ.get("SAFE_BROWSING_API_KEY", "")).strip()
    if not key:
        return {
            u: UrlSafetyDecision(
                is_safe=True,
                reason="ok:safe_browsing_unconfigured",
                normalized_url=u,
            )
            for u in unique_urls
        }

    poster = http_post or _default_safe_browsing_post
    endpoint = f"{SAFE_BROWSING_API_URL}?key={quote(key, safe='')}"
    results: Dict[str, UrlSafetyDecision] = {}

    for start in range(0, len(unique_urls), SAFE_BROWSING_MAX_BATCH):
        chunk = unique_urls[start : start + SAFE_BROWSING_MAX_BATCH]
        payload = {
            "client": {
                "clientId": SAFE_BROWSING_CLIENT_ID,
                "clientVersion": SAFE_BROWSING_CLIENT_VERSION,
            },
            "threatInfo": {
                "threatTypes": list(SAFE_BROWSING_THREAT_TYPES),
                "platformTypes": list(SAFE_BROWSING_PLATFORM_TYPES),
                "threatEntryTypes": list(SAFE_BROWSING_ENTRY_TYPES),
                "threatEntries": [{"url": u} for u in chunk],
            },
        }
        try:
            status, body = poster(endpoint, payload, timeout)
            if status != 200:
                logger.warning("Google Safe Browsing lookup returned HTTP %s (failing open)", status)
                for u in chunk:
                    results[u] = UrlSafetyDecision(
                        is_safe=True,
                        reason="ok:safe_browsing_unavailable",
                        normalized_url=u,
                    )
                continue

            parsed_body = json.loads(body) if body.strip() else {}
            if not isinstance(parsed_body, dict):
                raise ValueError("Safe Browsing response is not a JSON object")

            matched_threats: Dict[str, str] = {}
            for match in parsed_body.get("matches") or []:
                if not isinstance(match, dict):
                    continue
                threat_url = str((match.get("threat") or {}).get("url") or "").strip()
                threat_type = str(match.get("threatType") or "UNKNOWN").strip() or "UNKNOWN"
                if threat_url and threat_url not in matched_threats:
                    matched_threats[threat_url] = threat_type

            for u in chunk:
                threat_type = matched_threats.get(u)
                if threat_type:
                    results[u] = UrlSafetyDecision(
                        is_safe=False,
                        reason=f"unsafe:safe_browsing ({threat_type})",
                    )
                else:
                    results[u] = UrlSafetyDecision(
                        is_safe=True,
                        reason="ok:safe_browsing_clean",
                        normalized_url=u,
                    )
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Google Safe Browsing lookup error (%s); failing open", type(exc).__name__)
            for u in chunk:
                results[u] = UrlSafetyDecision(
                    is_safe=True,
                    reason="ok:safe_browsing_unavailable",
                    normalized_url=u,
                )

    return results


class RegistrationUrlInspector:
    """Cached Tier-2A + optional Tier-2B inspector for registration URLs in `ExtractionPipeline`."""

    def __init__(
        self,
        cache_path: Optional[Path] = DEFAULT_URL_CACHE_PATH,
        enable_network_inspection: bool = True,
        timeout: float = DEFAULT_INSPECT_TIMEOUT,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        resolve_dns: bool = True,
        http_probe: Optional[HttpProbeCallable] = None,
        safe_browsing_api_key: Optional[str] = None,
        enable_safe_browsing: bool = True,
        safe_browsing_timeout: float = DEFAULT_SAFE_BROWSING_TIMEOUT,
        safe_browsing_post: Optional[SafeBrowsingPostCallable] = None,
    ) -> None:
        self.cache_path = cache_path
        self.enable_network_inspection = enable_network_inspection
        self.timeout = timeout
        self.max_redirects = max_redirects
        self.cache_ttl_seconds = max(0, int(cache_ttl_seconds))
        self.resolve_dns = resolve_dns
        self.http_probe = http_probe
        self.safe_browsing_api_key = safe_browsing_api_key
        self.enable_safe_browsing = enable_safe_browsing
        self.safe_browsing_timeout = safe_browsing_timeout
        self.safe_browsing_post = safe_browsing_post
        self._cache: Dict[str, Dict[str, Any]] = self._load_cache()

    def _effective_safe_browsing_key(self) -> str:
        if not self.enable_network_inspection or not self.enable_safe_browsing:
            return ""
        raw = self.safe_browsing_api_key if self.safe_browsing_api_key is not None else os.environ.get("SAFE_BROWSING_API_KEY", "")
        return str(raw or "").strip()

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

    def _fresh_cache_entry(self, url: str, now: float) -> Optional[Dict[str, Any]]:
        cached = self._cache.get(url)
        if cached is None:
            return None
        cached_ts = float(cached.get("ts") or 0.0)
        if self.cache_ttl_seconds == 0 or (now - cached_ts) <= self.cache_ttl_seconds:
            return cached
        return None

    def inspect(self, raw_url: Any) -> UrlSafetyDecision:
        raw_str = str(raw_url or "")
        batch_res = self.inspect_batch([raw_str])
        return batch_res.get(raw_str) or validate_external_url(raw_url, check_dangerous_ext=True)

    def inspect_batch(self, raw_urls: Sequence[Any]) -> Dict[str, UrlSafetyDecision]:
        """Inspect multiple registration URLs with Tier 1, Tier 2A expansion, and batched Tier 2B lookup."""
        now = time.time()
        sb_key = self._effective_safe_browsing_key()
        results: Dict[str, UrlSafetyDecision] = {}
        # Maps canonical input url -> (current_decision, needs_sb_check)
        pending_for_sb: List[Tuple[str, UrlSafetyDecision]] = []
        raw_to_norm: Dict[str, str] = {}
        cache_dirty = False

        for raw in raw_urls:
            raw_key = str(raw or "")
            if raw_key in results or raw_key in raw_to_norm:
                continue

            base = validate_external_url(raw, check_dangerous_ext=True)
            if not base.is_safe or not base.normalized_url:
                results[raw_key] = base
                continue

            url = base.normalized_url
            if not self.enable_network_inspection:
                results[raw_key] = base
                continue

            raw_to_norm[raw_key] = url

            host = (urlparse(url).hostname or "").rstrip(".").lower()
            cached = self._fresh_cache_entry(url, now)

            if cached is not None:
                dec = UrlSafetyDecision(
                    is_safe=bool(cached.get("is_safe")),
                    reason=str(cached.get("reason") or "ok:cached"),
                    normalized_url=cached.get("normalized_url"),
                )
                already_sb = bool(cached.get("sb_checked"))
            elif is_trusted_registration_host(host):
                dec = UrlSafetyDecision(is_safe=True, reason="ok:trusted_host", normalized_url=url)
                already_sb = False
            else:
                dec = inspect_and_expand_url(
                    url,
                    timeout=self.timeout,
                    max_redirects=self.max_redirects,
                    resolve_dns=self.resolve_dns,
                    http_probe=self.http_probe,
                )
                already_sb = False
                if dec.reason != "ok:network_unavailable_fallback":
                    # Only write non-trusted Tier-2A result now if SB won't immediately overwrite it
                    if not (sb_key and dec.is_safe and dec.normalized_url):
                        self._cache[url] = {
                            "is_safe": dec.is_safe,
                            "reason": dec.reason,
                            "normalized_url": dec.normalized_url,
                            "sb_checked": False,
                            "ts": round(now, 2),
                        }
                        cache_dirty = True

            if dec.is_safe and dec.normalized_url and sb_key and not already_sb:
                # Avoid duplicate lookups if final expanded URL itself already has sb_checked=True
                final_url = dec.normalized_url
                final_cached = self._fresh_cache_entry(final_url, now)
                if final_url != url and final_cached is not None and bool(final_cached.get("sb_checked")):
                    final_is_safe = bool(final_cached.get("is_safe"))
                    dec = UrlSafetyDecision(
                        is_safe=final_is_safe,
                        reason=str(final_cached.get("reason") or dec.reason),
                        normalized_url=final_url if final_is_safe else None,
                    )
                    self._cache[url] = {
                        "is_safe": dec.is_safe,
                        "reason": dec.reason,
                        "normalized_url": dec.normalized_url,
                        "sb_checked": True,
                        "ts": round(now, 2),
                    }
                    cache_dirty = True
                else:
                    pending_for_sb.append((url, dec))
                    continue

            results[url] = dec

        if pending_for_sb and sb_key:
            sb_targets = [dec.normalized_url for _, dec in pending_for_sb if dec.normalized_url]
            sb_decisions = check_urls_safe_browsing(
                sb_targets,
                api_key=sb_key,
                timeout=self.safe_browsing_timeout,
                http_post=self.safe_browsing_post,
            )
            for orig_url, tier2a_dec in pending_for_sb:
                final_url = tier2a_dec.normalized_url or orig_url
                sb_dec = sb_decisions.get(final_url)
                if sb_dec is None:
                    results[orig_url] = tier2a_dec
                    continue
                if not sb_dec.is_safe:
                    final_dec = sb_dec
                    sb_checked = True
                elif sb_dec.reason == "ok:safe_browsing_clean":
                    reason = "ok:expanded+safe_browsing" if final_url != orig_url else tier2a_dec.reason
                    final_dec = UrlSafetyDecision(is_safe=True, reason=reason, normalized_url=final_url)
                    sb_checked = True
                else:
                    # Transient SB failure (fail open without marking sb_checked=True)
                    final_dec = tier2a_dec
                    sb_checked = False

                results[orig_url] = final_dec
                if tier2a_dec.reason != "ok:network_unavailable_fallback":
                    self._cache[orig_url] = {
                        "is_safe": final_dec.is_safe,
                        "reason": final_dec.reason,
                        "normalized_url": final_dec.normalized_url,
                        "sb_checked": sb_checked,
                        "ts": round(now, 2),
                    }
                    cache_dirty = True
        else:
            for orig_url, dec in pending_for_sb:
                results[orig_url] = dec

        if cache_dirty:
            self._save_cache()

        for raw_key, norm_url in raw_to_norm.items():
            if raw_key not in results and norm_url in results:
                results[raw_key] = results[norm_url]
        return results
