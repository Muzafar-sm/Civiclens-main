"""Settings tests.

Each test builds ``Settings`` with ``_env_file=None`` so a developer ``.env``
cannot change the result. Nothing in this module opens a socket.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings

_UNIT_DATABASE_URL = "postgresql://civiclens:civiclens@127.0.0.1:1/civiclens_unit"

_SETTINGS_ENV = (
    "APP_NAME",
    "ENVIRONMENT",
    "DEBUG",
    "API_HOST",
    "PORT",
    "DATABASE_URL",
    "CORS_ORIGINS",
    "LOG_LEVEL",
    "DOCUMENT_STORAGE_DIR",
    "MAX_UPLOAD_BYTES",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_TIMEOUT",
    "OPENAI_CALL_DEADLINE_SECONDS",
    "ANALYSIS_LEASE_SECONDS",
    "ANALYSIS_CHUNK_SIZE",
    "ANALYSIS_CHUNK_OVERLAP",
    "ANALYSIS_MAX_CHUNKS",
    "ANALYSIS_MAX_PROVIDER_CALLS",
    "ANALYSIS_MAX_OUTPUT_TOKENS",
    "ANALYSIS_CHARS_PER_TOKEN",
    "SESSION_COOKIE_NAME",
    "SESSION_COOKIE_SECURE",
    "SESSION_COOKIE_SAMESITE",
    "SESSION_IDLE_MINUTES",
    "SESSION_ABSOLUTE_HOURS",
    "LOGIN_MAX_FAILURES",
    "LOGIN_IP_MAX_FAILURES",
    "LOGIN_WINDOW_MINUTES",
    "LOGIN_LOCKOUT_MINUTES",
    "LOGIN_MAX_LOCKOUT_MINUTES",
    "TRUST_PROXY_HEADERS",
)


@pytest.fixture
def clean_env(monkeypatch):
    for key in _SETTINGS_ENV:
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_default_configuration(clean_env):
    settings = Settings(_env_file=None)

    assert settings.app_name == "CivicLens API"
    assert settings.environment == "development"
    assert settings.debug is False
    assert settings.api_host == "0.0.0.0"
    assert settings.api_port == 8000
    assert settings.database_url is None
    assert settings.cors_origin_list == ["http://localhost:3000"]
    assert settings.log_level == "INFO"
    assert settings.document_storage_dir.endswith(
        str(Path(".data") / "documents")
    ) or settings.document_storage_dir.replace("\\", "/").endswith(".data/documents")
    assert settings.max_upload_bytes == 10 * 1024 * 1024
    assert settings.openai_api_key is None
    assert settings.openai_model == "gemini-3.5-flash-lite"
    assert settings.openai_base_url.startswith("https://generativelanguage.googleapis.com/")
    assert settings.openai_reasoning_effort == "low"
    assert (settings.openai_input_price, settings.openai_output_price) == (0.30, 2.50)
    assert settings.openai_timeout == 120.0
    assert settings.analysis_chunk_size == 8000
    assert settings.analysis_chunk_overlap == 400
    assert settings.analysis_max_chunks == 150
    assert settings.analysis_max_provider_calls == 151
    assert settings.analysis_max_output_tokens == 8192
    assert settings.analysis_chars_per_token == 4.0


def test_openai_settings_optional_and_overridable(clean_env, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", " sk-test-placeholder ")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o")
    monkeypatch.setenv("OPENAI_INPUT_PRICE", "2.5")
    monkeypatch.setenv("OPENAI_OUTPUT_PRICE", "10")
    monkeypatch.setenv("OPENAI_TIMEOUT", "45.5")

    settings = Settings(_env_file=None)

    assert settings.openai_api_key == "sk-test-placeholder"
    assert settings.openai_model == "gpt-4o"
    assert settings.openai_timeout == 45.5


def test_analysis_settings_overridable(clean_env, monkeypatch):
    monkeypatch.setenv("ANALYSIS_CHUNK_SIZE", "2000")
    monkeypatch.setenv("ANALYSIS_CHUNK_OVERLAP", "200")
    monkeypatch.setenv("ANALYSIS_MAX_CHUNKS", "10")
    monkeypatch.setenv("ANALYSIS_MAX_PROVIDER_CALLS", "12")
    monkeypatch.setenv("ANALYSIS_MAX_OUTPUT_TOKENS", "2048")
    monkeypatch.setenv("ANALYSIS_CHARS_PER_TOKEN", "3.5")

    settings = Settings(_env_file=None)

    assert settings.analysis_chunk_size == 2000
    assert settings.analysis_chunk_overlap == 200
    assert settings.analysis_max_chunks == 10
    assert settings.analysis_max_provider_calls == 12
    assert settings.analysis_max_output_tokens == 2048
    assert settings.analysis_chars_per_token == 3.5


def test_analysis_overlap_must_be_smaller_than_chunk_size(clean_env):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            analysis_chunk_size=1000,
            analysis_chunk_overlap=1000,
        )


def test_environment_overrides(clean_env, monkeypatch):
    monkeypatch.setenv("APP_NAME", "CivicLens Test")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("API_HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "9001")
    monkeypatch.setenv("DATABASE_URL", _UNIT_DATABASE_URL)
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.test, https://example.test/")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", "/data/documents")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "10485760")
    # Production refuses non-Secure session cookies (Phase 1D.6).
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")

    settings = Settings(_env_file=None)

    assert settings.app_name == "CivicLens Test"
    assert settings.environment == "production"
    assert settings.debug is True
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 9001
    assert settings.database_url == _UNIT_DATABASE_URL
    assert settings.cors_origin_list == ["https://app.example.test", "https://example.test"]
    assert settings.log_level == "DEBUG"
    assert settings.document_storage_dir == "/data/documents"
    assert settings.max_upload_bytes == 10485760


def test_postgresql_psycopg_scheme_is_valid(clean_env):
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg2://civiclens:civiclens@127.0.0.1:1/civiclens_unit",
    )

    assert settings.database_url.startswith("postgresql+psycopg2://")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "mysql://civiclens:civiclens@127.0.0.1:1/civiclens_unit"),
        ("database_url", "   "),
        ("environment", "staging"),
        ("api_port", 0),
        ("api_port", 70000),
        ("log_level", "verbose"),
        ("cors_origins", " , "),
        ("cors_origins", "*"),
        ("cors_origins", "http://localhost:3000,*"),
        ("cors_origins", "https://*.example.test"),
        ("cors_origins", "localhost:3000"),
        ("cors_origins", "ftp://example.test"),
        ("cors_origins", "https://example.test/app"),
        ("cors_origins", "https://example.test?x=1"),
        ("cors_origins", "https://user:pw@example.test"),
        ("app_name", "  "),
        ("api_host", ""),
        ("document_storage_dir", "  "),
        ("max_upload_bytes", 0),
        ("max_upload_bytes", -1),
        ("openai_model", "  "),
        ("openai_timeout", 0),
        ("openai_timeout", -1),
        ("analysis_chunk_size", 0),
        ("analysis_chunk_overlap", -1),
        ("analysis_max_chunks", 0),
        ("analysis_max_provider_calls", 0),
        ("analysis_max_output_tokens", 0),
        ("analysis_chars_per_token", 0),
        ("session_cookie_name", "  "),
        ("session_cookie_name", "bad name;"),
        ("session_cookie_samesite", "none"),
        ("session_idle_minutes", 0),
        ("session_absolute_hours", 0),
        ("login_max_failures", 0),
        ("login_ip_max_failures", 0),
        ("login_window_minutes", 0),
        ("login_lockout_minutes", 0),
        ("login_max_lockout_minutes", 0),
    ],
)
def test_invalid_configuration_is_rejected(clean_env, field, value):
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, **{field: value})

    assert any(
        field in error["loc"] or error["loc"] == (field,)
        for error in caught.value.errors()
    )


def test_pipeline_postgres_variables_do_not_set_database_url(clean_env, monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("POSTGRES_DB", "civiclens")
    monkeypatch.setenv("POSTGRES_USER", "someone")
    monkeypatch.setenv("POSTGRES_PASSWORD", "not-a-real-password")

    settings = Settings(_env_file=None)

    assert settings.database_url is None


def test_unused_redis_url_is_ignored(clean_env, monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")

    settings = Settings(_env_file=None)

    assert not hasattr(settings, "redis_url")
    assert settings.database_url is None


def test_settings_cache_is_isolated_between_reads(clean_env, monkeypatch):
    monkeypatch.setenv("APP_NAME", "First")
    get_settings.cache_clear()
    first = get_settings()

    monkeypatch.setenv("APP_NAME", "Second")
    assert get_settings().app_name == "First"

    get_settings.cache_clear()
    assert get_settings().app_name == "Second"
    assert first.app_name == "First"


def test_importing_settings_does_not_create_an_engine():
    import app.core.config as config

    assert not hasattr(config, "engine")
    assert not hasattr(config, "create_engine")


def test_get_engine_reads_database_url_without_connecting(clean_env, monkeypatch):
    import app.database as database

    monkeypatch.setenv("DATABASE_URL", _UNIT_DATABASE_URL)
    get_settings.cache_clear()
    database._engine = None
    try:
        engine = database.get_engine()
        assert engine.url.host == "127.0.0.1"
        assert engine.url.port == 1
        assert engine.url.database == "civiclens_unit"
    finally:
        database._engine = None


def test_get_engine_rejects_a_missing_database_url(clean_env):
    import app.database as database

    get_settings.cache_clear()
    database._engine = None

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        database.get_engine()


def test_fastapi_app_uses_configured_name():
    from main import app

    assert app.title == "CivicLens API"


def test_session_defaults_are_conservative(clean_env):
    settings = Settings(_env_file=None)

    assert settings.session_cookie_name == "civiclens_session"
    assert settings.session_cookie_secure is False
    assert settings.session_cookie_samesite == "strict"
    assert settings.session_idle_minutes == 120
    assert settings.session_absolute_hours == 12
    assert settings.login_max_failures == 5
    assert settings.login_ip_max_failures == 30
    assert settings.login_window_minutes == 15
    assert settings.login_lockout_minutes == 15
    assert settings.login_max_lockout_minutes == 60
    assert settings.trust_proxy_headers is False


def test_production_requires_secure_session_cookie(clean_env):
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE must be true"):
        Settings(_env_file=None, environment="production", cors_origins="https://a.test")

    settings = Settings(
        _env_file=None,
        environment="production",
        session_cookie_secure=True,
        session_cookie_name="__Host-civiclens_session",
        cors_origins="https://app.example.test",
    )
    assert settings.session_cookie_name == "__Host-civiclens_session"


def test_host_prefixed_cookie_requires_secure(clean_env):
    with pytest.raises(ValidationError, match="__Host- session cookie requires"):
        Settings(_env_file=None, session_cookie_name="__Host-civiclens_session")


def test_idle_timeout_cannot_exceed_absolute_lifetime(clean_env):
    with pytest.raises(ValidationError, match="SESSION_IDLE_MINUTES"):
        Settings(_env_file=None, session_idle_minutes=121, session_absolute_hours=2)


def test_lockout_cannot_exceed_maximum(clean_env):
    with pytest.raises(ValidationError, match="LOGIN_LOCKOUT_MINUTES"):
        Settings(_env_file=None, login_lockout_minutes=90, login_max_lockout_minutes=60)


def test_cors_origins_are_normalised(clean_env):
    settings = Settings(_env_file=None, cors_origins=" HTTP://LocalHost:3000/ ,https://a.test:8443")
    assert settings.cors_origin_list == ["http://localhost:3000", "https://a.test:8443"]


def test_production_requires_explicit_https_cors_origins(clean_env):
    with pytest.raises(ValidationError, match="CORS_ORIGINS must be set explicitly"):
        Settings(_env_file=None, environment="production", session_cookie_secure=True)
    with pytest.raises(ValidationError, match="must use https://"):
        Settings(
            _env_file=None,
            environment="production",
            session_cookie_secure=True,
            cors_origins="https://a.test,http://localhost:3000",
        )


def test_dev_default_is_explicit_localhost_not_wildcard(clean_env):
    for environment in ("development", "test"):
        settings = Settings(_env_file=None, environment=environment)
        assert settings.cors_origin_list == ["http://localhost:3000"]
