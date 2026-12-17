"""CORS middleware behaviour and production docs gating (Phase 1D.6 Stage 3)."""

import os
import subprocess
import sys
from pathlib import Path

ALLOWED = "http://localhost:3000"


def _preflight(client, origin, method="POST", headers="content-type,x-csrf-token"):
    return client.options(
        "/api/documents/upload",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": headers,
        },
    )


def test_preflight_allows_configured_origin_with_credentials(anon_client):
    response = _preflight(anon_client, ALLOWED)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert response.headers["access-control-allow-credentials"] == "true"
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "x-csrf-token" in allowed_headers
    assert "*" not in response.headers["access-control-allow-methods"]


def test_preflight_rejects_other_origins(anon_client):
    for origin in ("https://evil.example", "http://localhost:3001", "http://127.0.0.1:3000"):
        response = _preflight(anon_client, origin)
        assert response.status_code == 400
        assert "access-control-allow-origin" not in response.headers


def test_preflight_rejects_unlisted_method_and_header(anon_client):
    assert _preflight(anon_client, ALLOWED, method="PUT").status_code == 400
    assert _preflight(anon_client, ALLOWED, headers="x-api-key").status_code == 400


def test_simple_response_never_reflects_foreign_origin(anon_client):
    response = anon_client.get(
        "/health", headers={"Origin": "https://evil.example", "Cookie": "civiclens_session=x"}
    )
    assert "access-control-allow-origin" not in response.headers
    ok = anon_client.get("/health", headers={"Origin": ALLOWED})
    assert ok.headers["access-control-allow-origin"] == ALLOWED


def _route_status(environment_overrides: dict) -> dict:
    """Import main in a fresh interpreter with the given environment."""
    backend = Path(__file__).resolve().parents[1]
    code = (
        "import sys, unittest.mock as m\n"
        "sys.modules['torch'] = m.MagicMock(); sys.modules['transformers'] = m.MagicMock()\n"
        "from fastapi.testclient import TestClient\n"
        "import main\n"
        "c = TestClient(main.app)\n"
        "print(c.get('/docs').status_code, c.get('/openapi.json').status_code,"
        " c.get('/redoc').status_code, c.get('/health').status_code)\n"
    )
    env = {**os.environ, **environment_overrides}
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=str(backend), env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    docs, openapi, redoc, health = out.stdout.strip().splitlines()[-1].split()
    return {"docs": docs, "openapi": openapi, "redoc": redoc, "health": health}


def test_docs_disabled_in_production():
    status = _route_status(
        {
            "ENVIRONMENT": "production",
            "SESSION_COOKIE_SECURE": "true",
            "CORS_ORIGINS": "https://app.example.test",
        }
    )
    assert status == {"docs": "404", "openapi": "404", "redoc": "404", "health": "200"}


def test_docs_available_in_development():
    status = _route_status({"ENVIRONMENT": "development", "CORS_ORIGINS": ALLOWED})
    assert status["docs"] == "200" and status["openapi"] == "200"


def test_production_startup_fails_without_explicit_origins():
    backend = Path(__file__).resolve().parents[1]
    env = {**os.environ, "ENVIRONMENT": "production", "SESSION_COOKIE_SECURE": "true"}
    env.pop("CORS_ORIGINS", None)
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys, unittest.mock as m; sys.modules['torch']=m.MagicMock();"
         " sys.modules['transformers']=m.MagicMock(); import main"],
        cwd=str(backend), env=env, capture_output=True, text=True, timeout=120,
    )
    assert out.returncode != 0
    assert "CORS_ORIGINS must be set explicitly" in out.stderr
