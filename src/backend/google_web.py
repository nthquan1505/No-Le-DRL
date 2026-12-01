"""Google Web OAuth for a single backend process. Credentials stay in session memory."""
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
from typing import Dict, Set
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from database import get_user_by_id, get_user_by_username, init_db
from src.extraction.inbox_service import sync_gmail_via_access_token
from src.model.session_model import USER_SESSION_COOKIE, get_current_user_optional, start_user_session
from src.schedule.calendar import CalendarReadError, read_all_calendars
from src.schedule.engine import ScheduleContext
from src.schedule.oauth import load_calendar_service

router = APIRouter()
SCOPES = ("https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.calendarlist.readonly")
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
pending = {}
sessions = {}
session_scopes: Dict[str, Set[str]] = {}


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
    key = request.cookies.get(USER_SESSION_COOKIE)
    entry = sessions.get(key)
    if entry is None:
        return None
    access, expiry, refresh, deadline = entry
    if expiry <= now:
        if not refresh:
            return None
        try:
            client = config()
            result = requests.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "refresh_token", "refresh_token": refresh,
                "client_id": client["client_id"], "client_secret": client["client_secret"],
            }, timeout=12)
            result.raise_for_status()
            data = result.json()
            access = data["access_token"]
            if sessions.get(key) != entry:
                return None
            sessions[key] = (access, time.time() + int(data["expires_in"]),
                             data.get("refresh_token", refresh), deadline)
        except (requests.RequestException, ValueError, KeyError, HTTPException):
            return None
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
def begin(request: Request, connect: bool = False, gmail: bool = False):
    client = config()
    if connect and not get_current_user_optional(request):
        raise HTTPException(401)
    redirect = os.getenv("MODULE4_GOOGLE_REDIRECT_URI") or str(request.url_for("google_callback"))
    state = secrets.token_urlsafe(32)
    for key, entry in list(pending.items()):
        if entry[0] <= time.time():
            pending.pop(key, None)
    pending[state] = (time.time()+600, redirect, request.cookies.get(USER_SESSION_COOKIE) if connect else None)
    requested_scopes = ["openid", "profile", "email", *SCOPES]
    if gmail:
        requested_scopes.append(GMAIL_SCOPE)
    response = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "state": state, "scope": " ".join(requested_scopes),
        "access_type": "offline", "prompt": "consent" if (connect or gmail) else "select_account",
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
    _, redirect, session = entry
    if session and (session != request.cookies.get(USER_SESSION_COOKIE) or not get_current_user_optional(request)):
        raise HTTPException(401)
    client = config()
    try:
        result = requests.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": client["client_id"],
            "client_secret": client["client_secret"], "redirect_uri": redirect}, timeout=12)
        result.raise_for_status()
        data = result.json()
        access = data["access_token"]
        response = RedirectResponse("/client/dashboard", status_code=303)
        if not session:
            identity = requests.get("https://openidconnect.googleapis.com/v1/userinfo",
                                    headers={"Authorization": "Bearer " + access}, timeout=12)
            identity.raise_for_status()
            info = identity.json()
            uid = "google_" + hashlib.sha256(info["sub"].encode()).hexdigest()
            email = (info.get("email") or "").strip() or None
            base_name = (info.get("name") or info.get("given_name") or "").strip()
            if not base_name and email:
                base_name = email.split("@", 1)[0].strip()
            chosen_username = _pick_unique_google_username(base_name, uid)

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
            session = start_user_session(response, user)
        granted = set(data.get("scope", "").split())
        if set(SCOPES).issubset(granted) or GMAIL_SCOPE in granted:
            refresh = data.get("refresh_token")
            sessions[session] = (access, time.time() + int(data["expires_in"]),
                                 refresh, time.time() + 7 * 86400)
            session_scopes[session] = granted
        response.delete_cookie("google_state")
        return response
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise HTTPException(502, "Google authentication failed") from exc

@router.get("/client/timetable", response_class=HTMLResponse)
def timetable(request: Request, day: date | None = None):
    if not get_current_user_optional(request):
        return RedirectResponse("/login", status_code=303)

    tz = timezone(timedelta(hours=7))
    selected = day or datetime.now(tz).date()
    monday = selected - timedelta(days=selected.weekday())
    token = credential(request)
    body = '<p>Chưa kết nối hoặc phiên Google đã hết hạn.</p>'
    status = 200
    if token:
        start = datetime.combine(monday, clock_time.min, tz)
        try:
            with load_calendar_service(token) as service:
                snapshot = read_all_calendars(
                    service, ScheduleContext(), time_min=start, time_max=start + timedelta(days=7)
                )
            days = [[] for _ in range(7)]
            for label, intervals in (("Bận", snapshot.busy_intervals), ("Rảnh", snapshot.flexible_intervals)):
                for item in intervals:
                    first = datetime.fromisoformat(item.start_datetime)
                    last = datetime.fromisoformat(item.end_datetime)
                    first = first.astimezone(tz) if first.tzinfo else first.replace(tzinfo=tz)
                    last = last.astimezone(tz) if last.tzinfo else last.replace(tzinfo=tz)
                    for index, rows in enumerate(days):
                        boundary = start + timedelta(days=index)
                        if first < boundary + timedelta(days=1) and last > boundary:
                            hours = "Cả ngày" if len(item.start_datetime) == 10 else f"{first:%d/%m %H:%M} → {last:%d/%m %H:%M}"
                            rows.append((first, f"<li>{hours} · {escape(item.label)} · {label}</li>"))
            body = "<p>Đã đọc Google Calendar.</p>"
            for index, rows in enumerate(days):
                heading = ("Thứ hai", "Thứ ba", "Thứ tư", "Thứ năm", "Thứ sáu", "Thứ bảy", "Chủ nhật")[index]
                current = monday + timedelta(days=index)
                body += f"<section><h2>{heading} · {current:%d/%m}</h2>"
                body += "<ul>" + "".join(row for _, row in sorted(rows)) + "</ul>" if rows else "<p>Không có lịch.</p>"
                body += "</section>"
        except ImportError:
            body = "<p>Đã kết nối Google, nhưng backend thiếu thư viện. Cài requirements-calendar.txt bằng Python đang chạy backend.</p>"
            status = 503
        except CalendarReadError as error:
            cause = error.__cause__
            code = getattr(getattr(cause, "resp", None), "status", None)
            reason = {
                400: "Google từ chối tham số đọc lịch.",
                401: "Google không còn chấp nhận phiên. Hãy kết nối lại.",
                403: "Kiểm tra Google Calendar API đã bật và quyền đọc lịch đã được cấp.",
                429: "Google giới hạn lượt gọi. Hãy thử lại sau.",
            }.get(code, "Hãy thử tải lại trang.")
            if code == 403:
                try:
                    details = json.loads(getattr(cause, "content", b"{}"))["error"]
                    reasons = {
                        item.get("reason") for item in details.get("errors", []) + details.get("details", [])
                        if isinstance(item, dict)
                    }
                except (ValueError, KeyError, TypeError, AttributeError):
                    reasons = set()
                if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
                    reason = "Google Calendar API chưa bật trong project của OAuth client."
                elif reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
                    reason = "Token thiếu quyền Calendar. Hãy kết nối lại và cấp quyền đọc danh sách lịch và sự kiện."
                elif reasons & {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}:
                    reason = "Google Calendar đã đạt giới hạn lượt gọi. Hãy thử lại sau."
            prefix = f"Google Calendar trả HTTP {code}. " if isinstance(code, int) else "Không tải được lịch Google. "
            body = f"<p>{prefix}{reason}</p>"
            status = 502
        except (OSError, ValueError):
            body = "<p>Đã kết nối Google, nhưng backend gặp lỗi khi đọc lịch.</p>"
            status = 502
    return HTMLResponse(
        '<!doctype html><html lang="vi"><meta charset="utf-8"><title>Thời khóa biểu</title>'
        '<main><a href="/client">Quay lại</a><h1>Thời khóa biểu Google</h1>'
        '<form><label>Ngày <input type="date" name="day" value="' + selected.isoformat() +
        '" required></label> <button>Xem tuần</button></form>' + body +
        '<p><a href="/auth/google?connect=true">Kết nối lại Google Calendar</a></p></main></html>',
        status_code=status, headers={"Cache-Control": "no-store"},
    )


@router.get("/api/client/gmail-status")
def gmail_status(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    token = credential(request)
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    scopes = session_scopes.get(key, set())
    return {
        "connected": bool(token),
        "gmail_authorized": bool(token and GMAIL_SCOPE in scopes),
    }


@router.post("/api/client/sync-gmail")
async def sync_gmail_for_client(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(401, "Authentication required.")
    token = credential(request)
    key = request.cookies.get(USER_SESSION_COOKIE, "")
    scopes = session_scopes.get(key, set())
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

