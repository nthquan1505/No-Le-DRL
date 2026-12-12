"""Microsoft / Outlook OAuth 2.0 (Authorization Code + PKCE) login endpoints.

Designed for university student accounts (`@student.*` / Microsoft 365 Education)
with minimal OIDC scopes (`openid profile email User.Read`) so school tenants
do not block login with "Need admin approval", plus optional domain allow-list
via `MICROSOFT_ALLOWED_DOMAINS`.

Inbox syncing remains handled separately by `outlook_web.py`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from typing import Any, Dict, Optional, Set, Tuple
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from database import get_user_by_id, get_user_by_username, init_db
from src.model.session_model import (
    is_admin_user,
    start_admin_session,
    start_user_session,
)
from src.progress_tracking import check_user_progress

logger = logging.getLogger(__name__)
router = APIRouter(tags=["microsoft-auth"])

MS_SCOPES = ("openid", "profile", "email", "User.Read")
MS_STATE_COOKIE = "microsoft_state"

# state -> (expires_at, redirect_uri, code_verifier)
pending: Dict[str, Tuple[float, str, str]] = {}


def _get_ms_config() -> Optional[Dict[str, str]]:
    client_id = (os.getenv("MICROSOFT_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("MICROSOFT_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        return None
    tenant = (os.getenv("MICROSOFT_TENANT") or "common").strip() or "common"
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "tenant": tenant,
    }


def _get_allowed_domains() -> Set[str]:
    raw = os.getenv("MICROSOFT_ALLOWED_DOMAINS", "")
    domains: Set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip().lower().lstrip("@")
        if cleaned:
            domains.add(cleaned)
    return domains


def _is_email_domain_allowed(email: str, allowed_domains: Set[str]) -> bool:
    if not allowed_domains:
        return True
    if not email or "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    return domain in allowed_domains


def _decode_jwt_payload(token: str) -> Dict[str, Any]:
    """Decode the payload segment of a Microsoft id_token (already received directly over TLS)."""
    if not token or token.count(".") < 2:
        return {}
    try:
        payload_b64 = token.split(".")[1]
        padding = "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(decoded.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _make_pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _pick_unique_ms_username(base_name: str, uid: str) -> str:
    candidate = " ".join((base_name or "").split()).strip()
    if not candidate:
        return uid
    existing = get_user_by_username(candidate)
    if existing is None or existing.user_id == uid:
        return candidate
    suffix = uid.replace("ms_", "")[:6]
    return f"{candidate} ({suffix})"


def _login_error_redirect(code: str) -> RedirectResponse:
    resp = RedirectResponse(f"/login?error={code}", status_code=303)
    resp.delete_cookie(MS_STATE_COOKIE)
    return resp


@router.get("/auth/microsoft")
def microsoft_begin(request: Request):
    cfg = _get_ms_config()
    if not cfg:
        return _login_error_redirect("microsoft_not_configured")

    redirect_uri = (
        (os.getenv("MICROSOFT_REDIRECT_URI") or "").strip()
        or str(request.url_for("microsoft_callback"))
    )

    now = time.time()
    for key, entry in list(pending.items()):
        if entry[0] <= now:
            pending.pop(key, None)

    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = _make_pkce_pair()
    pending[state] = (now + 600, redirect_uri, code_verifier)

    auth_url = (
        f"https://login.microsoftonline.com/{cfg['tenant']}/oauth2/v2.0/authorize?"
        + urlencode(
            {
                "client_id": cfg["client_id"],
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "response_mode": "query",
                "scope": " ".join(MS_SCOPES),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "prompt": "select_account",
            }
        )
    )
    response = RedirectResponse(auth_url, status_code=302)
    response.set_cookie(
        MS_STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return response


@router.get("/auth/microsoft/callback")
def microsoft_callback(
    request: Request,
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
):
    if error:
        desc_lower = f"{error} {error_description}".lower()
        logger.warning("Microsoft OAuth callback error=%s desc=%s", error, error_description)
        if "admin" in desc_lower or "consent" in desc_lower or "aadsts65001" in desc_lower:
            return _login_error_redirect("microsoft_admin_approval")
        return _login_error_redirect("microsoft_cancelled")

    if not state or state != request.cookies.get(MS_STATE_COOKIE):
        return _login_error_redirect("microsoft_expired")

    entry = pending.pop(state, None)
    if not entry or entry[0] <= time.time() or not code:
        return _login_error_redirect("microsoft_expired")

    _, redirect_uri, code_verifier = entry
    cfg = _get_ms_config()
    if not cfg:
        return _login_error_redirect("microsoft_not_configured")

    token_url = f"https://login.microsoftonline.com/{cfg['tenant']}/oauth2/v2.0/token"
    try:
        token_resp = requests.post(
            token_url,
            data={
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
                "scope": " ".join(MS_SCOPES),
            },
            timeout=12,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Microsoft OAuth token exchange failed: %s", exc)
        return _login_error_redirect("microsoft_failed")

    access_token = token_data.get("access_token") or ""
    id_claims = _decode_jwt_payload(token_data.get("id_token") or "")

    me: Dict[str, Any] = {}
    if access_token:
        try:
            me_resp = requests.get(
                "https://graph.microsoft.com/v1.0/me",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=12,
            )
            if me_resp.ok:
                parsed = me_resp.json()
                if isinstance(parsed, dict):
                    me = parsed
        except (requests.RequestException, ValueError) as exc:
            logger.info("Microsoft Graph /me fallback to id_token claims: %s", exc)

    raw_sub = me.get("id") or id_claims.get("oid") or id_claims.get("sub")
    if not raw_sub:
        return _login_error_redirect("microsoft_failed")

    email = (
        me.get("mail")
        or me.get("userPrincipalName")
        or id_claims.get("email")
        or id_claims.get("preferred_username")
        or id_claims.get("upn")
        or ""
    ).strip().lower()

    allowed_domains = _get_allowed_domains()
    if not _is_email_domain_allowed(email, allowed_domains):
        logger.info("Microsoft login rejected by domain policy: email=%s", email)
        return _login_error_redirect("microsoft_domain_forbidden")

    uid = "ms_" + hashlib.sha256(str(raw_sub).encode("utf-8")).hexdigest()
    display_name = (
        me.get("displayName")
        or id_claims.get("name")
        or (email.split("@", 1)[0] if email else "")
    ).strip()
    chosen_username = _pick_unique_ms_username(display_name, uid)

    user = get_user_by_id(uid)
    db = init_db()
    if not user:
        record: Dict[str, Any] = {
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
        updates: Dict[str, Any] = {"username": chosen_username}
        if email and not getattr(user, "email", None):
            updates["email"] = email
        db.update_records("users", updates, {"user_id": uid}, raise_on_error=False)
        user = get_user_by_id(uid)

    if not user:
        return _login_error_redirect("microsoft_failed")

    response = RedirectResponse("/client/dashboard", status_code=303)
    start_user_session(response, user)
    if is_admin_user(user):
        start_admin_session(response, user_id=user.user_id)
    try:
        check_user_progress(user.user_id)
    except Exception as exc:
        logger.warning("PRG check_user_progress failed on Microsoft login for user_id=%s: %s", user.user_id, exc)

    response.delete_cookie(MS_STATE_COOKIE)
    return response
