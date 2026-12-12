"""Google Web OAuth with encrypted per-user DB persistence (`google_oauth_tokens`)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from database import get_user_by_id, get_user_by_username, init_db
from src.backend.calendar_service import (
    GoogleCalendarApiError,
    ICT_TZ,
    create_calendar_event,
    delete_calendar_event,
    list_events_for_range,
    update_calendar_event,
)
from src.backend.google_token_store import (
    delete_google_token,
    has_google_refresh_token,
    load_google_token,
    save_google_token,
)
from src.extraction.inbox_service import sync_gmail_via_access_token
from src.frontend import render_view
from src.model.session_model import (
    USER_SESSION_COOKIE,
    get_current_user_optional,
    is_admin_user,
    start_admin_session,
    start_user_session,
)


def _get_admin_google_emails() -> Set[str]:
    raw = os.getenv("ADMIN_GOOGLE_EMAILS", "").strip()
    if not raw:
        return set()
    return {e.strip().lower() for e in raw.split(",") if e.strip()}

router = APIRouter()
SCOPES = ("https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.calendarlist.readonly")
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TOKEN_REFRESH_BUFFER_SECONDS = 60
pending = {}
sessions = {}
session_scopes: Dict[str, Set[str]] = {}


class _TokenRevokedError(Exception):
    """Raised when Google permanently rejects a refresh token (e.g. invalid_grant)."""


def _safe_current_user(request: Request):
    try:
        return get_current_user_optional(request)
    except Exception:
        return None


def _refresh_access_token(refresh_token: str) -> Optional[Tuple[str, float, Optional[str]]]:
    """Exchange a Google refresh token for a fresh access token.

    Raises `_TokenRevokedError` if Google reports `invalid_grant`/`unauthorized_client`.
    Returns `None` on transient network or config errors without revoking stored state.
    """
    try:
        client = config()
        result = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client["client_id"],
                "client_secret": client["client_secret"],
            },
            timeout=12,
        )
    except (requests.RequestException, HTTPException):
        return None

    if result.status_code in (400, 401):
        try:
            err = str(result.json().get("error") or "").strip().lower()
        except ValueError:
            err = ""
        if err in ("invalid_grant", "unauthorized_client", "invalid_token"):
            raise _TokenRevokedError(err)
        return None

    try:
        result.raise_for_status()
        data = result.json()
        access = data["access_token"]
        expires_at = time.time() + int(data["expires_in"])
        new_refresh = data.get("refresh_token") or refresh_token
        return access, expires_at, new_refresh
    except (requests.RequestException, ValueError, KeyError):
        return None


def _get_user_token_record(user_id: str) -> Optional[Dict[str, Any]]:
    """Load persisted Google token for `user_id` and proactively refresh if expiring soon."""
    record = load_google_token(user_id)
    if not record:
        return None
    now = time.time()
    access = record.get("access_token") or ""
    expiry = float(record.get("expires_at") or 0.0)
    refresh = record.get("refresh_token")
    if expiry <= now + TOKEN_REFRESH_BUFFER_SECONDS or not access:
        if not refresh:
            return record if (access and expiry > now) else None
        try:
            refreshed = _refresh_access_token(refresh)
        except _TokenRevokedError:
            delete_google_token(user_id)
            return None
        if refreshed is None:
            return record if (access and expiry > now) else None
        new_access, new_expiry, new_refresh = refreshed
        return save_google_token(
            user_id,
            access_token=new_access,
            expires_at=new_expiry,
            refresh_token=new_refresh,
            merge_existing=True,
        )
    return record


def config():
    path = os.getenv("MODULE4_GOOGLE_CLIENT_FILE")
    if not path:
        local = Path(__file__).resolve().parents[2] / "server/runtime/google-client-path.txt"
        path = local.read_text(encoding="utf8").strip() if local.exists() else ""
    if not Path(path).is_file():
        raise HTTPException(503, "Configure MODULE4_GOOGLE_CLIENT_FILE.")
    return json.loads(Path(path).read_text(encoding="utf8"))["web"]


def credential(request):
    now = time.time()
    for key, (_, _, _, deadline) in list(sessions.items()):
        if deadline <= now:
            sessions.pop(key, None)
            session_scopes.pop(key, None)

    user = _safe_current_user(request)
    if user is not None:
        record = _get_user_token_record(str(user.user_id))
        if record and record.get("access_token"):
            key = request.cookies.get(USER_SESSION_COOKIE)
            if key:
                session_scopes[key] = set(record.get("scopes") or set())
            return {"access_token": record["access_token"]}

    key = request.cookies.get(USER_SESSION_COOKIE)
    entry = sessions.get(key)
    if entry is None:
        return None
    access, expiry, refresh, deadline = entry
    if expiry <= now + TOKEN_REFRESH_BUFFER_SECONDS:
        if not refresh:
            return {"access_token": access} if (access and expiry > now) else None
        try:
            refreshed = _refresh_access_token(refresh)
        except _TokenRevokedError:
            sessions.pop(key, None)
            session_scopes.pop(key, None)
            return None
        if refreshed is None:
            return {"access_token": access} if (access and expiry > now) else None
        access, new_expiry, new_refresh = refreshed
        if sessions.get(key) != entry:
            return None
        sessions[key] = (access, new_expiry, new_refresh, deadline)
    return {"access_token": access}


def _pick_unique_google_username(base_name: str, uid: str) -> str:
    """Return a unique display username derived from the Google account name."""
    candidate = " ".join((base_name or "").split()).strip()
    if not candidate:
        return uid
    existing = get_user_by_username(candidate)
    if existing is None or existing.user_id == uid:
        return candidate
    suffix = uid.replace("google_", "")[:6]
    return f"{candidate} ({suffix})"


@router.get("/auth/google")
def begin(request: Request, connect: bool = False, gmail: bool = False, admin: bool = False):
    client = config()
    current_user = _safe_current_user(request)
    if connect and not current_user:
        raise HTTPException(401)
    redirect = os.getenv("MODULE4_GOOGLE_REDIRECT_URI") or str(request.url_for("google_callback"))
    state = secrets.token_urlsafe(32)
    for key, entry in list(pending.items()):
        if entry[0] <= time.time():
            pending.pop(key, None)
    pending[state] = (
        time.time() + 600,
        redirect,
        request.cookies.get(USER_SESSION_COOKIE) if connect else None,
        str(current_user.user_id) if (connect and current_user) else None,
        bool(admin),
    )
    requested_scopes = ["openid", "profile", "email"] if admin else ["openid", "profile", "email", *SCOPES]
    if gmail and not admin:
        requested_scopes.append(GMAIL_SCOPE)
    needs_consent = bool(connect or gmail)
    if current_user is not None and not needs_consent and not admin:
        try:
            needs_consent = not has_google_refresh_token(str(current_user.user_id))
        except Exception:
            pass
    response = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "state": state, "scope": " ".join(requested_scopes),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent" if needs_consent else "select_account",
    }))
    response.set_cookie("google_state", state, max_age=600, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return response


@router.get("/auth/google/callback")
def google_callback(request: Request, state: str = "", code: str = ""):
    if not state or state != request.cookies.get("google_state"):
        raise HTTPException(400, "Invalid OAuth state")
    entry = pending.pop(state, None)
    if not entry or entry[0] <= time.time() or not code:
        raise HTTPException(400, "Google login expired or cancelled")
    _, redirect, session = entry[:3]
    connected_user_id = entry[3] if len(entry) > 3 else None
    wants_admin = bool(entry[4]) if len(entry) > 4 else False
    current_user = _safe_current_user(request)
    if session and (session != request.cookies.get(USER_SESSION_COOKIE) or not current_user):
        raise HTTPException(401)
    client = config()
    try:
        result = requests.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": client["client_id"],
            "client_secret": client["client_secret"], "redirect_uri": redirect}, timeout=12)
        result.raise_for_status()
        data = result.json()
        access = data["access_token"]
        response = RedirectResponse("/admin" if wants_admin else "/client/dashboard", status_code=303)
        target_user_id: Optional[str] = connected_user_id or (str(current_user.user_id) if current_user else None)
        if not session:
            identity = requests.get("https://openidconnect.googleapis.com/v1/userinfo",
                                    headers={"Authorization": "Bearer " + access}, timeout=12)
            identity.raise_for_status()
            info = identity.json()
            uid = "google_" + hashlib.sha256(info["sub"].encode()).hexdigest()
            email = (info.get("email") or "").strip() or None
            email_verified = bool(info.get("email_verified", True))
            base_name = (info.get("name") or info.get("given_name") or "").strip()
            if not base_name and email:
                base_name = email.split("@", 1)[0].strip()
            chosen_username = _pick_unique_google_username(base_name, uid)

            admin_emails = _get_admin_google_emails()
            is_google_admin = bool(email and email_verified and email.lower() in admin_emails)

            user = get_user_by_id(uid)
            db = init_db()
            if not user:
                record = {
                    "user_id": uid,
                    "username": chosen_username,
                    "password": "oauth-only",
                    "start_year": time.localtime().tm_year,
                }
                if email:
                    record["email"] = email
                db.insert_record("users", record, raise_on_error=False)
                user = get_user_by_id(uid)
            elif user.username == user.user_id and chosen_username != user.username:
                updates = {"username": chosen_username}
                if email and not getattr(user, "email", None):
                    updates["email"] = email
                db.update_records("users", updates, {"user_id": uid}, raise_on_error=False)
                user = get_user_by_id(uid)
            if not user:
                raise HTTPException(409, "Cannot create Google profile")

            if wants_admin:
                if not (is_google_admin or is_admin_user(user)):
                    denied = RedirectResponse("/login?tab=admin&error=admin_google_forbidden", status_code=303)
                    denied.delete_cookie("google_state")
                    return denied
                start_admin_session(response, user_id=user.user_id)
            elif is_google_admin or is_admin_user(user):
                start_admin_session(response, user_id=user.user_id)

            target_user_id = str(user.user_id)
            session = start_user_session(response, user)
        granted = set(data.get("scope", "").split())
        if set(SCOPES).issubset(granted) or GMAIL_SCOPE in granted:
            refresh = data.get("refresh_token")
            expires_at = time.time() + int(data["expires_in"])
            effective_refresh = refresh
            effective_scopes = granted
            if target_user_id:
                saved = save_google_token(
                    target_user_id,
                    access_token=access,
                    expires_at=expires_at,
                    refresh_token=refresh,
                    scopes=granted,
                    merge_existing=True,
                )
                effective_refresh = saved.get("refresh_token")
                effective_scopes = set(saved.get("scopes") or granted)
            sessions[session] = (access, expires_at, effective_refresh, time.time() + 7 * 86400)
            session_scopes[session] = effective_scopes
        response.delete_cookie("google_state")
        return response
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise HTTPException(502, "Google authentication failed") from exc

@router.get("/client/timetable", response_class=HTMLResponse)
def timetable(request: Request, day: date | None = None):
    if not get_current_user_optional(request):
        return RedirectResponse("/login", status_code=303)
    return render_view("client.html")


@router.get("/api/client/calendar/events")
async def api_get_calendar_events(
    request: Request,
    day: date | None = Query(default=None),
    view: str = Query(default="week"),
):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")

    selected = day or datetime.now(ICT_TZ).date()
    monday = selected - timedelta(days=selected.weekday())
    sunday = monday + timedelta(days=6)
    v = (view or "week").strip().lower()
    if v == "day":
        range_start = selected
        range_end = selected
    elif v == "month":
        first_of_month = selected.replace(day=1)
        next_month = (
            date(selected.year + 1, 1, 1)
            if selected.month == 12
            else date(selected.year, selected.month + 1, 1)
        )
        last_of_month = next_month - timedelta(days=1)
        range_start = first_of_month - timedelta(days=first_of_month.weekday())
        range_end = last_of_month + timedelta(days=6 - last_of_month.weekday())
    else:
        v = "week"
        range_start = monday
        range_end = sunday

    start_dt = datetime.combine(range_start, clock_time.min, ICT_TZ)
    end_dt = datetime.combine(range_end + timedelta(days=1), clock_time.min, ICT_TZ)

    token = credential(request)
    if not token:
        return {
            "connected": False,
            "view": v,
            "range_start": range_start.isoformat(),
            "range_end": range_end.isoformat(),
            "week_start": monday.isoformat(),
            "week_end": sunday.isoformat(),
            "calendars": [],
            "events": [],
        }

    try:
        data = await asyncio.to_thread(
            list_events_for_range,
            token["access_token"],
            time_min=start_dt,
            time_max=end_dt,
        )
        return {
            "connected": True,
            "view": v,
            "range_start": range_start.isoformat(),
            "range_end": range_end.isoformat(),
            "week_start": monday.isoformat(),
            "week_end": sunday.isoformat(),
            "calendars": data["calendars"],
            "events": data["events"],
        }
    except GoogleCalendarApiError as exc:
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.post("/api/client/calendar/events")
async def api_create_calendar_event(
    request: Request,
    body: Dict[str, Any] = Body(default_factory=dict),
):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    token = credential(request)
    if not token:
        raise HTTPException(403, "Chưa kết nối Google Calendar.")
    calendar_id = str(body.get("calendar_id") or "primary").strip() or "primary"
    try:
        event = await asyncio.to_thread(
            create_calendar_event,
            token["access_token"],
            body,
            calendar_id=calendar_id,
        )
        return {"ok": True, "event": event}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GoogleCalendarApiError as exc:
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.patch("/api/client/calendar/events/{event_id}")
async def api_update_calendar_event(
    event_id: str,
    request: Request,
    body: Dict[str, Any] = Body(default_factory=dict),
):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    token = credential(request)
    if not token:
        raise HTTPException(403, "Chưa kết nối Google Calendar.")
    calendar_id = str(body.get("calendar_id") or "primary").strip() or "primary"
    try:
        event = await asyncio.to_thread(
            update_calendar_event,
            token["access_token"],
            event_id,
            body,
            calendar_id=calendar_id,
        )
        return {"ok": True, "event": event}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GoogleCalendarApiError as exc:
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.delete("/api/client/calendar/events/{event_id}")
async def api_delete_calendar_event(
    event_id: str,
    request: Request,
    calendar_id: str = Query(default="primary"),
):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    token = credential(request)
    if not token:
        raise HTTPException(403, "Chưa kết nối Google Calendar.")
    try:
        await asyncio.to_thread(
            delete_calendar_event,
            token["access_token"],
            event_id,
            calendar_id=calendar_id or "primary",
        )
        return {"ok": True}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GoogleCalendarApiError as exc:
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get("/api/client/google-status")
def google_status(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    record = _get_user_token_record(str(user.user_id))
    token = {"access_token": record["access_token"]} if (record and record.get("access_token")) else credential(request)
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    scopes = set(record.get("scopes") or set()) if record else session_scopes.get(key, set())
    calendar_authorized = bool(token and (not scopes or set(SCOPES).issubset(scopes)))
    return {
        "connected": bool(token),
        "calendar_authorized": calendar_authorized,
        "gmail_authorized": bool(token and GMAIL_SCOPE in scopes),
        "has_refresh_token": bool(record and record.get("refresh_token")),
    }


@router.post("/api/client/google/disconnect")
def google_disconnect(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    delete_google_token(str(user.user_id))
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    if key:
        sessions.pop(key, None)
        session_scopes.pop(key, None)
    return {"ok": True}


@router.get("/api/client/gmail-status")
def gmail_status(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    record = _get_user_token_record(str(user.user_id))
    token = {"access_token": record["access_token"]} if (record and record.get("access_token")) else credential(request)
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    scopes = set(record.get("scopes") or set()) if record else session_scopes.get(key, set())
    return {
        "connected": bool(token),
        "gmail_authorized": bool(token and GMAIL_SCOPE in scopes),
    }


@router.post("/api/client/sync-gmail")
async def sync_gmail_for_client(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    record = _get_user_token_record(str(user.user_id))
    token = {"access_token": record["access_token"]} if (record and record.get("access_token")) else credential(request)
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    scopes = set(record.get("scopes") or set()) if record else session_scopes.get(key, set())
    if not token or GMAIL_SCOPE not in scopes:
        return JSONResponse(
            status_code=403,
            content={
                "detail": "gmail_not_connected",
                "connect_url": "/auth/google?connect=true&gmail=true",
            },
        )
    try:
        res = await asyncio.to_thread(
            sync_gmail_via_access_token,
            token["access_token"],
            client_id=str(user.user_id),
        )
        from src.backend.inbox_controller import broadcast_inbox_batch_outcome

        await broadcast_inbox_batch_outcome(res)
        return res
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", 502)
        raise HTTPException(status_code=502, detail=f"Gmail API error ({code}).") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gmail sync failed: {exc}") from exc

