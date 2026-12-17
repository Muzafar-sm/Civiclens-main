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
# Explicit origin: the Origin/CSRF checks never trust "*" (Phase 1D.6).
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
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
from tests.auth_helpers import TEST_ORIGIN, login_test_client  # noqa: E402,F401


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


class _TestDbClock:
    """The 'database clock' for SQLite tests: real UTC time plus an offset."""

    def __init__(self):
        from datetime import timedelta

        self.offset = timedelta(0)

    def now(self):
        from app.models.types import utcnow

        return utcnow() + self.offset

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self.offset += timedelta(seconds=seconds)


TEST_DB_CLOCK = _TestDbClock()


def _install_sqlite_clock(dbapi_connection, _record):
    import sqlite3

    from app.models.types import register_sqlite_clock

    if isinstance(dbapi_connection, sqlite3.Connection):
        register_sqlite_clock(dbapi_connection, TEST_DB_CLOCK.now)


from sqlalchemy import event as _sa_event  # noqa: E402
from sqlalchemy.engine import Engine as _SAEngine  # noqa: E402

_sa_event.listen(_SAEngine, "connect", _install_sqlite_clock)


@pytest.fixture
def db_clock():
    """Move the SQLite database clock (lease expiry) without sleeping."""
    from datetime import timedelta

    TEST_DB_CLOCK.offset = timedelta(0)
    yield TEST_DB_CLOCK
    TEST_DB_CLOCK.offset = timedelta(0)


@pytest.fixture(autouse=True)
def _fast_password_hashing(monkeypatch):
    """Argon2id with minimal cost so auth tests stay fast.

    Production parameters are asserted separately in test_auth_passwords.py.
    """
    from argon2 import PasswordHasher, Type

    import app.auth.passwords as passwords

    monkeypatch.setattr(
        passwords,
        "_hasher",
        PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1, type=Type.ID),
    )
    monkeypatch.setattr(passwords, "_dummy_hash", None)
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
def savepoint_engine(tmp_path):
    """File-backed SQLite engine with working SAVEPOINT semantics.

    pysqlite's implicit transaction handling breaks ``begin_nested``; this is
    the SQLAlchemy-documented workaround. A temp file in WAL mode gives each
    session its own connection (like PostgreSQL) so a CLI command and the
    test's inspection session do not share one transaction.
    """
    from sqlalchemy import event

    engine = create_engine(
        f"sqlite:///{(tmp_path / 'auth.sqlite3').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA journal_mode=WAL")
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def _emit_begin(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def savepoint_session_factory(savepoint_engine):
    return sessionmaker(bind=savepoint_engine, autocommit=False, autoflush=False)


TEST_USER_EMAIL = "owner@example.test"
TEST_USER_PASSWORD = "owner test password"


@pytest.fixture
def client_factory(monkeypatch, storage_dir, db_session):
    """Build independent TestClients (own cookie jars) on the shared test DB."""
    from contextlib import ExitStack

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
    stack = ExitStack()

    def make() -> TestClient:
        return stack.enter_context(TestClient(fastapi_app))

    try:
        yield make
    finally:
        stack.close()
        fastapi_app.dependency_overrides.clear()


@pytest.fixture
def anon_client(client_factory):
    """Unauthenticated client: no cookie, no Origin, no CSRF header."""
    return client_factory()


@pytest.fixture
def test_user(db_session):
    from app.auth.users import create_user

    user = create_user(
        db_session, email=TEST_USER_EMAIL, password=TEST_USER_PASSWORD, actor="test"
    )
    db_session.commit()
    return user


@pytest.fixture
def client(client_factory, test_user):
    """Authenticated client for the default test user (Phase 1D.6).

    Sends the session cookie, an allow-listed Origin and the CSRF token on
    every request, so pre-existing API tests exercise the protected routes
    exactly as the frontend will.
    """
    return login_test_client(client_factory(), TEST_USER_EMAIL, TEST_USER_PASSWORD)


@pytest.fixture
def mock_analysis(monkeypatch):
    """Replace document analysis with an in-memory fixture. Returns the texts it received."""
    calls = []

    def fake_analyze(text: str):
        calls.append(text)
        return dict(ANALYSIS_FIXTURE)

    monkeypatch.setattr("app.ai.analysis.analyze_document_backend", fake_analyze)
    return calls
