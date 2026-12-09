"""Test bootstrap.

Importing the FastAPI app executes ``app.ai.models``, which imports Torch and
Transformers at module level. Those imports are replaced here, before the app
is imported, so collection never loads weights or contacts Hugging Face.

``initialize_models()`` is the startup hook that would call
``from_pretrained``. The client fixture replaces it with a no-op. TestClient
still runs the real startup event; the event just does not load models.

Document ingestion tests use an isolated SQLite database and a temporary
storage directory. They never connect to a host PostgreSQL instance.
"""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# A mistaken database import must not reach the Postgres already on this machine.
# Port 1 refuses the connection immediately. create_engine() itself does not connect.
# These assignments also keep Settings independent of the developer shell.
os.environ["DATABASE_URL"] = "postgresql://civiclens_test:civiclens_test@127.0.0.1:1/civiclens_tests"
os.environ["APP_NAME"] = "CivicLens API"
os.environ["ENVIRONMENT"] = "test"
os.environ["DEBUG"] = "false"
os.environ["API_HOST"] = "127.0.0.1"
os.environ["PORT"] = "8000"
os.environ["CORS_ORIGINS"] = "*"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_DATASETS_OFFLINE"] = "1"
os.environ["MAX_UPLOAD_BYTES"] = str(10 * 1024 * 1024)

_torch = MagicMock()
_torch.cuda.is_available.return_value = False
sys.modules["torch"] = _torch
sys.modules["transformers"] = MagicMock()
# pdfminer.six is a declared dependency and is used by extraction tests.

from main import app as fastapi_app  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
import app.models  # noqa: E402,F401


ANALYSIS_FIXTURE = {
    "summary": "fixture-summary",
    "sentiment": {"positive": 0.25, "negative": 0.25, "neutral": 0.5},
    "translations": {"es": "fixture-es", "fr": "fixture-fr"},
}


@pytest.fixture(autouse=True)
def _isolate_model_imports():
    """Clear stub call history so one test cannot leak a from_pretrained call into the next."""
    import torch
    import transformers

    torch.reset_mock()
    transformers.reset_mock()
    torch.cuda.is_available.return_value = False
    yield


@pytest.fixture
def storage_dir(tmp_path, monkeypatch):
    root = tmp_path / "documents"
    root.mkdir()
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(root))
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@pytest.fixture
def db_session(storage_dir):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def client(monkeypatch, storage_dir, db_session):
    from app.ai.models import ai_models

    monkeypatch.setattr(ai_models, "initialize_models", lambda: None)

    Session = sessionmaker(bind=db_session.get_bind(), autocommit=False, autoflush=False)

    def override_get_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def mock_analysis(monkeypatch):
    """Replace document analysis with an in-memory fixture. Returns the texts it received."""
    calls = []

    def fake_analyze(text: str):
        calls.append(text)
        return dict(ANALYSIS_FIXTURE)

    monkeypatch.setattr("app.ai.analysis.analyze_document_backend", fake_analyze)
    return calls
