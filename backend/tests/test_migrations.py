"""Alembic structure and offline SQL. These tests do not connect to Postgres."""

import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

import app.database as database
from app.core.config import get_settings
from app.database import Base

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_ALEMBIC_INI = _BACKEND_ROOT / "alembic.ini"
_FORBIDDEN_OBJECTS = ("users", "workspaces", "chunks", "embeddings", "vector")


def _config() -> Config:
    return Config(str(_ALEMBIC_INI))


def _capture_sql(emit) -> str:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        emit()
    return buffer.getvalue()


def _normalized(sql: str) -> str:
    return " ".join(sql.split())


def test_revision_is_the_baseline():
    script = ScriptDirectory.from_config(_config())
    revision = script.get_revision("initial_schema")

    assert script.get_current_head() == "initial_schema"
    assert revision is not None
    assert revision.down_revision is None
    assert revision.module.upgrade.__name__ == "upgrade"
    assert revision.module.downgrade.__name__ == "downgrade"


def test_configuration_has_no_database_url():
    ini = _ALEMBIC_INI.read_text(encoding="utf-8")
    env_source = (_BACKEND_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    migration = (_BACKEND_ROOT / "alembic" / "versions" / "initial_schema.py").read_text(
        encoding="utf-8"
    )

    url_line = next(line for line in ini.splitlines() if line.startswith("sqlalchemy.url"))
    assert url_line.strip() == "sqlalchemy.url ="
    assert "driver://" not in ini
    assert "target_metadata = Base.metadata" in env_source
    assert "import app.models" in env_source
    assert "get_settings().database_url" in env_source
    for source in (ini, env_source, migration):
        assert "secret" not in source
        assert "postgresql://" not in source


def test_offline_upgrade_sql_matches_shared_metadata():
    sql = _capture_sql(lambda: command.upgrade(_config(), "head", sql=True))
    normalized = _normalized(sql)
    dialect = postgresql.dialect()

    assert "CREATE TABLE alembic_version" in normalized
    created = {
        name
        for name in ("documents", "insights", "alembic_version")
        if f"CREATE TABLE {name}" in normalized
    }
    assert created == {"documents", "insights", "alembic_version"}
    for table in Base.metadata.sorted_tables:
        assert _normalized(str(CreateTable(table).compile(dialect=dialect))) in normalized
        for index in table.indexes:
            assert _normalized(str(CreateIndex(index).compile(dialect=dialect))) in normalized
    assert "ON DELETE" not in normalized
    assert "UNIQUE" not in normalized
    assert "TIMESTAMP WITHOUT TIME ZONE" in normalized
    assert "SERIAL" in normalized
    for name in _FORBIDDEN_OBJECTS:
        assert f"CREATE TABLE {name}" not in normalized
    assert "civiclens_test" not in sql
    assert database._engine is None


def test_offline_downgrade_sql_reverses_the_baseline():
    sql = _normalized(
        _capture_sql(
            lambda: command.downgrade(_config(), "initial_schema:base", sql=True)
        )
    )

    assert "DROP INDEX idx_insights_document_id" in sql
    assert "DROP TABLE insights" in sql
    assert "DROP INDEX idx_documents_ingested_at" in sql
    assert "DROP TABLE documents" in sql
    assert sql.index("DROP TABLE insights") < sql.index("DROP TABLE documents")
    assert "CREATE TABLE" not in sql
    assert database._engine is None


def test_offline_generation_requires_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_settings.cache_clear()
    database._engine = None
    try:
        with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
            command.upgrade(_config(), "head", sql=True)
        assert database._engine is None
    finally:
        database._engine = None
        get_settings.cache_clear()
