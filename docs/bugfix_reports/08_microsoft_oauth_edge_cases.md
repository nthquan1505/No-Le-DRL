# Bugfix 08 — Microsoft OAuth Identity Stability, Domain Fallback, Unique Username & Proxy TLS

## 1. Root Causes
Four edge-case gaps in `src/backend/microsoft_web.py` (`origin/ui-2` merge):
1. **Identity Split on Graph `/me` Failure:** `raw_sub` preferred Graph `me["id"]` over OIDC `id_claims` (`oid`/`sub`) and skipped `.strip().lower()` normalization. On personal Microsoft accounts without `oid`, a transient Graph `/me` timeout fell back to pairwise `sub`, hashing to a different `user_id` and creating a duplicate account.
2. **Single-Claim Email Domain Check:** Only the first non-empty email claim (`me["mail"]` before `me["userPrincipalName"]`) was checked against `MICROSOFT_ALLOWED_DOMAINS`, falsely rejecting accounts whose `mail` held an alias while `userPrincipalName` matched the school domain.
3. **Username Collision Beyond One Retry:** `_pick_unique_ms_username()` checked `candidate` once and returned `f"{candidate} ({suffix})"` without checking whether that suffixed name was also taken, letting `UNIQUE(username)` fail silently. Returning users with `email=None` and a custom username also skipped email backfill.
4. **Reverse-Proxy TLS Scheme:** Behind ngrok/Render/Cloudflare, `request.url.scheme` reports `http`, causing `redirect_uri` mismatch (`AADSTS50011`) when `MICROSOFT_REDIRECT_URI` is unset and marking the OAuth state cookie non-`Secure`.

---

## 2. Cases & Edge Cases Handled
- Prefer normalized `id_claims["oid"] or id_claims["sub"] or me["id"]` (`.strip().lower()`) so Graph `/me` failures still map to the exact same `ms_<sha256>` user.
- Evaluate all email candidates (`mail`, `userPrincipalName`, `id_claims.email`, `preferred_username`, `upn`) against `MICROSOFT_ALLOWED_DOMAINS` and persist the first allowed school email.
- Loop candidate suffixes `f"{candidate} ({suffix}-{i})"` (`i = 2..20`, falling back to `uid`) so `UNIQUE(username)` never collides; backfill empty `user.email` on returning logins even when `username != user_id`.
- Respect `X-Forwarded-Proto: https` in `_is_https_request()` and `_resolve_redirect_uri()`.
- Fixed DB isolation in `tests/test_microsoft_auth.py` (`ms_client` fixture now binds `DRLDatabaseManager.get_instance(db_path=tmp_path / "test_ms_auth.db")` instead of accidentally mutating the workspace `drl_database.db`).

---

## 3. Verification
- `.venv/bin/python3 -m pytest tests/test_microsoft_auth.py -v` (8 passed)
