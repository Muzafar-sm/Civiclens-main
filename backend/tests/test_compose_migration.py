"""Compose must initialize schemas through Alembic, not sql/schema.sql.

These checks read files. They do not start Docker or connect to Postgres.
"""

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_COMPOSE = (_REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
_SCHEMA = (_REPO_ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")


def test_compose_does_not_auto_run_schema_sql():
    # Comments may mention the old path. An actual mount would include these.
    assert "./sql/schema.sql:" not in _COMPOSE
    assert "/docker-entrypoint-initdb.d/" not in _COMPOSE
    assert "postgres_data:/var/lib/postgresql/data" in _COMPOSE
    assert "volumes:" in _COMPOSE


def test_compose_runs_alembic_before_backend():
    assert "migrate:" in _COMPOSE
    assert 'command: ["alembic", "upgrade", "head"]' in _COMPOSE
    assert "condition: service_completed_successfully" in _COMPOSE
    assert "condition: service_healthy" in _COMPOSE
    assert "pg_isready" in _COMPOSE

    migrate_index = _COMPOSE.index("migrate:")
    backend_block_start = _COMPOSE.index("backend:")
    backend_block_end = _COMPOSE.index("\n  migrate:")
    backend_block = _COMPOSE[backend_block_start:backend_block_end]
    assert "migrate:" in backend_block
    assert "service_completed_successfully" in backend_block
    assert migrate_index > 0


def test_compose_mounts_document_storage_on_backend_only():
    backend_block_start = _COMPOSE.index("backend:")
    backend_block_end = _COMPOSE.index("\n  migrate:")
    backend_block = _COMPOSE[backend_block_start:backend_block_end]
    migrate_block_start = _COMPOSE.index("\n  migrate:")
    migrate_block_end = _COMPOSE.index("\n  postgres:")
    migrate_block = _COMPOSE[migrate_block_start:migrate_block_end]

    assert "document_storage:/data/documents" in backend_block
    assert "DOCUMENT_STORAGE_DIR=/data/documents" in backend_block
    assert "document_storage:/data/documents" not in migrate_block
    assert "\n  document_storage:" in _COMPOSE
    assert "postgres_data:" in _COMPOSE


def test_schema_sql_is_reference_only():
    assert "Historical reference" in _SCHEMA
    assert "Alembic" in _SCHEMA
    assert "CREATE TABLE IF NOT EXISTS documents" in _SCHEMA
    assert "CREATE TABLE IF NOT EXISTS insights" in _SCHEMA
