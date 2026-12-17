"""HTTP auth endpoints and enforcement dependencies (Phase 1D.6)."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import (
    get_current_user,
    require_csrf_user,
)
from app.database import get_db
from app.models import AuditEvent, UserSession
from tests.auth_helpers import PASSWORD_A, make_user

ORIGIN = "http://localhost:3000"
JSON_ORIGIN = {"Origin": ORIGIN}
COOKIE = "civiclens_session"


@pytest.fixture
def client(anon_client):
    """These tests drive login themselves, so start unauthenticated."""
    return anon_client


@pytest.fixture
def alice(db_session):
    return make_user(db_session, "alice@example.test")


def _login(client, email="alice@example.test", password=PASSWORD_A, headers=None):
    return client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers=headers if headers is not None else JSON_ORIGIN,
    )


# --- login -----------------------------------------------------------------


def test_login_sets_hardened_cookie_and_returns_csrf(client, alice):
    response = _login(client)

    assert response.status_code == 200
    body = response.json()
    assert body["user"] == {"id": alice.id, "email": "alice@example.test"}
    assert body["csrf_token"]
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE}=")
    lowered = set_cookie.lower()
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "path=/" in lowered
    assert "max-age=" in lowered
    assert "domain=" not in lowered
    assert "secure" not in lowered  # dev/test default; production enforces Secure
    assert response.headers["cache-control"] == "no-store"
    # The session token is never in the JSON body.
    token = client.cookies.get(COOKIE)
    assert token and token not in response.text


def test_invalid_credentials_have_distinct_code(client, alice):
    for email, password in [
        ("alice@example.test", "wrong password value"),
        ("nobody@example.test", PASSWORD_A),
    ]:
        response = _login(client, email=email, password=password)
        assert response.status_code == 401
        assert response.json()["detail"] == {
            "code": "invalid_credentials",
            "message": "Invalid email or password",
        }
        assert "set-cookie" not in response.headers


def test_login_requires_allowed_origin(client, alice):
    assert _login(client, headers={}).status_code == 403
    response = _login(client, headers={"Origin": "http://localhost:3001"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "origin_not_allowed"
    response = _login(client, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_wildcard_cors_entry_is_never_trusted(client, alice, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("CORS_ORIGINS", "*")
    get_settings.cache_clear()
    try:
        assert _login(client, headers={"Origin": "https://evil.example"}).status_code == 403
    finally:
        get_settings.cache_clear()


def test_login_requires_json_content_type(client, alice):
    response = client.post(
        "/api/auth/login",
        data={"email": "alice@example.test", "password": PASSWORD_A},
        headers=JSON_ORIGIN,
    )
    assert response.status_code == 415
    assert response.json()["detail"]["code"] == "json_required"


def test_login_rejects_unknown_fields_and_oversized_input(client, alice):
    response = client.post(
        "/api/auth/login",
        json={"email": "alice@example.test", "password": PASSWORD_A, "admin": True},
        headers=JSON_ORIGIN,
    )
    assert response.status_code == 422
    response = _login(client, password="x" * 2000)
    assert response.status_code == 422


def test_login_throttle_returns_429_with_retry_after(client, alice):
    for _ in range(5):
        assert _login(client, password="wrong password value").status_code == 401
    response = _login(client)  # correct password while locked
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "login_throttled"
    assert int(response.headers["retry-after"]) > 0


def test_login_replaces_presented_session(client, alice, db_session):
    _login(client)
    first = client.cookies.get(COOKIE)
    _login(client)
    second = client.cookies.get(COOKIE)

    assert first != second
    db_session.expire_all()
    reasons = sorted(
        (row.revoke_reason or "") for row in db_session.query(UserSession).all()
    )
    assert reasons == ["", "superseded"]


# --- session ---------------------------------------------------------------


def test_session_endpoint(client, alice):
    assert client.get("/api/auth/session").status_code == 401
    login = _login(client).json()
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    assert response.json() == login
    assert response.headers["cache-control"] == "no-store"


def test_session_401_has_distinct_code_and_clears_dead_cookie(client, alice):
    client.cookies.set(COOKIE, "forged-or-expired-token")
    response = client.get("/api/auth/session")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "session_required"
    assert f'{COOKIE}=""' in response.headers.get("set-cookie", "") or "max-age=0" in (
        response.headers.get("set-cookie", "").lower()
    )


def test_session_rejected_after_user_deactivated(client, alice, db_session):
    _login(client)
    db_session.expire_all()
    from app.models import User

    user = db_session.get(User, alice.id)
    user.is_active = False
    db_session.commit()
    assert client.get("/api/auth/session").status_code == 401


# --- logout ----------------------------------------------------------------


def test_logout_requires_csrf_and_revokes(client, alice, db_session):
    csrf = _login(client).json()["csrf_token"]
    token = client.cookies.get(COOKIE)

    missing = client.post("/api/auth/logout", headers=JSON_ORIGIN)
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "csrf_invalid"
    wrong = client.post("/api/auth/logout", headers={**JSON_ORIGIN, "X-CSRF-Token": "nope"})
    assert wrong.status_code == 403
    assert client.get("/api/auth/session").status_code == 200

    ok = client.post("/api/auth/logout", headers={**JSON_ORIGIN, "X-CSRF-Token": csrf})
    assert ok.status_code == 204
    assert "max-age=0" in ok.headers["set-cookie"].lower() or f'{COOKIE}=""' in ok.headers[
        "set-cookie"
    ]

    # Replaying the old cookie fails.
    client.cookies.set(COOKIE, token)
    assert client.get("/api/auth/session").status_code == 401
    db_session.expire_all()
    assert db_session.query(AuditEvent).filter_by(action="auth.logout").count() == 1


def test_logout_requires_origin(client, alice):
    csrf = _login(client).json()["csrf_token"]
    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "origin_not_allowed"


def test_logout_with_invalid_session_is_204_and_clears_cookie(client):
    client.cookies.set(COOKIE, "dead-token")
    response = client.post("/api/auth/logout", headers=JSON_ORIGIN)
    assert response.status_code == 204
    assert COOKIE in response.headers.get("set-cookie", "")


def test_another_sessions_csrf_token_is_rejected(client, db_session):
    make_user(db_session, "alice@example.test")
    make_user(db_session, "bob@example.test", password="correct horse battery B")
    with TestClient(client.app) as other:
        bob_csrf = other.post(
            "/api/auth/login",
            json={"email": "bob@example.test", "password": "correct horse battery B"},
            headers=JSON_ORIGIN,
        ).json()["csrf_token"]
    _login(client)
    response = client.post(
        "/api/auth/logout", headers={**JSON_ORIGIN, "X-CSRF-Token": bob_csrf}
    )
    assert response.status_code == 403


# --- reusable dependencies (applied to document routes in the next step) ----


@pytest.fixture
def probe_client(client):
    """Mount throwaway routes that use the real dependencies on a mini app."""
    probe = FastAPI()

    @probe.get("/probe/read")
    def read(user=Depends(get_current_user)):
        return {"user_id": user.id}

    @probe.post("/probe/write")
    def write(user=Depends(require_csrf_user)):
        return {"user_id": user.id}

    probe.dependency_overrides[get_db] = client.app.dependency_overrides[get_db]
    with TestClient(probe) as test_client:
        yield test_client


def _probe_login(probe_client, client):
    response = _login(client)
    probe_client.cookies.set(COOKIE, client.cookies.get(COOKIE))
    return response.json()["csrf_token"]


def test_get_current_user_dependency(probe_client, client, alice):
    response = probe_client.get("/probe/read")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "session_required"
    _probe_login(probe_client, client)
    assert probe_client.get("/probe/read").json() == {"user_id": alice.id}


def test_require_csrf_dependency_order(probe_client, client, alice):
    # No session: 401 before any CSRF/Origin detail is revealed.
    assert probe_client.post("/probe/write", headers=JSON_ORIGIN).status_code == 401
    csrf = _probe_login(probe_client, client)
    assert probe_client.post("/probe/write", headers=JSON_ORIGIN).status_code == 403
    assert (
        probe_client.post("/probe/write", headers={"X-CSRF-Token": csrf}).status_code == 403
    )
    ok = probe_client.post("/probe/write", headers={**JSON_ORIGIN, "X-CSRF-Token": csrf})
    assert ok.status_code == 200 and ok.json() == {"user_id": alice.id}


def test_trusted_proxy_header_only_when_enabled():
    from types import SimpleNamespace

    from app.auth.dependencies import client_ip
    from tests.auth_helpers import make_settings

    request = SimpleNamespace(
        headers={"x-forwarded-for": "1.1.1.1, 10.0.0.9"},
        client=SimpleNamespace(host="172.16.0.2"),
    )
    assert client_ip(request, make_settings()) == "172.16.0.2"
    assert client_ip(request, make_settings(trust_proxy_headers=True)) == "10.0.0.9"


def test_production_cookie_settings_emit_host_prefixed_secure_cookie(client, alice, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("SESSION_COOKIE_NAME", "__Host-civiclens_session")
    get_settings.cache_clear()
    try:
        response = _login(client)
        assert response.status_code == 200
        set_cookie = response.headers["set-cookie"]
        assert set_cookie.startswith("__Host-civiclens_session=")
        lowered = set_cookie.lower()
        assert "secure" in lowered and "httponly" in lowered
        assert "path=/" in lowered and "domain=" not in lowered
    finally:
        get_settings.cache_clear()
