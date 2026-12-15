"""Page view controller: `/` serves the public Landing Page (or redirects active sessions), `/landing` previews it, `/login` serves auth, `/client` serves Student Portal, `/admin` serves Admin Console."""
import asyncio
import hashlib
import ipaddress
import socket
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
import requests

from config import FEEDS_DIR
from database import get_drl_db
from database.drl_db_manager import infer_semester_label, parse_event_category
from src.frontend import VIEW_DIR, render_view
from src.model import get_current_user_optional, is_admin_authenticated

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


_LANDING_RUBRIC_GROUPS = 5
_LANDING_RUBRIC_ITEMS = 51
_LANDING_MAX_SAMPLE_EVENTS = 6
_LANDING_MAX_FACEBOOK_WHEN_MIXED = 4
_LANDING_MAX_EMAIL_WHEN_MIXED = 2


def _classify_public_source(sources_raw: Any) -> Tuple[str, str]:
    """Classify raw `events.sources` strictly into a public `(source_type, source_label)` pair.

    Never returns raw source text, URLs, or email addresses.
    """
    raw = str(sources_raw or "").strip().lower()
    if not raw:
        return "facebook", "Fanpage Facebook"
    segments = [seg.strip() for seg in raw.split("|")]
    non_org = [seg for seg in segments if seg and not seg.startswith("organizer:")]
    probe = " | ".join(non_org) if non_org else raw
    has_email = any(tok in probe for tok in ("email", "gmail", "outlook", "inbox"))
    has_facebook = "facebook" in probe
    if has_email and (not has_facebook or probe.startswith(("email", "gmail", "outlook"))):
        return "email", "Thông báo Email"
    return "facebook", "Fanpage Facebook"


def _format_public_sample_event(row: Dict[str, Any]) -> Dict[str, Any]:
    """Project an `events` DB row onto the strict public-only landing-summary allowlist."""
    raw_cat = row.get("category")
    maj_cat, _ = parse_event_category(raw_cat)
    category_group = f"C{maj_cat}" if maj_cat in (1, 2, 3, 4, 5) else ""
    if raw_cat is None or isinstance(raw_cat, bool):
        category_str = ""
    else:
        category_str = str(raw_cat).strip()

    raw_credit = row.get("min_credit")
    try:
        min_credit_int = max(0, int(raw_credit)) if raw_credit is not None and not isinstance(raw_credit, bool) else 0
    except (TypeError, ValueError):
        min_credit_int = 0

    is_online = bool(row.get("is_online", False))
    start_str = str(row.get("event_start_datetime") or "").strip()
    reg_end_str = str(row.get("reg_end_datetime") or "").strip()
    semester_str = str(row.get("semester") or "").strip()
    if not semester_str and start_str:
        semester_str = infer_semester_label(start_str) or ""

    location_str = str(row.get("location") or "").strip()
    if not location_str and is_online:
        location_str = "Trực tuyến (Online)"

    source_type, source_label = _classify_public_source(row.get("sources"))

    return {
        "event_id": int(row["event_id"]),
        "title": str(row.get("title") or "").strip(),
        "category": category_str,
        "category_group": category_group,
        "min_credit": min_credit_int,
        "semester": semester_str,
        "is_online": is_online,
        "location": location_str,
        "event_start_datetime": start_str,
        "reg_end_datetime": reg_end_str,
        "source_type": source_type,
        "source_label": source_label,
    }


def _select_balanced_sample_events(rows: List[Dict[str, Any]], limit: int = _LANDING_MAX_SAMPLE_EVENTS) -> List[Dict[str, Any]]:
    """Select up to `limit` sanitized events, mixing both Facebook and Email items when both exist."""
    fb_items: List[Dict[str, Any]] = []
    email_items: List[Dict[str, Any]] = []
    seen_ids = set()

    for row in rows:
        eid_raw = row.get("event_id")
        title = str(row.get("title") or "").strip()
        if eid_raw is None or not title:
            continue
        eid = int(eid_raw)
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        formatted = _format_public_sample_event(row)
        if formatted["source_type"] == "email":
            email_items.append(formatted)
        else:
            fb_items.append(formatted)

    if fb_items and email_items:
        selected_fb = fb_items[:_LANDING_MAX_FACEBOOK_WHEN_MIXED]
        selected_email = email_items[:_LANDING_MAX_EMAIL_WHEN_MIXED]
        rem_fb = fb_items[len(selected_fb):]
        rem_email = email_items[len(selected_email):]
        while len(selected_fb) + len(selected_email) < limit and (rem_fb or rem_email):
            if rem_fb:
                selected_fb.append(rem_fb.pop(0))
            elif rem_email:
                selected_email.append(rem_email.pop(0))

        # Interleave so both Facebook and Email badges appear in the top few cards too.
        interleaved: List[Dict[str, Any]] = []
        i_fb = 0
        i_em = 0
        while len(interleaved) < limit and (i_fb < len(selected_fb) or i_em < len(selected_email)):
            if i_fb < len(selected_fb):
                interleaved.append(selected_fb[i_fb])
                i_fb += 1
            if len(interleaved) < limit and i_em < len(selected_email):
                interleaved.append(selected_email[i_em])
                i_em += 1
        return interleaved[:limit]

    combined = fb_items or email_items
    return combined[:limit]


@router.get("/")
def serve_root_landing(request: Request):
    """Entrypoint: redirect active sessions to their role workspace, otherwise render Landing Page."""
    if is_admin_authenticated(request):
        return RedirectResponse(url="/admin", status_code=302)
    if get_current_user_optional(request) is not None:
        return RedirectResponse(url="/client", status_code=302)
    return render_view("landing.html")


@router.get("/landing")
def serve_landing_page():
    """Render the public Landing Page unconditionally (useful for previewing even when logged in)."""
    return render_view("landing.html")


@router.get("/landing.css", include_in_schema=False)
def serve_landing_css():
    target = VIEW_DIR / "landing.css"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="landing.css not found")
    return FileResponse(target, media_type="text/css; charset=utf-8")


@router.get("/landing.js", include_in_schema=False)
def serve_landing_js():
    target = VIEW_DIR / "landing.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="landing.js not found")
    return FileResponse(target, media_type="application/javascript; charset=utf-8")


@router.get("/api/public/landing-summary")
def get_public_landing_summary(
    limit: int = Query(default=_LANDING_MAX_SAMPLE_EVENTS, ge=1, le=20),
) -> Dict[str, Any]:
    """Read-only unauthenticated summary of public activity stats and safe sample events for the Landing Page."""
    payload: Dict[str, Any] = {
        "stats": {
            "total_events": 0,
            "total_fanpages": 0,
            "rubric_groups": _LANDING_RUBRIC_GROUPS,
            "rubric_items": _LANDING_RUBRIC_ITEMS,
        },
        "sample_events": [],
    }
    try:
        db = get_drl_db()
        ev_count_row = db.fetch_one(
            "SELECT COUNT(*) AS cnt FROM events WHERE COALESCE(is_cancelled, FALSE) = FALSE;",
            fallback=None,
        )
        fp_count_row = db.fetch_one(
            "SELECT COUNT(*) AS cnt FROM fanpages;",
            fallback=None,
        )
        payload["stats"]["total_events"] = int((ev_count_row or {}).get("cnt") or 0)
        payload["stats"]["total_fanpages"] = int((fp_count_row or {}).get("cnt") or 0)

        general_rows = db.fetch_all(
            """
            SELECT event_id, title, category, min_credit, semester, is_online,
                   location, event_start_datetime, reg_end_datetime, sources
            FROM events
            WHERE COALESCE(is_cancelled, FALSE) = FALSE
              AND title IS NOT NULL
              AND TRIM(title) <> ''
            ORDER BY
              CASE WHEN category IS NOT NULL AND TRIM(CAST(category AS TEXT)) <> '' THEN 0 ELSE 1 END ASC,
              event_id DESC
            LIMIT 24;
            """,
            table="events",
            fallback=[],
        )
        email_rows = db.fetch_all(
            """
            SELECT event_id, title, category, min_credit, semester, is_online,
                   location, event_start_datetime, reg_end_datetime, sources
            FROM events
            WHERE COALESCE(is_cancelled, FALSE) = FALSE
              AND title IS NOT NULL
              AND TRIM(title) <> ''
              AND (
                LOWER(COALESCE(sources, '')) LIKE '%email%'
                OR LOWER(COALESCE(sources, '')) LIKE '%gmail%'
                OR LOWER(COALESCE(sources, '')) LIKE '%outlook%'
                OR LOWER(COALESCE(sources, '')) LIKE '%inbox%'
              )
            ORDER BY
              CASE WHEN category IS NOT NULL AND TRIM(CAST(category AS TEXT)) <> '' THEN 0 ELSE 1 END ASC,
              event_id DESC
            LIMIT 12;
            """,
            table="events",
            fallback=[],
        )

        candidate_rows = list(general_rows or []) + list(email_rows or [])
        if candidate_rows and not any(
            _classify_public_source(r.get("sources"))[0] == "facebook" for r in candidate_rows
        ):
            fb_rows = db.fetch_all(
                """
                SELECT event_id, title, category, min_credit, semester, is_online,
                       location, event_start_datetime, reg_end_datetime, sources
                FROM events
                WHERE COALESCE(is_cancelled, FALSE) = FALSE
                  AND title IS NOT NULL
                  AND TRIM(title) <> ''
                  AND (
                    LOWER(COALESCE(sources, '')) LIKE '%facebook%'
                    OR (
                      LOWER(COALESCE(sources, '')) NOT LIKE '%email%'
                      AND LOWER(COALESCE(sources, '')) NOT LIKE '%gmail%'
                      AND LOWER(COALESCE(sources, '')) NOT LIKE '%outlook%'
                      AND LOWER(COALESCE(sources, '')) NOT LIKE '%inbox%'
                    )
                  )
                ORDER BY
                  CASE WHEN category IS NOT NULL AND TRIM(CAST(category AS TEXT)) <> '' THEN 0 ELSE 1 END ASC,
                  event_id DESC
                LIMIT 12;
                """,
                table="events",
                fallback=[],
            )
            candidate_rows.extend(list(fb_rows or []))

        payload["sample_events"] = _select_balanced_sample_events(
            candidate_rows,
            limit=limit,
        )
    except Exception:
        return payload

    return payload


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


def _serve_frontend_asset(filename: str, media_type: str) -> FileResponse:
    target = VIEW_DIR / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"{filename} not found")
    return FileResponse(target, media_type=media_type)


@router.get("/favicon.svg", include_in_schema=False)
def serve_favicon_svg():
    return _serve_frontend_asset("favicon.svg", "image/svg+xml; charset=utf-8")


@router.get("/favicon.png", include_in_schema=False)
def serve_favicon_png():
    return _serve_frontend_asset("favicon.png", "image/png")


@router.get("/apple-touch-icon.png", include_in_schema=False)
def serve_apple_touch_icon():
    return _serve_frontend_asset("apple-touch-icon.png", "image/png")


@router.get("/favicon.ico", include_in_schema=False)
def serve_favicon_ico():
    return _serve_frontend_asset("favicon.ico", "image/x-icon")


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
