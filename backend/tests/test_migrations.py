"""Alembic structure and offline SQL. These tests do not connect to Postgres."""

import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import app.database as database
from app.core.config import get_settings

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


def test_revision_chain_ends_at_insights_processing_unique():
    script = ScriptDirectory.from_config(_config())
    baseline = script.get_revision("initial_schema")
    ingestion = script.get_revision("add_document_ingestion_fields")
    analysis = script.get_revision("add_insight_analysis_fields")
    processing = script.get_revision("add_insights_processing_unique")

    assert script.get_current_head() == "add_insights_processing_unique"
    assert baseline is not None
    assert baseline.down_revision is None
    assert ingestion is not None
    assert ingestion.down_revision == "initial_schema"
    assert analysis is not None
    assert analysis.down_revision == "add_document_ingestion_fields"
    assert processing is not None
    assert processing.down_revision == "add_insight_analysis_fields"


def test_configuration_has_no_database_url():
    ini = _ALEMBIC_INI.read_text(encoding="utf-8")
    env_source = (_BACKEND_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    baseline = (_BACKEND_ROOT / "alembic" / "versions" / "initial_schema.py").read_text(
        encoding="utf-8"
    )
    ingestion = (
        _BACKEND_ROOT / "alembic" / "versions" / "add_document_ingestion_fields.py"
    ).read_text(encoding="utf-8")
    analysis = (
        _BACKEND_ROOT / "alembic" / "versions" / "add_insight_analysis_fields.py"
    ).read_text(encoding="utf-8")
    processing = (
        _BACKEND_ROOT / "alembic" / "versions" / "add_insights_processing_unique.py"
    ).read_text(encoding="utf-8")

    url_line = next(line for line in ini.splitlines() if line.startswith("sqlalchemy.url"))
    assert url_line.strip() == "sqlalchemy.url ="
    assert "driver://" not in ini
    assert "target_metadata = Base.metadata" in env_source
    assert "import app.models" in env_source
    assert "get_settings().database_url" in env_source
    for source in (ini, env_source, baseline, ingestion, analysis, processing):
        assert "secret" not in source
        assert "postgresql://" not in source
        assert "sk-" not in source


def test_offline_upgrade_sql_includes_baseline_ingestion_and_insight_analysis():
    sql = _capture_sql(lambda: command.upgrade(_config(), "head", sql=True))
    normalized = _normalized(sql)

    assert "CREATE TABLE alembic_version" in normalized
    assert "CREATE TABLE documents" in normalized
    assert "CREATE TABLE insights" in normalized
    assert "Running upgrade  -> initial_schema" in sql or "-> initial_schema" in sql
    assert "add_document_ingestion_fields" in sql
    assert "add_insight_analysis_fields" in sql
    assert "add_insights_processing_unique" in sql
    for column in (
        "status",
        "storage_key",
        "content_type",
        "byte_size",
        "content_hash",
        "error_message",
        "updated_at",
    ):
        assert f"ADD COLUMN {column}" in normalized
    for column in (
        "result_json",
        "analysis_status",
        "provider",
        "prompt_version",
        "input_hash",
        "completed_at",
    ):
        assert f"ADD COLUMN {column}" in normalized
    assert "JSONB" in normalized or "JSON" in normalized
    assert "idx_documents_content_hash" in normalized
    assert "ix_documents_storage_key" in normalized
    assert "idx_insights_document_id_generated_at" in normalized
    assert "uq_insights_one_processing_per_document" in normalized
    assert "UNIQUE" in normalized
    assert "ON DELETE" not in normalized
    for name in _FORBIDDEN_OBJECTS:
        assert f"CREATE TABLE {name}" not in normalized
    assert "civiclens_test" not in sql
    assert database._engine is None


def test_offline_downgrade_sql_reverses_insight_analysis_then_ingestion_then_baseline():
    processing_downgrade = _normalized(
        _capture_sql(
            lambda: command.downgrade(
                _config(),
                "add_insights_processing_unique:add_insight_analysis_fields",
                sql=True,
            )
        )
    )
    assert "DROP INDEX uq_insights_one_processing_per_document" in processing_downgrade
    assert "DROP TABLE insights" not in processing_downgrade

    analysis_downgrade = _normalized(
        _capture_sql(
            lambda: command.downgrade(
                _config(),
                "add_insight_analysis_fields:add_document_ingestion_fields",
                sql=True,
            )
        )
    )
    assert "DROP INDEX idx_insights_document_id_generated_at" in analysis_downgrade
    assert "DROP COLUMN result_json" in analysis_downgrade
    assert "DROP COLUMN analysis_status" in analysis_downgrade
    assert "DROP COLUMN provider" in analysis_downgrade
    assert "DROP TABLE insights" not in analysis_downgrade
    assert "DROP TABLE documents" not in analysis_downgrade

    ingestion_downgrade = _normalized(
        _capture_sql(
            lambda: command.downgrade(
                _config(), "add_document_ingestion_fields:initial_schema", sql=True
            )
        )
    )
    assert "DROP INDEX idx_documents_content_hash" in ingestion_downgrade
    assert "DROP INDEX ix_documents_storage_key" in ingestion_downgrade
    assert "DROP COLUMN status" in ingestion_downgrade
    assert "DROP COLUMN storage_key" in ingestion_downgrade
    assert "DROP TABLE documents" not in ingestion_downgrade

    baseline_downgrade = _normalized(
        _capture_sql(
            lambda: command.downgrade(_config(), "initial_schema:base", sql=True)
        )
    )
    assert "DROP INDEX idx_insights_document_id" in baseline_downgrade
    assert "DROP TABLE insights" in baseline_downgrade
    assert "DROP INDEX idx_documents_ingested_at" in baseline_downgrade
    assert "DROP TABLE documents" in baseline_downgrade
    assert baseline_downgrade.index("DROP TABLE insights") < baseline_downgrade.index(
        "DROP TABLE documents"
    )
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

