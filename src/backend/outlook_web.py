"""Outlook Web Device-Code OAuth & sync endpoints for `/client`.

Uses standard RFC 8628 Microsoft identity v2.0 Device Authorization Grant via HTTP
requests (no Azure SPA redirect URI or `msal` package required); tokens stay
strictly in per-session server memory just like `google_web.py`.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, Optional, Tuple

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from src.extraction.inbox_service import sync_outlook_via_access_token
from src.model.session_model import USER_SESSION_COOKIE, get_current_user_optional

router = APIRouter(tags=["outlook-web"])

OUTLOOK_CLIENT_ID = os.getenv("OUTLOOK_CLIENT_ID", "9e5f94bc-e8a4-4e73-b8be-63364c29d753")
OUTLOOK_TENANT = os.getenv("OUTLOOK_TENANT", "common")
OUTLOOK_DEVICE_CODE_URL = f"https://login.microsoftonline.com/{OUTLOOK_TENANT}/oauth2/v2.0/devicecode"
OUTLOOK_TOKEN_URL = f"https://login.microsoftonline.com/{OUTLOOK_TENANT}/oauth2/v2.0/token"
OUTLOOK_SCOPE = "https://graph.microsoft.com/Mail.Read offline_access"

# session_cookie -> pending RFC 8628 flow state
pending_flows: Dict[str, Dict[str, Any]] = {}
# session_cookie -> (access_token, expires_at, refresh_token, session_deadline)
outlook_sessions: Dict[str, Tuple[str, float, Optional[str], float]] = {}


def _prune_expired(now: float) -> None:
    for key, flow in list(pending_flows.items()):
        if float(flow.get("expires_at", 0)) <= now:
            pending_flows.pop(key, None)
    for key, (_, _, _, deadline) in list(outlook_sessions.items()):
        if deadline <= now:
            outlook_sessions.pop(key, None)


def get_outlook_credential(request: Request) -> Optional[Dict[str, str]]:
    now = time.time()
    _prune_expired(now)
    key = request.cookies.get(USER_SESSION_COOKIE)
    if not key:
        return None
    entry = outlook_sessions.get(key)
    if entry is None:
        return None
    access, expiry, refresh, deadline = entry
    if expiry <= now + 30:
        if not refresh:
            outlook_sessions.pop(key, None)
            return None
        try:
            resp = requests.post(
                OUTLOOK_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": OUTLOOK_CLIENT_ID,
                    "refresh_token": refresh,
                    "scope": OUTLOOK_SCOPE,
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
            access = data["access_token"]
            outlook_sessions[key] = (
                access,
                now + int(data.get("expires_in", 3600)),
                data.get("refresh_token", refresh),
                deadline,
            )
        except Exception:
            return None
    return {"access_token": access}


@router.get("/api/client/outlook-status")
def api_outlook_status(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return {"connected": bool(get_outlook_credential(request))}


@router.post("/api/client/outlook/device-start")
def api_outlook_device_start(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    cookie_key = request.cookies.get(USER_SESSION_COOKIE, "")
    if not cookie_key:
        raise HTTPException(status_code=401, detail="Session cookie required.")

    now = time.time()
    _prune_expired(now)

    try:
        resp = requests.post(
            OUTLOOK_DEVICE_CODE_URL,
            data={
                "client_id": OUTLOOK_CLIENT_ID,
                "scope": OUTLOOK_SCOPE,
            },
            timeout=15,
        )
        data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to contact Microsoft login: {exc}") from exc

    if resp.status_code != 200 or "device_code" not in data or "user_code" not in data:
        err = data.get("error_description") or data.get("error") or f"HTTP {resp.status_code}"
        raise HTTPException(status_code=502, detail=f"Outlook device flow failed: {err}")

    expires_in = int(data.get("expires_in", 900))
    interval = max(2, int(data.get("interval", 5)))
    verification_uri = str(data.get("verification_uri") or "https://microsoft.com/devicelogin")

    pending_flows[cookie_key] = {
        "device_code": data["device_code"],
        "user_code": data["user_code"],
        "verification_uri": verification_uri,
        "expires_at": now + expires_in,
        "interval": interval,
    }
    return {
        "user_code": data["user_code"],
        "verification_uri": verification_uri,
        "expires_in": expires_in,
        "interval": interval,
        "message": str(data.get("message") or ""),
    }


@router.post("/api/client/outlook/device-poll")
def api_outlook_device_poll(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    cookie_key = request.cookies.get(USER_SESSION_COOKIE, "")
    now = time.time()
    _prune_expired(now)

    if get_outlook_credential(request):
        return {"status": "connected"}

    flow = pending_flows.get(cookie_key)
    if not flow:
        return {"status": "no_pending_flow"}

    try:
        resp = requests.post(
            OUTLOOK_TOKEN_URL,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": OUTLOOK_CLIENT_ID,
                "device_code": flow["device_code"],
            },
            timeout=15,
        )
        data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Microsoft token poll failed: {exc}") from exc

    if resp.status_code == 200 and "access_token" in data:
        outlook_sessions[cookie_key] = (
            data["access_token"],
            now + int(data.get("expires_in", 3600)),
            data.get("refresh_token"),
            now + 7 * 86400,
        )
        pending_flows.pop(cookie_key, None)
        return {"status": "connected"}

    err = str(data.get("error") or "unknown_error")
    if err in ("authorization_pending", "slow_down"):
        return {"status": "pending"}

    pending_flows.pop(cookie_key, None)
    return {
        "status": err,
        "detail": str(data.get("error_description") or err),
    }


@router.post("/api/client/sync-outlook")
async def api_sync_outlook_for_client(request: Request):
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = get_outlook_credential(request)
    if not token:
        return JSONResponse(
            status_code=403,
            content={"detail": "outlook_not_connected"},
        )

    try:
        res = await asyncio.to_thread(
            sync_outlook_via_access_token,
            token["access_token"],
            client_id=str(user.user_id),
        )
        from src.backend.inbox_controller import broadcast_inbox_batch_outcome

        await broadcast_inbox_batch_outcome(res)
        return res
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", 502)
        if code == 401:
            key = request.cookies.get(USER_SESSION_COOKIE, "")
            outlook_sessions.pop(key, None)
            return JSONResponse(
                status_code=403,
                content={"detail": "outlook_not_connected"},
            )
        raise HTTPException(status_code=502, detail=f"Microsoft Graph API error ({code}).") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Outlook sync failed: {exc}") from exc
