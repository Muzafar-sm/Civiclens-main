"""Same-origin deployment under a path prefix, as vercel.json declares (Phase 1D.6).

vercel.json mounts the backend at ``/_/backend`` on the frontend's domain via
``experimentalServices``. Vercel documents that this model mounts the backend
at the prefix (the app's own routes stay unprefixed). This test reproduces
that with a Starlette ``Mount`` on an https origin and production cookie
settings, then drives login, session, CSRF and Origin through the prefix.

Not covered here: a real Vercel deployment, and the newer ``services`` model,
which passes the prefix through un-stripped (the app would then 404).
"""

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount

from main import app as fastapi_app
from tests.auth_helpers import make_user

SITE = "https://civiclens.example"
PREFIX = "/_/backend"
COOKIE = "__Host-civiclens_session"
PASSWORD = "prefix deploy password"


@pytest.fixture
def site(client_factory, monkeypatch, db_session):
    from app.core.config import get_settings

    monkeypatch.setenv("CORS_ORIGINS", SITE)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("SESSION_COOKIE_NAME", COOKIE)
    get_settings.cache_clear()
    make_user(db_session, "site@example.test", PASSWORD)
    outer = Starlette(routes=[Mount(PREFIX, app=fastapi_app)])
    with TestClient(outer, base_url=SITE) as c:
        yield c
    get_settings.cache_clear()


def _login(c, origin=SITE):
    return c.post(
        f"{PREFIX}/api/auth/login",
        json={"email": "site@example.test", "password": PASSWORD},
        headers={"Origin": origin},
    )


def test_login_session_and_csrf_through_prefix(site):
    login = _login(site)
    assert login.status_code == 200, login.text
    set_cookie = login.headers["set-cookie"]
    assert set_cookie.startswith(f"{COOKIE}=")
    lowered = set_cookie.lower()
    # Path=/ (required by __Host-) covers both /_/backend/* and the frontend.
    assert "path=/;" in lowered or lowered.endswith("path=/")
    assert "secure" in lowered and "httponly" in lowered and "samesite=strict" in lowered
    assert "domain=" not in lowered
    csrf = login.json()["csrf_token"]

    # The Secure cookie is replayed by the https client on prefixed paths.
    assert site.get(f"{PREFIX}/api/auth/session").status_code == 200
    assert site.get(f"{PREFIX}/api/documents").json() == []

    files = {"file": ("m.txt", b"prefix deployment text", "text/plain")}
    no_csrf = site.post(f"{PREFIX}/api/documents/upload", files=files,
                        headers={"Origin": SITE})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["detail"]["code"] == "csrf_invalid"

    ok = site.post(f"{PREFIX}/api/documents/upload", files=files,
                   headers={"Origin": SITE, "X-CSRF-Token": csrf})
    assert ok.status_code == 201, ok.text

    out = site.post(f"{PREFIX}/api/auth/logout",
                    headers={"Origin": SITE, "X-CSRF-Token": csrf})
    assert out.status_code == 204
    assert site.get(f"{PREFIX}/api/documents").status_code == 401


def test_origin_validation_through_prefix(site):
    assert _login(site, origin="https://evil.example").status_code == 403
    assert _login(site, origin="http://civiclens.example").status_code == 403  # scheme matters
    csrf = _login(site).json()["csrf_token"]
    response = site.post(
        f"{PREFIX}/api/documents/upload",
        files={"file": ("m.txt", b"x", "text/plain")},
        headers={"Origin": "https://preview-abc.civiclens.example", "X-CSRF-Token": csrf},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "origin_not_allowed"


def test_unprefixed_backend_paths_do_not_exist_on_the_site(site):
    assert site.get("/api/documents").status_code == 404
