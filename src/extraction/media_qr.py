"""Stage-3 local QR-only poster link decoder (`src/extraction/media_qr.py`).

Triggered ONLY when `registration_url` is `None` and `images_url` is non-empty.
Uses local OpenCV (`cv2.QRCodeDetector`) with zero LLM vision calls.
"""

from __future__ import annotations

import logging
from typing import Callable, List, Optional, Sequence
import urllib.error
from urllib.parse import urlparse
import urllib.request

from .heuristics import NON_REGISTRATION_FB_PATH_RE, PREFERRED_REG_HOST_HINTS, clean_registration_url
from .url_safety import validate_fetchable_image_url

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB safety limit per poster
DEFAULT_MAX_IMAGES = 3
DEFAULT_DOWNLOAD_TIMEOUT = 6.0
MAX_IMAGE_REDIRECTS = 3
BLOCKED_IMAGE_CONTENT_TYPES = ("text/html", "application/javascript", "application/x-msdownload")

ImageFetcherCallable = Callable[[str, float], Optional[bytes]]
QrBytesDecoderCallable = Callable[[bytes], List[str]]


class _SafeImageRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect target against SSRF / unsafe URL rules."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        hops = getattr(req, "_safe_redirect_hops", 0) + 1
        if hops > MAX_IMAGE_REDIRECTS:
            raise urllib.error.URLError("unsafe:too_many_redirects")
        decision = validate_fetchable_image_url(newurl, resolve_dns=True)
        if not decision.is_safe:
            raise urllib.error.URLError(decision.reason)
        next_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if next_req is not None:
            next_req._safe_redirect_hops = hops
        return next_req


def _default_image_fetcher(url: str, timeout: float = DEFAULT_DOWNLOAD_TIMEOUT) -> Optional[bytes]:
    decision = validate_fetchable_image_url(url, resolve_dns=True)
    if not decision.is_safe or not decision.normalized_url:
        logger.debug("Poster URL rejected by safety check (%s): %s", decision.reason, url)
        return None
    req = urllib.request.Request(
        decision.normalized_url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        },
    )
    try:
        opener = urllib.request.build_opener(_SafeImageRedirectHandler())
        with opener.open(req, timeout=timeout) as resp:
            content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type and any(content_type.startswith(b) for b in BLOCKED_IMAGE_CONTENT_TYPES):
                return None
            content_len = resp.headers.get("Content-Length")
            if content_len and content_len.isdigit() and int(content_len) > MAX_IMAGE_BYTES:
                return None
            data = resp.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                return None
            return data
    except Exception as exc:
        logger.debug("Poster download skipped for %s: %s", url, exc)
        return None


def _is_usable_registration_qr_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "facebook.com" in host or "fb.com" in host:
        segments = [seg for seg in (parsed.path or "").split("/") if seg]
        # Reject fanpage profile QR links (/slug), post/photo/reel permalinks, or bare facebook.com
        if not segments or segments[0].lower() != "events" or NON_REGISTRATION_FB_PATH_RE.search(parsed.path or ""):
            return False
    return True


def _has_usable_qr(candidates: Sequence[str]) -> bool:
    for raw in candidates:
        cleaned = clean_registration_url(raw)
        if cleaned and _is_usable_registration_qr_url(cleaned):
            return True
    return False


def _opencv_decode_qr_bytes(image_bytes: bytes) -> List[str]:
    """Decode one or more QR strings from raw image bytes using multi-pass OpenCV preprocessing."""
    if not image_bytes:
        return []
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        return []

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return []

    detector = cv2.QRCodeDetector()
    decoded: List[str] = []

    def _collect(mat: object) -> None:
        try:
            ok, texts, _, _ = detector.detectAndDecodeMulti(mat)
            if ok and texts:
                for t in texts:
                    if t and t.strip() and t.strip() not in decoded:
                        decoded.append(t.strip())
        except Exception:
            pass
        try:
            single, _, _ = detector.detectAndDecode(mat)
            if single and single.strip() and single.strip() not in decoded:
                decoded.append(single.strip())
        except Exception:
            pass

    # Pass 1: original color image + grayscale
    _collect(img)
    try:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    except Exception:
        return decoded

    _collect(gray)
    if _has_usable_qr(decoded):
        return decoded

    # Pass 2: Otsu binarization, inverted (white-on-dark poster QRs), and 1.6x full upscale
    try:
        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        _collect(otsu)
        _collect(255 - otsu)
        if _has_usable_qr(decoded):
            return decoded

        h, w = gray.shape[:2]
        if max(h, w) <= 2200:
            upscaled = cv2.resize(gray, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
            _collect(upscaled)
            if _has_usable_qr(decoded):
                return decoded

        # Pass 3: Corner & bottom sub-crops upscaled 2.5x with quiet-zone white borders
        crops = (
            gray[h // 2 :, :],
            gray[h // 2 :, w // 2 :],
            gray[h // 2 :, : w // 2],
            gray[: h // 2, w // 2 :],
            gray[int(h * 0.58) :, int(w * 0.58) :],
            gray[int(h * 0.58) :, : int(w * 0.42)],
        )
        for crop in crops:
            if crop.size == 0 or min(crop.shape[:2]) < 24:
                continue
            up = cv2.resize(crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
            _collect(cv2.copyMakeBorder(up, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255))
            _, crop_otsu = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            _collect(cv2.copyMakeBorder(crop_otsu, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255))
            _collect(cv2.copyMakeBorder(255 - crop_otsu, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255))
            if _has_usable_qr(decoded):
                return decoded
    except Exception:
        pass

    return decoded


def resolve_registration_url_from_posters(
    images_url: Sequence[str],
    max_images: int = DEFAULT_MAX_IMAGES,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    image_fetcher: Optional[ImageFetcherCallable] = None,
    qr_decoder: Optional[QrBytesDecoderCallable] = None,
) -> Optional[str]:
    """Scan up to `max_images` poster URLs and return the best valid registration URL."""
    if not images_url:
        return None

    fetcher = image_fetcher or _default_image_fetcher
    decoder = qr_decoder or _opencv_decode_qr_bytes

    usable_candidates: List[str] = []
    for img_url in list(images_url)[: max(1, max_images)]:
        raw_bytes = fetcher(img_url, timeout)
        if not raw_bytes:
            continue
        for raw_qr in decoder(raw_bytes):
            cleaned = clean_registration_url(raw_qr)
            if cleaned and _is_usable_registration_qr_url(cleaned):
                if any(hint in cleaned.lower() for hint in PREFERRED_REG_HOST_HINTS):
                    return cleaned
                if cleaned not in usable_candidates:
                    usable_candidates.append(cleaned)
    return usable_candidates[0] if usable_candidates else None
