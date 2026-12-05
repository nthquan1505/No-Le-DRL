"""Direct Google Calendar REST API v3 client using `requests` (zero extra dependencies).

Supports reading all accessible calendars plus creating, updating, and deleting events
using an OAuth2 Bearer access token.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"
DEFAULT_TZ_OFFSET = "+07:00"
DEFAULT_TZ_NAME = "Asia/Ho_Chi_Minh"
ICT_TZ = timezone(timedelta(hours=7))


class GoogleCalendarApiError(RuntimeError):
    """Raised when Google Calendar REST API returns an error or network failure."""

    def __init__(self, message: str, status_code: int = 502, reason: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


def _headers(access_token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _raise_for_google_error(resp: requests.Response, fallback_msg: str) -> None:
    if resp.ok:
        return
    code = resp.status_code
    reason = ""
    api_msg = ""
    try:
        err = resp.json().get("error") or {}
        api_msg = str(err.get("message") or "")
        for item in (err.get("errors") or []) + (err.get("details") or []):
            if isinstance(item, dict) and item.get("reason"):
                reason = str(item["reason"])
                break
    except ValueError:
        pass

    if code == 401:
        msg = "Phiên Google Calendar đã hết hạn. Hãy kết nối lại."
    elif code == 403:
        if reason in ("accessNotConfigured", "SERVICE_DISABLED"):
            msg = "Google Calendar API chưa được bật trong Google Cloud project."
        elif reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            msg = "Token thiếu quyền Calendar. Hãy kết nối lại và cấp quyền đọc/ghi sự kiện."
        elif reason in ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"):
            msg = "Google Calendar đang bị giới hạn lượt gọi. Vui lòng thử lại sau."
        else:
            msg = api_msg or "Không đủ quyền truy cập Google Calendar."
    elif code == 404:
        msg = "Không tìm thấy lịch hoặc sự kiện trên Google Calendar."
    elif code == 429:
        msg = "Google Calendar giới hạn lượt gọi. Vui lòng thử lại sau."
    else:
        msg = api_msg or fallback_msg

    raise GoogleCalendarApiError(msg, status_code=code, reason=reason)


def list_calendars(access_token: str, *, timeout: int = 12) -> List[Dict[str, Any]]:
    """Return all calendars the authenticated user can read or write."""
    calendars: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        params: Dict[str, Any] = {
            "showHidden": "false",
            "fields": "nextPageToken,items(id,summary,primary,accessRole,backgroundColor)",
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            resp = requests.get(
                f"{CALENDAR_API_BASE}/users/me/calendarList",
                headers=_headers(access_token),
                params=params,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise GoogleCalendarApiError("Không thể kết nối tới Google Calendar.", status_code=502) from exc

        _raise_for_google_error(resp, "Không thể đọc danh sách lịch Google.")
        data = resp.json()
        for item in data.get("items") or []:
            role = str(item.get("accessRole") or "")
            if role not in ("owner", "writer", "reader"):
                continue
            calendars.append(
                {
                    "id": str(item["id"]),
                    "summary": str(item.get("summary") or ("Lịch chính" if item.get("primary") else item["id"])),
                    "primary": bool(item.get("primary", False)),
                    "access_role": role,
                    "editable": role in ("owner", "writer"),
                    "color": str(item.get("backgroundColor") or ""),
                }
            )
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    calendars.sort(key=lambda c: (not c["primary"], c["summary"].lower()))
    return calendars


def _fetch_single_calendar_events(
    cal: Dict[str, Any],
    access_token: str,
    *,
    time_min_iso: str,
    time_max_iso: str,
    timeout: int = 10,
) -> List[Dict[str, Any]]:
    cal_id = cal["id"]
    encoded_id = quote(cal_id, safe="")
    out: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    headers = _headers(access_token)
    while True:
        params: Dict[str, Any] = {
            "timeMin": time_min_iso,
            "timeMax": time_max_iso,
            "singleEvents": "true",
            "orderBy": "startTime",
            "showDeleted": "false",
            "fields": (
                "nextPageToken,"
                "items(id,status,summary,description,location,transparency,eventType,"
                "htmlLink,start,end,attendees(self,responseStatus))"
            ),
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            resp = requests.get(
                f"{CALENDAR_API_BASE}/calendars/{encoded_id}/events",
                headers=headers,
                params=params,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise GoogleCalendarApiError("Không thể tải sự kiện từ Google Calendar.", status_code=502) from exc

        if resp.status_code == 404:
            break
        _raise_for_google_error(resp, "Không thể đọc sự kiện từ Google Calendar.")
        data = resp.json()
        for item in data.get("items") or []:
            if item.get("status") == "cancelled":
                continue
            if item.get("eventType") == "workingLocation":
                continue
            if any(
                a.get("self") and a.get("responseStatus") == "declined"
                for a in (item.get("attendees") or [])
            ):
                continue
            start_obj = item.get("start") or {}
            end_obj = item.get("end") or {}
            start_val = start_obj.get("dateTime") or start_obj.get("date")
            end_val = end_obj.get("dateTime") or end_obj.get("date")
            if not start_val or not end_val:
                continue
            all_day = "date" in start_obj and "dateTime" not in start_obj
            out.append(
                {
                    "id": str(item.get("id") or ""),
                    "calendar_id": cal_id,
                    "calendar_summary": cal["summary"],
                    "editable": bool(cal["editable"]),
                    "summary": str(item.get("summary") or "(Không có tiêu đề)"),
                    "description": str(item.get("description") or ""),
                    "location": str(item.get("location") or ""),
                    "start": str(start_val),
                    "end": str(end_val),
                    "all_day": all_day,
                    "transparency": "transparent" if item.get("transparency") == "transparent" else "opaque",
                    "html_link": str(item.get("htmlLink") or ""),
                }
            )
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return out


def list_events_for_range(
    access_token: str,
    *,
    time_min: datetime,
    time_max: datetime,
    timeout: int = 10,
) -> Dict[str, Any]:
    """List calendars and all expanded events within `[time_min, time_max)` in parallel."""
    calendars = list_calendars(access_token, timeout=timeout)
    events: List[Dict[str, Any]] = []
    seen = set()
    time_min_iso = time_min.isoformat()
    time_max_iso = time_max.isoformat()

    if len(calendars) <= 1:
        batches = [
            _fetch_single_calendar_events(
                cal, access_token, time_min_iso=time_min_iso, time_max_iso=time_max_iso, timeout=timeout
            )
            for cal in calendars
        ]
    else:
        batches = []
        max_workers = min(6, len(calendars))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(
                    _fetch_single_calendar_events,
                    cal,
                    access_token,
                    time_min_iso=time_min_iso,
                    time_max_iso=time_max_iso,
                    timeout=timeout,
                )
                for cal in calendars
            ]
            for fut in as_completed(futures):
                batches.append(fut.result())

    for batch in batches:
        for ev in batch:
            dedup_key = (ev["calendar_id"], ev["id"], ev["start"], ev["end"])
            if dedup_key not in seen:
                seen.add(dedup_key)
                events.append(ev)

    events.sort(key=lambda e: (e["start"], e["end"], e["summary"].lower()))
    return {"calendars": calendars, "events": events}


def _normalize_google_event_body(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and translate client event payload into Google Calendar v3 event JSON."""
    summary = " ".join(str(payload.get("summary") or "").split()).strip()
    if not summary:
        raise ValueError("Tiêu đề sự kiện không được để trống.")

    all_day = bool(payload.get("all_day", False))
    start_raw = str(payload.get("start") or "").strip()
    end_raw = str(payload.get("end") or "").strip()
    if not start_raw or not end_raw:
        raise ValueError("Vui lòng chọn thời gian bắt đầu và kết thúc.")

    if all_day:
        start_date = start_raw[:10]
        end_date = end_raw[:10]
        try:
            d_start = datetime.strptime(start_date, "%Y-%m-%d").date()
            d_end = datetime.strptime(end_date, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("Định dạng ngày không hợp lệ (YYYY-MM-DD).") from exc
        if d_end < d_start:
            raise ValueError("Ngày kết thúc phải lớn hơn hoặc bằng ngày bắt đầu.")
        # Google Calendar all-day end date is exclusive
        exclusive_end = (d_end + timedelta(days=1)).isoformat() if d_end == d_start else d_end.isoformat()
        start_obj = {"date": d_start.isoformat()}
        end_obj = {"date": exclusive_end}
    else:
        def _to_rfc3339(raw: str) -> datetime:
            norm = raw.replace("Z", "+00:00")
            if len(norm) == 16 and "T" in norm:
                norm = norm + ":00"
            dt = datetime.fromisoformat(norm)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ICT_TZ)
            return dt

        try:
            dt_start = _to_rfc3339(start_raw)
            dt_end = _to_rfc3339(end_raw)
        except ValueError as exc:
            raise ValueError("Định dạng ngày giờ không hợp lệ.") from exc
        if dt_end <= dt_start:
            raise ValueError("Giờ kết thúc phải sau giờ bắt đầu.")
        start_obj = {"dateTime": dt_start.isoformat(), "timeZone": DEFAULT_TZ_NAME}
        end_obj = {"dateTime": dt_end.isoformat(), "timeZone": DEFAULT_TZ_NAME}

    transparency = "transparent" if str(payload.get("transparency") or "").strip() == "transparent" else "opaque"
    body: Dict[str, Any] = {
        "summary": summary,
        "start": start_obj,
        "end": end_obj,
        "transparency": transparency,
    }
    if "location" in payload:
        body["location"] = str(payload.get("location") or "").strip()
    if "description" in payload:
        body["description"] = str(payload.get("description") or "").strip()
    return body


def _format_single_event(item: Dict[str, Any], calendar_id: str) -> Dict[str, Any]:
    start_obj = item.get("start") or {}
    end_obj = item.get("end") or {}
    all_day = "date" in start_obj and "dateTime" not in start_obj
    return {
        "id": str(item.get("id") or ""),
        "calendar_id": calendar_id,
        "editable": True,
        "summary": str(item.get("summary") or "(Không có tiêu đề)"),
        "description": str(item.get("description") or ""),
        "location": str(item.get("location") or ""),
        "start": str(start_obj.get("dateTime") or start_obj.get("date") or ""),
        "end": str(end_obj.get("dateTime") or end_obj.get("date") or ""),
        "all_day": all_day,
        "transparency": "transparent" if item.get("transparency") == "transparent" else "opaque",
        "html_link": str(item.get("htmlLink") or ""),
    }


def create_calendar_event(
    access_token: str,
    payload: Dict[str, Any],
    *,
    calendar_id: str = "primary",
    timeout: int = 12,
) -> Dict[str, Any]:
    """Create a new event on Google Calendar."""
    body = _normalize_google_event_body(payload)
    encoded_cal = quote(calendar_id or "primary", safe="")
    try:
        resp = requests.post(
            f"{CALENDAR_API_BASE}/calendars/{encoded_cal}/events",
            headers=_headers(access_token),
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GoogleCalendarApiError("Không thể gửi yêu cầu tạo sự kiện lên Google Calendar.", status_code=502) from exc

    _raise_for_google_error(resp, "Không thể tạo sự kiện trên Google Calendar.")
    return _format_single_event(resp.json(), calendar_id or "primary")


def update_calendar_event(
    access_token: str,
    event_id: str,
    payload: Dict[str, Any],
    *,
    calendar_id: str = "primary",
    timeout: int = 12,
) -> Dict[str, Any]:
    """Update an existing Google Calendar event via PATCH."""
    if not event_id:
        raise ValueError("Thiếu event_id.")
    body = _normalize_google_event_body(payload)
    encoded_cal = quote(calendar_id or "primary", safe="")
    encoded_ev = quote(event_id, safe="")
    try:
        resp = requests.patch(
            f"{CALENDAR_API_BASE}/calendars/{encoded_cal}/events/{encoded_ev}",
            headers=_headers(access_token),
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GoogleCalendarApiError("Không thể cập nhật sự kiện trên Google Calendar.", status_code=502) from exc

    _raise_for_google_error(resp, "Không thể cập nhật sự kiện trên Google Calendar.")
    return _format_single_event(resp.json(), calendar_id or "primary")


def delete_calendar_event(
    access_token: str,
    event_id: str,
    *,
    calendar_id: str = "primary",
    timeout: int = 12,
) -> None:
    """Delete an existing Google Calendar event."""
    if not event_id:
        raise ValueError("Thiếu event_id.")
    encoded_cal = quote(calendar_id or "primary", safe="")
    encoded_ev = quote(event_id, safe="")
    try:
        resp = requests.delete(
            f"{CALENDAR_API_BASE}/calendars/{encoded_cal}/events/{encoded_ev}",
            headers=_headers(access_token),
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GoogleCalendarApiError("Không thể xóa sự kiện trên Google Calendar.", status_code=502) from exc

    if resp.status_code == 204 or resp.status_code == 410:
        return
    _raise_for_google_error(resp, "Không thể xóa sự kiện trên Google Calendar.")
