"""Page view controller: `/` serves Login first, `/client` serves blank client page, `/admin` serves full Admin Console."""
import asyncio
import hashlib
import ipaddress
import socket
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
import requests

from config import FEEDS_DIR
from src.model import get_current_user_optional, is_admin_authenticated
from src.frontend import VIEW_DIR, render_view

router = APIRouter(tags=["pages"])

THUMBNAIL_CACHE_DIR = FEEDS_DIR / "thumbnails"
_IMG_CT_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_EXT_TO_IMG_CT = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_FALLBACK_IMG_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="240" viewBox="0 0 400 240">'
    b'<rect width="400" height="240" fill="#f5f1ec"/>'
    b'<text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" '
    b'fill="#8b7e74" font-family="system-ui,sans-serif" font-size="14">Khong the tai anh poster</text>'
    b"</svg>"
)


def _is_safe_public_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").strip().lower()
        if not host or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        except ValueError:
            pass
        return True
    except Exception:
        return False


@router.get("/")
def serve_root_login(request: Request):
    """Entrypoint: redirect active sessions to their role workspace, otherwise render Login page."""
    if is_admin_authenticated(request):
        return RedirectResponse(url="/admin", status_code=302)
    if get_current_user_optional(request) is not None:
        return RedirectResponse(url="/client", status_code=302)
    return render_view("login.html")


@router.get("/login")
@router.get("/signin")
@router.get("/register")
def serve_login_page():
    """Render the User Sign In / Sign Up & Admin Login page."""
    return render_view("login.html")


@router.get("/va")
def serve_va_page():
    """Render the Virtual Assistant (VA DRL) conversational HTML UI."""
    return render_view("va.html")


@router.get("/client")
def serve_client_root(request: Request):
    """Redirect `/client` to the default `/client/dashboard` page."""
    if get_current_user_optional(request) is None:
        return RedirectResponse(url="/login", status_code=302)
    return RedirectResponse(url="/client/dashboard", status_code=302)


@router.get("/client/dashboard")
@router.get("/client/feeds")
@router.get("/client/following")
@router.get("/client/hidden")
@router.get("/client/recommend")
@router.get("/client/plan")
@router.get("/client/calendar")
@router.get("/client/progress")
@router.get("/client/summary")
def serve_client_page(request: Request):
    """Render the Rèn luyện Student Dashboard, Feeds, or Progress page (requires active user session)."""
    if get_current_user_optional(request) is None:
        return RedirectResponse(url="/login", status_code=302)
    return render_view("client.html")


@router.get("/client.css", include_in_schema=False)
def serve_client_css():
    target = VIEW_DIR / "client.css"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="client.css not found")
    return FileResponse(target, media_type="text/css; charset=utf-8")


@router.get("/client.js", include_in_schema=False)
def serve_client_js():
    target = VIEW_DIR / "client.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="client.js not found")
    return FileResponse(target, media_type="application/javascript; charset=utf-8")


@router.get("/admin")
def serve_admin_page(request: Request):
    """Render the full Admin Console with all current functions (requires an active admin session)."""
    if not is_admin_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return render_view("admin.html")


@router.get("/admin.css", include_in_schema=False)
def serve_admin_css():
    target = VIEW_DIR / "admin.css"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="admin.css not found")
    return FileResponse(target, media_type="text/css; charset=utf-8")


@router.get("/admin.js", include_in_schema=False)
def serve_admin_js():
    target = VIEW_DIR / "admin.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="admin.js not found")
    return FileResponse(target, media_type="application/javascript; charset=utf-8")


@router.get("/assets/pet/{filename}", include_in_schema=False)
def serve_pet_asset(filename: str):
    """Serve sliced virtual pet sprite frames and state manifest safely."""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid asset filename")
    pet_dir = (VIEW_DIR / "assets" / "pet").resolve()
    target = (pet_dir / filename).resolve()
    if target.parent != pet_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="Pet asset not found")
    media_type = "application/json; charset=utf-8" if filename.endswith(".json") else "image/png"
    return FileResponse(target, media_type=media_type)


@router.get("/sw.js", include_in_schema=False)
def serve_service_worker():
    """Serve the lightweight PWA app-shell Service Worker at root scope."""
    target = VIEW_DIR / "sw.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="sw.js not found")
    return FileResponse(
        target,
        media_type="application/javascript; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
        },
    )


def _fetch_or_load_cached_image(url: str) -> tuple[bytes, str, str]:
    THUMBNAIL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    for ext, ct in _EXT_TO_IMG_CT.items():
        cached = THUMBNAIL_CACHE_DIR / f"{digest}{ext}"
        if cached.is_file():
            return cached.read_bytes(), ct, f'"{digest}"'

    # Resolve DNS safely to avoid SSRF to private IPs
    host = (urlparse(url).hostname or "").strip()
    try:
        for info in socket.getaddrinfo(host, None):
            ip_obj = ipaddress.ip_address(info[4][0])
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'
    except Exception:
        return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'

    try:
        resp = requests.get(
            url,
            timeout=8,
            headers={"User-Agent": "Mozilla/5.0 (No-Le-DRL ImageCache)"},
            stream=True,
        )
        if resp.status_code != 200:
            return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'
        raw_ct = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        ext = _IMG_CT_TO_EXT.get(raw_ct)
        if not ext:
            return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=32768):
            total += len(chunk)
            if total > 5 * 1024 * 1024:  # 5 MB cap
                return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'
        (THUMBNAIL_CACHE_DIR / f"{digest}{ext}").write_bytes(data)
        return data, raw_ct, f'"{digest}"'
    except Exception:
        return _FALLBACK_IMG_SVG, "image/svg+xml", '"fallback"'


@router.get("/api/media/proxy", include_in_schema=False)
async def proxy_cached_event_image(request: Request, url: str = Query(..., max_length=2000)):
    """Cache external event poster images locally so repeat/offline views avoid CDN requests."""
    clean_url = (url or "").strip()
    if not _is_safe_public_http_url(clean_url):
        raise HTTPException(status_code=400, detail="Invalid image URL")
    data, media_type, etag = await asyncio.to_thread(_fetch_or_load_cached_image, clean_url)
    if request.headers.get("if-none-match") == etag and etag != '"fallback"':
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "public, max-age=2592000, immutable"})
    cache_hdr = "public, max-age=2592000, immutable" if etag != '"fallback"' else "public, max-age=300"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": cache_hdr, "ETag": etag},
    )
