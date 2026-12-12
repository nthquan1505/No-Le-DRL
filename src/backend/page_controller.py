"""Page view controller: `/` serves the public Landing Page (or redirects active sessions), `/landing` previews it, `/login` serves auth, `/client` serves Student Portal, `/admin` serves Admin Console."""
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse

from database import get_drl_db
from database.drl_db_manager import infer_semester_label, parse_event_category
from src.frontend import VIEW_DIR, render_view
from src.model import get_current_user_optional, is_admin_authenticated

router = APIRouter(tags=["pages"])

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
