import subprocess
import sys
from pathlib import Path


def test_health_returns_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_app_does_not_import_local_model_libraries():
    """Analysis uses the provider abstraction; torch must not return to the API image."""
    code = (
        "import sys, main;"
        " sys.exit(any(m in sys.modules for m in ('torch', 'transformers')))"
    )
    backend = Path(__file__).resolve().parents[1]
    assert subprocess.run([sys.executable, "-c", code], cwd=backend).returncode == 0


def test_readiness_reports_a_database_outage(client, monkeypatch):
    monkeypatch.setattr("app.database._engine", None)  # restored after the test
    # conftest points DATABASE_URL at a closed port.
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": False, "storage": True}
