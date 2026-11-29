"""Session management and authentication model for client users and server administrators."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, Optional

from fastapi import Header, HTTPException, Request, Response

from config import BASE_DIR
from database import User, create_user, get_user_by_id, get_user_by_username

USER_SESSION_COOKIE = "rss_user_session"
ADMIN_SESSION_COOKIE = "rss_admin_session"
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 3600
_SECRET_FILE = BASE_DIR / ".session_secret"
_CACHED_SECRET: Optional[bytes] = None


def _get_session_secret() -> bytes:
    global _CACHED_SECRET
    env_secret = os.environ.get("SESSION_SECRET", "").strip() or os.environ.get("ADMIN_TOKEN", "").strip()
    if env_secret:
        return hashlib.sha256(env_secret.encode("utf-8")).digest()
    if _CACHED_SECRET is not None:
        return _CACHED_SECRET
    try:
        if _SECRET_FILE.is_file():
            raw = _SECRET_FILE.read_text(encoding="utf-8").strip()
            if raw:
                _CACHED_SECRET = raw.encode("utf-8")
                return _CACHED_SECRET
        generated = secrets.token_hex(32)
        _SECRET_FILE.write_text(generated, encoding="utf-8")
        _CACHED_SECRET = generated.encode("utf-8")
        return _CACHED_SECRET
    except Exception:
        _CACHED_SECRET = secrets.token_bytes(32)
        return _CACHED_SECRET


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    if not password:
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_hex(16)
    iterations = 200_000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password or not stored_hash:
        return False
    try:
        algo, iter_str, salt, hex_hash = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iter_str))
        return hmac.compare_digest(dk.hex(), hex_hash)
    except Exception:
        return False


def create_session_token(payload: Dict[str, Any], ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS) -> str:
    data = {**payload, "exp": int(time.time()) + ttl_seconds}
    raw_json = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def set_session_cookie(
    response: Response,
    cookie_name: str,
    token: str,
    ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
) -> None:
    response.set_cookie(
        key=cookie_name,
        value=token,
        max_age=ttl_seconds,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, cookie_name: str) -> None:
    response.delete_cookie(key=cookie_name, path="/")


# --- Domain Session Operations (User & Admin) ---


def register_user_account(username: str, password: str, start_year: int = 2024) -> User:
    """Create a new client user in `webapp.db` with a hashed password."""
    hashed = hash_password(password)
    return create_user(username=username, hashed_password=hashed, start_year=start_year)


def authenticate_user_credentials(username: str, password: str) -> Optional[User]:
    """Validate username & password against `webapp.db`."""
    user = get_user_by_username(username)
    if not user or not user.password or not verify_password(password, user.password):
        return None
    return user


def start_user_session(response: Response, user: User) -> str:
    """Issue a signed user session token and bind it as an HTTP-only cookie."""
    token = create_session_token({"role": "user", "user_id": user.user_id, "username": user.username})
    set_session_cookie(response, USER_SESSION_COOKIE, token)
    return token


def end_user_session(response: Response) -> None:
    """Clear the client user session cookie."""
    clear_session_cookie(response, USER_SESSION_COOKIE)


def is_admin_configured() -> bool:
    return bool(os.environ.get("ADMIN_TOKEN", "").strip())


def verify_admin_token_value(candidate: str) -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected or not candidate:
        return False
    return hmac.compare_digest(candidate.strip().encode("utf-8"), expected.encode("utf-8"))


def start_admin_session(response: Response) -> str:
    """Issue a signed admin session token and bind it as an HTTP-only cookie."""
    token = create_session_token({"role": "admin"})
    set_session_cookie(response, ADMIN_SESSION_COOKIE, token)
    return token


def end_admin_session(response: Response) -> None:
    """Clear the server admin session cookie."""
    clear_session_cookie(response, ADMIN_SESSION_COOKIE)


# --- FastAPI Request Dependencies ---


def get_current_user_optional(request: Request) -> Optional[User]:
    token = request.cookies.get(USER_SESSION_COOKIE)
    data = verify_session_token(token)
    if not data or data.get("role") != "user":
        return None
    user_id = data.get("user_id")
    if not user_id:
        return None
    return get_user_by_id(str(user_id))


def require_current_user(request: Request) -> User:
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required. Please log in.")
    return user


def is_admin_authenticated(request: Request, x_admin_token: str = "") -> bool:
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        return False
    if x_admin_token and hmac.compare_digest(x_admin_token.encode("utf-8"), expected.encode("utf-8")):
        return True
    token = request.cookies.get(ADMIN_SESSION_COOKIE)
    data = verify_session_token(token)
    return bool(data and data.get("role") == "admin")


def require_admin_session(request: Request, x_admin_token: str = Header(default="")) -> None:
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Admin is disabled: ADMIN_TOKEN is not configured on the server.")
    if not is_admin_authenticated(request, x_admin_token=x_admin_token):
        raise HTTPException(status_code=401, detail="Invalid admin session or token.")


def verify_ingest_token_value(candidate: str) -> bool:
    expected = os.environ.get("INGEST_API_KEY", "").strip()
    clean_cand = (candidate or "").strip()
    if not expected or not clean_cand:
        return False
    return hmac.compare_digest(clean_cand.encode("utf-8"), expected.encode("utf-8"))


def require_inbox_caller(
    request: Request,
    x_ingest_token: str = Header(default=""),
    x_admin_token: str = Header(default=""),
) -> Dict[str, Any]:
    """Authenticate an inbox sync caller via user session cookie, X-Ingest-Token, or admin credentials."""
    user = get_current_user_optional(request)
    if user is not None:
        return {
            "role": "user",
            "client_id": str(user.user_id),
            "username": user.username,
        }
    if x_ingest_token and verify_ingest_token_value(x_ingest_token):
        return {"role": "ingest_client", "client_id": None}
    if is_admin_authenticated(request, x_admin_token=x_admin_token):
        return {"role": "admin", "client_id": None}
    raise HTTPException(
        status_code=401,
        detail="Authentication required: provide user session cookie, X-Ingest-Token, or admin credentials.",
    )
