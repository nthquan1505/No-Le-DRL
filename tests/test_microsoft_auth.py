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
    db_file = tmp_path / "test_ms_auth.db"
    DRLDatabaseManager.reset_instance()
    monkeypatch.setenv("DRL_DB_PATH", str(db_file))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "test-ms-client-id")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "test-ms-client-secret")
    monkeypatch.setenv("MICROSOFT_REDIRECT_URI", "http://localhost:8000/auth/microsoft/callback")
    monkeypatch.setenv("MICROSOFT_ALLOWED_DOMAINS", "student.hcmus.edu.vn")
    monkeypatch.setenv("MICROSOFT_TENANT", "common")
    microsoft_web.pending.clear()

    app = FastAPI()
    app.include_router(microsoft_web.router)
    client = TestClient(app)
    yield client

    db = DRLDatabaseManager.get_instance()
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
