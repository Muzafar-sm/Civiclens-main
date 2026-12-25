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
# users is introduced deliberately by add_users_sessions_ownership (Phase 1D.6).
_FORBIDDEN_OBJECTS = ("workspaces", "chunks", "embeddings", "vector")


def _config() -> Config:
    return Config(str(_ALEMBIC_INI))


def _capture_sql(emit) -> str:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        emit()
    return buffer.getvalue()


def _normalized(sql: str) -> str:
    return " ".join(sql.split())


def test_revision_chain_ends_at_users_sessions_ownership():
    script = ScriptDirectory.from_config(_config())
    baseline = script.get_revision("initial_schema")
    ingestion = script.get_revision("add_document_ingestion_fields")
    analysis = script.get_revision("add_insight_analysis_fields")
    processing = script.get_revision("add_insights_processing_unique")
    ownership = script.get_revision("add_users_sessions_ownership")
    lease = script.get_revision("add_insight_processing_lease")

    queue = script.get_revision("add_insight_job_queue")
    chunks = script.get_revision("add_document_chunks")
    questions = script.get_revision("add_questions")
    about = script.get_revision("add_question_document")
    assert script.get_current_head() == "add_question_document"
    assert about.down_revision == "add_questions"
    assert questions.down_revision == "add_document_chunks"
    assert chunks.down_revision == "add_insight_job_queue"
    assert queue.down_revision == "add_insight_processing_lease"
    assert lease is not None
    assert lease.down_revision == "add_users_sessions_ownership"
    assert ownership is not None
    assert ownership.down_revision == "add_insights_processing_unique"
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
    ownership = (
        _BACKEND_ROOT / "alembic" / "versions" / "add_users_sessions_ownership.py"
    ).read_text(encoding="utf-8")

    url_line = next(line for line in ini.splitlines() if line.startswith("sqlalchemy.url"))
    assert url_line.strip() == "sqlalchemy.url ="
    assert "driver://" not in ini
    assert "target_metadata = Base.metadata" in env_source
    assert "import app.models" in env_source
    assert "get_settings().database_url" in env_source
    for source in (ini, env_source, baseline, ingestion, analysis, processing, ownership):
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
    # Pre-1D.6 revisions never cascade. 1D.6 adds exactly two FK actions.
    before_ownership = normalized.split("add_users_sessions_ownership")[0]
    assert "ON DELETE" not in before_ownership
    # Sessions and questions go with their user, search passages and answer sources
    # with their document, and sources with their question.
    assert normalized.count("ON DELETE CASCADE") == 6
    assert "REFERENCES users (id) ON DELETE CASCADE" in normalized
    assert "REFERENCES documents (id, owner_id) ON DELETE CASCADE ON UPDATE CASCADE" in normalized
    assert normalized.count("ON DELETE RESTRICT") == 1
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


def test_offline_upgrade_sql_adds_auth_tables_and_nullable_owner():
    sql = _normalized(
        _capture_sql(
            lambda: command.upgrade(
                _config(),
                "add_insights_processing_unique:add_users_sessions_ownership",
                sql=True,
            )
        )
    )

    for table in ("users", "user_sessions", "login_throttle", "audit_events"):
        assert f"CREATE TABLE {table}" in sql
    assert "ALTER TABLE documents ADD COLUMN owner_id INTEGER" in sql
    assert "owner_id INTEGER NOT NULL" not in sql
    assert "fk_documents_owner_id_users" in sql
    assert "REFERENCES users (id) ON DELETE RESTRICT" in sql
    assert "REFERENCES users (id) ON DELETE CASCADE" in sql
    assert "CREATE UNIQUE INDEX uq_documents_owner_content_hash" in sql
    assert "WHERE owner_id IS NOT NULL" in sql
    assert "CREATE UNIQUE INDEX ix_users_email" in sql
    assert "CREATE UNIQUE INDEX ix_user_sessions_token_hash" in sql
    assert "ck_users_email_lowercase" in sql
    assert "TIMESTAMP WITH TIME ZONE" in sql
    # No backfill and no destructive statements on existing data.
    assert "UPDATE documents" not in sql
    assert "DELETE FROM" not in sql
    assert "DROP " not in sql
    # The baseline is not re-run.
    assert "CREATE TABLE documents" not in sql
    assert database._engine is None


def test_offline_downgrade_sql_removes_only_auth_objects():
    sql = _normalized(
        _capture_sql(
            lambda: command.downgrade(
                _config(),
                "add_users_sessions_ownership:add_insights_processing_unique",
                sql=True,
            )
        )
    )

    assert "ALTER TABLE documents DROP COLUMN owner_id" in sql
    for table in ("users", "user_sessions", "login_throttle", "audit_events"):
        assert f"DROP TABLE {table}" in sql
    assert "DROP TABLE documents" not in sql
    assert "DROP TABLE insights" not in sql
    assert sql.index("DROP COLUMN owner_id") < sql.index("DROP TABLE users")
    assert sql.index("DROP TABLE user_sessions") < sql.index("DROP TABLE users")


def test_baseline_revision_file_is_unchanged_by_phase_1d6():
    baseline = (_BACKEND_ROOT / "alembic" / "versions" / "initial_schema.py").read_text(
        encoding="utf-8"
    )
    assert "users" not in baseline
    assert "owner_id" not in baseline


def test_offline_lease_migration_is_additive_only():
    up = _normalized(
        _capture_sql(
            lambda: command.upgrade(
                _config(), "add_users_sessions_ownership:add_insight_processing_lease", sql=True
            )
        )
    )
    assert "ALTER TABLE insights ADD COLUMN lease_expires_at TIMESTAMP WITH TIME ZONE" in up
    assert "NOT NULL" not in up
    for forbidden in ("UPDATE insights", "DELETE FROM", "DROP "):
        assert forbidden not in up

    down = _normalized(
        _capture_sql(
            lambda: command.downgrade(
                _config(), "add_insight_processing_lease:add_users_sessions_ownership", sql=True
            )
        )
    )
    assert "ALTER TABLE insights DROP COLUMN lease_expires_at" in down
    assert "DROP TABLE" not in down
    assert "UPDATE insights" not in down
