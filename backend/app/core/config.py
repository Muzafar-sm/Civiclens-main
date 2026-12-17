"""Process configuration for the FastAPI backend.

One ``Settings`` object reads environment variables and, when present, the
repository-root ``.env`` file. Importing this module does not open a database
connection and does not create a SQLAlchemy engine.

``DATABASE_URL`` has no default. A missing URL stays unset. ``database.py``
raises when a connection is actually requested, instead of guessing a host.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ENV_FILE = _REPO_ROOT / ".env"

_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
_POSTGRES_SCHEMES = ("postgresql://", "postgresql+psycopg2://")
_DEFAULT_DOCUMENT_STORAGE_DIR = _REPO_ROOT / ".data" / "documents"
_DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# Configurable default; override with OPENAI_MODEL. Not assumed permanently valid.
_DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
_DEFAULT_OPENAI_TIMEOUT = 60.0
# Conservative analysis-engine defaults (Phase 1D.2). Character-based chunking.
_DEFAULT_ANALYSIS_CHUNK_SIZE = 4000
_DEFAULT_ANALYSIS_CHUNK_OVERLAP = 400
_DEFAULT_ANALYSIS_MAX_CHUNKS = 40
_DEFAULT_ANALYSIS_MAX_PROVIDER_CALLS = 45
_DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS = 4096
_DEFAULT_ANALYSIS_CHARS_PER_TOKEN = 4.0


class Settings(BaseSettings):
    """Runtime settings. Environment variables override the defaults below."""

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE) if _ENV_FILE.is_file() else None,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_name: str = "CivicLens API"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_host: str = "0.0.0.0"
    api_port: int = Field(default=8000, validation_alias="PORT")
    database_url: str | None = None
    cors_origins: str = "*"
    log_level: str = "INFO"
    # Local default is repo/.data/documents. Compose sets /data/documents.
    document_storage_dir: str = str(_DEFAULT_DOCUMENT_STORAGE_DIR)
    max_upload_bytes: int = _DEFAULT_MAX_UPLOAD_BYTES
    # Optional. Required only when OpenAIAnalysisProvider is used.
    openai_api_key: str | None = None
    openai_model: str = _DEFAULT_OPENAI_MODEL
    openai_timeout: float = _DEFAULT_OPENAI_TIMEOUT
    # Document analysis engine (Phase 1D.2). Used by app.ai.services.
    analysis_chunk_size: int = _DEFAULT_ANALYSIS_CHUNK_SIZE
    analysis_chunk_overlap: int = _DEFAULT_ANALYSIS_CHUNK_OVERLAP
    analysis_max_chunks: int = _DEFAULT_ANALYSIS_MAX_CHUNKS
    analysis_max_provider_calls: int = _DEFAULT_ANALYSIS_MAX_PROVIDER_CALLS
    analysis_max_output_tokens: int = _DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS
    analysis_chars_per_token: float = _DEFAULT_ANALYSIS_CHARS_PER_TOKEN

    @field_validator("app_name", "api_host")
    @classmethod
    def require_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty")
        return text

    @field_validator("api_port")
    @classmethod
    def port_in_range(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("PORT must be between 1 and 65535")
        return value

    @field_validator("database_url")
    @classmethod
    def postgres_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            raise ValueError("DATABASE_URL is empty")
        lowered = text.lower()
        if not lowered.startswith(_POSTGRES_SCHEMES):
            raise ValueError(
                "DATABASE_URL must start with postgresql:// or postgresql+psycopg2://"
            )
        return text

    @field_validator("cors_origins")
    @classmethod
    def origins_not_empty(cls, value: str) -> str:
        if not [item for item in value.split(",") if item.strip()]:
            raise ValueError("CORS_ORIGINS must include at least one origin")
        return value

    @field_validator("log_level")
    @classmethod
    def known_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _LOG_LEVELS:
            allowed = ", ".join(sorted(_LOG_LEVELS))
            raise ValueError(f"LOG_LEVEL must be one of: {allowed}")
        return normalized

    @field_validator("document_storage_dir")
    @classmethod
    def storage_dir_not_empty(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("DOCUMENT_STORAGE_DIR must not be empty")
        return text

    @field_validator("max_upload_bytes")
    @classmethod
    def upload_limit_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("MAX_UPLOAD_BYTES must be greater than 0")
        return value

    @field_validator("openai_api_key")
    @classmethod
    def openai_key_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None

    @field_validator("openai_model")
    @classmethod
    def openai_model_not_empty(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("OPENAI_MODEL must not be empty")
        return text

    @field_validator("openai_timeout")
    @classmethod
    def openai_timeout_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("OPENAI_TIMEOUT must be greater than 0")
        return value

    @field_validator("analysis_chunk_size")
    @classmethod
    def analysis_chunk_size_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("ANALYSIS_CHUNK_SIZE must be greater than 0")
        return value

    @field_validator("analysis_chunk_overlap")
    @classmethod
    def analysis_chunk_overlap_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("ANALYSIS_CHUNK_OVERLAP must be greater than or equal to 0")
        return value

    @field_validator(
        "analysis_max_chunks",
        "analysis_max_provider_calls",
        "analysis_max_output_tokens",
    )
    @classmethod
    def analysis_positive_limits(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("analysis limits must be greater than 0")
        return value

    @field_validator("analysis_chars_per_token")
    @classmethod
    def analysis_chars_per_token_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("ANALYSIS_CHARS_PER_TOKEN must be greater than 0")
        return value

    @model_validator(mode="after")
    def analysis_overlap_less_than_chunk_size(self) -> "Settings":
        if self.analysis_chunk_overlap >= self.analysis_chunk_size:
            raise ValueError(
                "ANALYSIS_CHUNK_OVERLAP must be smaller than ANALYSIS_CHUNK_SIZE"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return the process settings. The first call reads the environment; later calls reuse it."""
    return Settings()
