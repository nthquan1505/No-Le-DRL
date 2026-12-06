"""Persistent encrypted storage for per-user Google OAuth tokens in `drl_database.db` / PostgreSQL.

Uses zero-dependency authenticated symmetric encryption (HMAC-SHA256-CTR + Encrypt-then-MAC)
keyed from `TOKEN_ENCRYPTION_KEY` (if configured) or the persistent server `.session_secret`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from typing import Any, Dict, Iterable, Optional, Set, Tuple

from database import get_drl_db, now_iso_utc7
from src.model.session_model import _get_session_secret

_CIPHER_VERSION = "v1:"
_NONCE_LEN = 16
_MAC_LEN = 32


def _derive_keys() -> Tuple[bytes, bytes]:
    """Derive separate 32-byte encryption and MAC keys from env or persistent `.session_secret`."""
    env_key = os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip()
    master = env_key.encode("utf-8") if env_key else _get_session_secret()
    enc_key = hmac.new(master, b"no-le-drl:google-oauth:enc:v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"no-le-drl:google-oauth:mac:v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    """Generate a deterministic HMAC-SHA256 counter-mode keystream."""
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a UTF-8 token string into an authenticated `v1:<b64>` payload."""
    raw = plaintext.encode("utf-8")
    enc_key, mac_key = _derive_keys()
    nonce = secrets.token_bytes(_NONCE_LEN)
    stream = _keystream(enc_key, nonce, len(raw))
    ciphertext = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(mac_key, b"v1:" + nonce + ciphertext, hashlib.sha256).digest()
    encoded = base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")
    return _CIPHER_VERSION + encoded


def decrypt_secret(token_enc: Optional[str]) -> Optional[str]:
    """Decrypt and authenticate a `v1:<b64>` payload; return None if missing or tampered."""
    if not token_enc or not isinstance(token_enc, str):
        return None
    if not token_enc.startswith(_CIPHER_VERSION):
        return None
    try:
        blob = base64.urlsafe_b64decode(token_enc[len(_CIPHER_VERSION):].encode("ascii"))
    except Exception:
        return None
    if len(blob) < _NONCE_LEN + _MAC_LEN:
        return None
    nonce = blob[:_NONCE_LEN]
    ciphertext = blob[_NONCE_LEN:-_MAC_LEN]
    tag = blob[-_MAC_LEN:]
    enc_key, mac_key = _derive_keys()
    expected = hmac.new(mac_key, b"v1:" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        return None
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        return None


def load_google_token(user_id: str, *, db=None) -> Optional[Dict[str, Any]]:
    """Load and decrypt the persisted Google OAuth token record for `user_id`."""
    if not user_id:
        return None
    manager = db or get_drl_db()
    row = manager.fetch_one(
        "SELECT user_id, access_token_enc, refresh_token_enc, expires_at, scopes, updated_at "
        "FROM google_oauth_tokens WHERE user_id = ?;",
        (str(user_id),),
        table="google_oauth_tokens",
    )
    if not row:
        return None
    access = decrypt_secret(row.get("access_token_enc"))
    refresh = decrypt_secret(row.get("refresh_token_enc")) if row.get("refresh_token_enc") else None
    if not access and not refresh:
        return None
    scopes_raw = str(row.get("scopes") or "")
    scopes: Set[str] = {s for s in scopes_raw.split() if s}
    try:
        expires_at = float(row.get("expires_at") or 0.0)
    except (TypeError, ValueError):
        expires_at = 0.0
    return {
        "user_id": str(user_id),
        "access_token": access or "",
        "refresh_token": refresh,
        "expires_at": expires_at,
        "scopes": scopes,
        "updated_at": row.get("updated_at"),
    }


def save_google_token(
    user_id: str,
    *,
    access_token: str,
    expires_at: float,
    refresh_token: Optional[str] = None,
    scopes: Optional[Iterable[str]] = None,
    merge_existing: bool = True,
    db=None,
) -> Dict[str, Any]:
    """Upsert encrypted Google OAuth credentials for `user_id`, preserving prior `refresh_token` if omitted."""
    manager = db or get_drl_db()
    existing = load_google_token(user_id, db=manager) if merge_existing else None

    effective_refresh = refresh_token or (existing.get("refresh_token") if existing else None)
    if scopes is not None:
        granted_set = {s.strip() for s in scopes if s and s.strip()}
        if merge_existing and existing and not granted_set:
            granted_set = set(existing.get("scopes") or set())
    elif existing:
        granted_set = set(existing.get("scopes") or set())
    else:
        granted_set = set()

    record = {
        "user_id": str(user_id),
        "access_token_enc": encrypt_secret(access_token),
        "refresh_token_enc": encrypt_secret(effective_refresh) if effective_refresh else None,
        "expires_at": float(expires_at),
        "scopes": " ".join(sorted(granted_set)),
        "updated_at": now_iso_utc7(),
    }
    manager.insert_record("google_oauth_tokens", record, or_replace=True, raise_on_error=True)
    return {
        "user_id": str(user_id),
        "access_token": access_token,
        "refresh_token": effective_refresh,
        "expires_at": float(expires_at),
        "scopes": granted_set,
        "updated_at": record["updated_at"],
    }


def delete_google_token(user_id: str, *, db=None) -> None:
    """Remove persisted Google OAuth credentials for `user_id`."""
    if not user_id:
        return
    manager = db or get_drl_db()
    manager.delete_records("google_oauth_tokens", {"user_id": str(user_id)}, raise_on_error=False)


def has_google_refresh_token(user_id: str, *, db=None) -> bool:
    """Return True when `user_id` already has a valid persisted `refresh_token`."""
    record = load_google_token(user_id, db=db)
    return bool(record and record.get("refresh_token"))
