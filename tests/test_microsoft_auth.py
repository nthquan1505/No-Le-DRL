"""Unit tests for Microsoft / Outlook OAuth 2.0 (PKCE) student login."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import get_user_by_id
from database.drl_db_manager import DRLDatabaseManager
from src.backend import microsoft_web
from src.model.session_model import USER_SESSION_COOKIE


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


@pytest.fixture()
def ms_client(tmp_path, monkeypatch):
    import database.drl_db_manager as mgr_mod

    db_file = tmp_path / "test_ms_auth.db"
    DRLDatabaseManager.reset_instance()
    monkeypatch.setenv("DRL_DB_PATH", str(db_file))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DRL_DATABASE_URL", "")
    monkeypatch.setattr(mgr_mod, "DRL_DB_PATH", db_file)
    monkeypatch.setattr(mgr_mod, "DRL_DATABASE_URL", "")
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "test-ms-client-id")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "test-ms-client-secret")
    monkeypatch.setenv("MICROSOFT_REDIRECT_URI", "http://localhost:8000/auth/microsoft/callback")
    monkeypatch.setenv("MICROSOFT_ALLOWED_DOMAINS", "student.hcmus.edu.vn")
    monkeypatch.setenv("MICROSOFT_TENANT", "common")
    microsoft_web.pending.clear()

    db = DRLDatabaseManager.get_instance(db_path=db_file)
    db.initialize_schema()

    app = FastAPI()
    app.include_router(microsoft_web.router)
    client = TestClient(app)
    yield client

    db.close_connection()
    DRLDatabaseManager.reset_instance()


def test_microsoft_begin_redirects_with_pkce_and_state(ms_client):
    resp = ms_client.get("/auth/microsoft", follow_redirects=False)
    assert resp.status_code == 302
    loc = resp.headers["location"]
    parsed = urlparse(loc)
    assert parsed.netloc == "login.microsoftonline.com"
    assert "/common/oauth2/v2.0/authorize" in parsed.path

    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["test-ms-client-id"]
    assert qs["redirect_uri"] == ["http://localhost:8000/auth/microsoft/callback"]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["code_challenge"][0]
    assert qs["scope"] == ["openid profile email User.Read"]
    assert resp.cookies.get(microsoft_web.MS_STATE_COOKIE) == qs["state"][0]


def test_microsoft_callback_allows_student_domain(ms_client, monkeypatch):
    begin_resp = ms_client.get("/auth/microsoft", follow_redirects=False)
    state = parse_qs(urlparse(begin_resp.headers["location"]).query)["state"][0]

    monkeypatch.setattr(
        microsoft_web.requests,
        "post",
        lambda *args, **kwargs: _FakeResponse({"access_token": "ms-access-123", "id_token": ""}),
    )
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse(
            {
                "id": "oid-student-001",
                "mail": "24120001@student.hcmus.edu.vn",
                "displayName": "Nguyen Van A",
            }
        ),
    )

    cb = ms_client.get(
        f"/auth/microsoft/callback?state={state}&code=auth-code-xyz",
        follow_redirects=False,
    )
    assert cb.status_code == 303
    assert cb.headers["location"] == "/client/dashboard"
    assert cb.cookies.get(USER_SESSION_COOKIE)

    import hashlib

    expected_uid = "ms_" + hashlib.sha256(b"oid-student-001").hexdigest()
    user = get_user_by_id(expected_uid)
    assert user is not None
    assert user.username == "Nguyen Van A"


def test_microsoft_callback_rejects_non_student_domain(ms_client, monkeypatch):
    begin_resp = ms_client.get("/auth/microsoft", follow_redirects=False)
    state = parse_qs(urlparse(begin_resp.headers["location"]).query)["state"][0]

    monkeypatch.setattr(
        microsoft_web.requests,
        "post",
        lambda *args, **kwargs: _FakeResponse({"access_token": "ms-access-456", "id_token": ""}),
    )
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse(
            {
                "id": "oid-personal-999",
                "mail": "random.person@outlook.com",
                "displayName": "Personal User",
            }
        ),
    )

    cb = ms_client.get(
        f"/auth/microsoft/callback?state={state}&code=auth-code-xyz",
        follow_redirects=False,
    )
    assert cb.status_code == 303
    assert cb.headers["location"] == "/login?error=microsoft_domain_forbidden"
    assert not cb.cookies.get(USER_SESSION_COOKIE)


def test_microsoft_callback_invalid_state_and_admin_approval(ms_client):
    bad = ms_client.get("/auth/microsoft/callback?state=wrong&code=abc", follow_redirects=False)
    assert bad.status_code == 303
    assert bad.headers["location"] == "/login?error=microsoft_expired"

    blocked = ms_client.get(
        "/auth/microsoft/callback?error=consent_required&error_description=Need+admin+approval",
        follow_redirects=False,
    )
    assert blocked.status_code == 303
    assert blocked.headers["location"] == "/login?error=microsoft_admin_approval"


def _make_fake_id_token(claims: dict) -> str:
    import base64
    import json

    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


def test_microsoft_prefers_normalized_id_token_sub_over_transient_graph_failure(ms_client, monkeypatch):
    import hashlib

    id_token = _make_fake_id_token(
        {
            "sub": "Pairwise-Sub-XYZ",
            "email": "24120002@student.hcmus.edu.vn",
            "name": "Student B",
        }
    )

    begin1 = ms_client.get("/auth/microsoft", follow_redirects=False)
    state1 = parse_qs(urlparse(begin1.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        microsoft_web.requests,
        "post",
        lambda *args, **kwargs: _FakeResponse({"access_token": "ms-acc-1", "id_token": id_token}),
    )
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse({"id": "graph-different-id", "mail": "24120002@student.hcmus.edu.vn"}),
    )
    cb1 = ms_client.get(f"/auth/microsoft/callback?state={state1}&code=code-1", follow_redirects=False)
    assert cb1.status_code == 303

    begin2 = ms_client.get("/auth/microsoft", follow_redirects=False)
    state2 = parse_qs(urlparse(begin2.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: (_ for _ in ()).throw(microsoft_web.requests.Timeout("Graph transient timeout")),
    )
    cb2 = ms_client.get(f"/auth/microsoft/callback?state={state2}&code=code-2", follow_redirects=False)
    assert cb2.status_code == 303

    expected_uid = "ms_" + hashlib.sha256(b"pairwise-sub-xyz").hexdigest()
    user = get_user_by_id(expected_uid)
    assert user is not None
    assert user.email == "24120002@student.hcmus.edu.vn"


def test_microsoft_domain_check_falls_back_to_upn_and_backfills_email(ms_client, monkeypatch):
    import hashlib

    uid = "ms_" + hashlib.sha256(b"oid-alias-case").hexdigest()
    db = DRLDatabaseManager.get_instance()
    db.insert_record(
        "users",
        {"user_id": uid, "username": "Alias Student", "password": "oauth-only", "start_year": 2024},
        raise_on_error=True,
    )

    begin = ms_client.get("/auth/microsoft", follow_redirects=False)
    state = parse_qs(urlparse(begin.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        microsoft_web.requests,
        "post",
        lambda *args, **kwargs: _FakeResponse({"access_token": "ms-acc-2", "id_token": ""}),
    )
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse(
            {
                "id": "OID-Alias-Case",
                "mail": "personal.alias@gmail.com",
                "userPrincipalName": "24120099@student.hcmus.edu.vn",
                "displayName": "Alias Student",
            }
        ),
    )

    cb = ms_client.get(f"/auth/microsoft/callback?state={state}&code=code-upn", follow_redirects=False)
    assert cb.status_code == 303
    assert cb.headers["location"] == "/client/dashboard"
    updated = get_user_by_id(uid)
    assert updated is not None
    assert updated.email == "24120099@student.hcmus.edu.vn"


def test_microsoft_username_collision_disambiguates_multiple_times(ms_client, monkeypatch):
    import hashlib

    target_raw_id = "oid-unique-check"
    target_uid = "ms_" + hashlib.sha256(target_raw_id.encode("utf-8")).hexdigest()
    suffix = target_uid.replace("ms_", "")[:6]
    db = DRLDatabaseManager.get_instance()
    db.insert_record(
        "users",
        {"user_id": "other_1", "username": "Nguyen Van B", "password": "x"},
        raise_on_error=True,
    )
    db.insert_record(
        "users",
        {"user_id": "other_2", "username": f"Nguyen Van B ({suffix})", "password": "x"},
        raise_on_error=True,
    )

    begin = ms_client.get("/auth/microsoft", follow_redirects=False)
    state = parse_qs(urlparse(begin.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        microsoft_web.requests,
        "post",
        lambda *args, **kwargs: _FakeResponse({"access_token": "ms-acc-3", "id_token": ""}),
    )
    monkeypatch.setattr(
        microsoft_web.requests,
        "get",
        lambda *args, **kwargs: _FakeResponse(
            {
                "id": target_raw_id,
                "mail": "24120111@student.hcmus.edu.vn",
                "displayName": "Nguyen Van B",
            }
        ),
    )

    cb = ms_client.get(f"/auth/microsoft/callback?state={state}&code=code-dup", follow_redirects=False)
    assert cb.status_code == 303
    created = get_user_by_id(target_uid)
    assert created is not None
    assert created.username == f"Nguyen Van B ({suffix}-2)"


def test_microsoft_proxy_https_upgrades_redirect_and_cookie(ms_client, monkeypatch):
    monkeypatch.delenv("MICROSOFT_REDIRECT_URI", raising=False)
    resp = ms_client.get(
        "/auth/microsoft",
        headers={"X-Forwarded-Proto": "https"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    qs = parse_qs(urlparse(resp.headers["location"]).query)
    assert qs["redirect_uri"][0].startswith("https://")
    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "secure" in set_cookie
