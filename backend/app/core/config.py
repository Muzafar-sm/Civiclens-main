"""Process configuration for the FastAPI backend.

One ``Settings`` object reads environment variables and, when present, the
repository-root ``.env`` file. Importing this module does not open a database
connection and does not create a SQLAlchemy engine.

``DATABASE_URL`` has no default. A missing URL stays unset. ``database.py``
raises when a connection is actually requested, instead of guessing a host.
"""

from functools import lru_cache
from urllib.parse import urlsplit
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
_DEFAULT_OPENAI_MODEL = "gemini-3.5-flash-lite"
# USD per million (input, output) tokens on the paid plans, read from Google's price
# list on 2026-12-25 and OpenAI's on 2026-12-24. Used only to estimate cost before an
# analysis starts.
_MODEL_PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4o-mini": (0.15, 0.60),
}
# Google Gemini, through its OpenAI-compatible API. The OPENAI_ settings keep their
# names because they configure that API, whichever service offers it.
_DEFAULT_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_DEFAULT_OPENAI_TIMEOUT = 120.0
# Hard wall-clock limit for one provider call (no SDK retries). See Stage 4.
_DEFAULT_OPENAI_CALL_DEADLINE = 180.0
# Processing lease: must outlive one provider call by at least this margin.
LEASE_SAFETY_MARGIN_SECONDS = 60
_DEFAULT_ANALYSIS_LEASE_SECONDS = 300
# Conservative analysis-engine defaults (Phase 1D.2). Character-based chunking.
_DEFAULT_ANALYSIS_CHUNK_SIZE = 8000
_DEFAULT_ANALYSIS_CHUNK_OVERLAP = 400
# More than 300 pages of 3,000 characters. The cost limit is usually reached first.
_DEFAULT_ANALYSIS_MAX_CHUNKS = 150
_DEFAULT_ANALYSIS_MAX_PROVIDER_CALLS = 151
# Includes the thinking of Gemini 3 models, which cannot be switched off.
_DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS = 8192
_DEFAULT_ANALYSIS_CHARS_PER_TOKEN = 4.0
# Server-side sessions (Phase 1D.6). Cookie value is an opaque random token.
_DEFAULT_SESSION_COOKIE_NAME = "civiclens_session"
_HOST_COOKIE_PREFIX = "__Host-"
# Explicit local frontend origin. Used only outside production when CORS_ORIGINS is unset.
_DEV_CORS_ORIGINS = "http://localhost:3000"
_DEFAULT_SESSION_IDLE_MINUTES = 120
_DEFAULT_SESSION_ABSOLUTE_HOURS = 12
# Login brute-force throttling.
_DEFAULT_LOGIN_MAX_FAILURES = 5
_DEFAULT_LOGIN_IP_MAX_FAILURES = 30
_DEFAULT_LOGIN_WINDOW_MINUTES = 15
_DEFAULT_LOGIN_LOCKOUT_MINUTES = 15
_DEFAULT_LOGIN_MAX_LOCKOUT_MINUTES = 60


def _normalize_origin(raw: str) -> str:
    """Return ``scheme://host[:port]`` or raise. Never accepts wildcards or paths."""
    text = raw.strip().rstrip("/").lower()
    if "*" in text:
        raise ValueError("CORS_ORIGINS must not contain wildcards")
    parts = urlsplit(text)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"CORS_ORIGINS entry {raw.strip()!r} must be scheme://host[:port]")
    return f"{parts.scheme}://{parts.netloc}"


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
    # Comma-separated exact browser origins. "*" is rejected. Required in production.
    cors_origins: str | None = None
    log_level: str = "INFO"
    # Local default is repo/.data/documents. Compose sets /data/documents.
    document_storage_dir: str = str(_DEFAULT_DOCUMENT_STORAGE_DIR)
    max_upload_bytes: int = _DEFAULT_MAX_UPLOAD_BYTES
    # Total original bytes one user may store.
    max_storage_bytes_per_user: int = 1024 * 1024 * 1024
    # Text extraction runs in a child process that is killed after this long.
    extraction_timeout_seconds: float = 60.0
    # Optional. Required only when OpenAIAnalysisProvider is used.
    openai_api_key: str | None = None
    openai_model: str = _DEFAULT_OPENAI_MODEL
    # Any service with an OpenAI-compatible API, such as Ollama on this computer.
    # Document text is sent to this address.
    openai_base_url: str = _DEFAULT_OPENAI_BASE_URL
    # Context size of the model. 0: unknown. Some local services cut longer input
    # without an error, so set it for them and such a request is refused instead.
    openai_context_tokens: int = 0
    # Thinking counts towards the output limit. Gemini 3 models do not accept "none". Set
    # it empty for a model that does not accept the parameter, such as gpt-4o-mini.
    openai_reasoning_effort: Literal["", "none", "minimal", "low", "medium", "high"] = "low"
    openai_timeout: float = _DEFAULT_OPENAI_TIMEOUT
    # Total wall-clock deadline per provider call, enforced by closing the client.
    openai_call_deadline_seconds: float = _DEFAULT_OPENAI_CALL_DEADLINE
    # Processing lease renewed before each provider call (database clock).
    analysis_lease_seconds: int = _DEFAULT_ANALYSIS_LEASE_SECONDS
    # At most this many findings, entities and figures per part. 0: no limit. A slow
    # model spends most of its time writing.
    analysis_max_items_per_chunk: int = 0
    # Runs of one job, counting a restart after a crashed worker.
    analysis_max_attempts: int = 2
    # One run of one analysis. Finished parts are kept when it is reached.
    analysis_max_seconds: float = 3600.0
    # Refuse an analysis whose estimated maximum cost is higher.
    analysis_max_cost_usd: float = 1.0
    # USD per million tokens. Known for the models in _MODEL_PRICES; required for others.
    openai_input_price: float | None = None
    openai_output_price: float | None = None
    # Analyses one user may request in 24 hours (cost control).
    analysis_daily_limit_per_user: int = 50
    # Questions one user may ask in 24 hours. Each makes at most one provider call.
    questions_daily_limit_per_user: int = 100
    # Passages sent with a question.
    question_max_passages: int = 8
    # Document analysis engine (Phase 1D.2). Used by app.ai.services.
    analysis_chunk_size: int = _DEFAULT_ANALYSIS_CHUNK_SIZE
    analysis_chunk_overlap: int = _DEFAULT_ANALYSIS_CHUNK_OVERLAP
    analysis_max_chunks: int = _DEFAULT_ANALYSIS_MAX_CHUNKS
    analysis_max_provider_calls: int = _DEFAULT_ANALYSIS_MAX_PROVIDER_CALLS
    analysis_max_output_tokens: int = _DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS
    analysis_chars_per_token: float = _DEFAULT_ANALYSIS_CHARS_PER_TOKEN
    # Sessions. Production requires SESSION_COOKIE_SECURE=true (validated below).
    session_cookie_name: str = _DEFAULT_SESSION_COOKIE_NAME
    session_cookie_secure: bool = False
    session_cookie_samesite: Literal["strict", "lax"] = "strict"
    session_idle_minutes: int = _DEFAULT_SESSION_IDLE_MINUTES
    session_absolute_hours: int = _DEFAULT_SESSION_ABSOLUTE_HOURS
    # Login throttling. Counters live in the login_throttle table.
    login_max_failures: int = _DEFAULT_LOGIN_MAX_FAILURES
    login_ip_max_failures: int = _DEFAULT_LOGIN_IP_MAX_FAILURES
    login_window_minutes: int = _DEFAULT_LOGIN_WINDOW_MINUTES
    login_lockout_minutes: int = _DEFAULT_LOGIN_LOCKOUT_MINUTES
    login_max_lockout_minutes: int = _DEFAULT_LOGIN_MAX_LOCKOUT_MINUTES
    # Only trust X-Forwarded-For behind a known reverse proxy.
    trust_proxy_headers: bool = False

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
    def origins_explicit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        origins = [_normalize_origin(item) for item in value.split(",") if item.strip()]
        if not origins:
            raise ValueError("CORS_ORIGINS must include at least one origin")
        return ",".join(origins)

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

    @field_validator("openai_call_deadline_seconds", "analysis_lease_seconds")
    @classmethod
    def deadline_and_lease_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("OPENAI_CALL_DEADLINE_SECONDS and ANALYSIS_LEASE_SECONDS must be > 0")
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
        "analysis_max_attempts",
        "analysis_daily_limit_per_user",
        "questions_daily_limit_per_user",
        "question_max_passages",
    )
    @classmethod
    def analysis_positive_limits(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("analysis limits must be greater than 0")
        return value

    @field_validator("openai_context_tokens", "analysis_max_items_per_chunk")
    @classmethod
    def zero_means_no_limit(cls, value: int) -> int:
        if value < 0:
            raise ValueError("OPENAI_CONTEXT_TOKENS and ANALYSIS_MAX_ITEMS_PER_CHUNK must be >= 0")
        return value

    @field_validator("analysis_chars_per_token")
    @classmethod
    def analysis_chars_per_token_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("ANALYSIS_CHARS_PER_TOKEN must be greater than 0")
        return value

    @field_validator("session_cookie_name")
    @classmethod
    def session_cookie_name_valid(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("SESSION_COOKIE_NAME must not be empty")
        allowed = set(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
        )
        if not set(text) <= allowed:
            raise ValueError(
                "SESSION_COOKIE_NAME may contain only letters, digits, '_' and '-'"
            )
        return text

    @field_validator(
        "session_idle_minutes",
        "session_absolute_hours",
        "login_max_failures",
        "login_ip_max_failures",
        "login_window_minutes",
        "login_lockout_minutes",
        "login_max_lockout_minutes",
    )
    @classmethod
    def auth_positive_limits(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("session and login limits must be greater than 0")
        return value

    @model_validator(mode="after")
    def analysis_overlap_less_than_chunk_size(self) -> "Settings":
        if self.analysis_chunk_overlap >= self.analysis_chunk_size:
            raise ValueError(
                "ANALYSIS_CHUNK_OVERLAP must be smaller than ANALYSIS_CHUNK_SIZE"
            )
        return self

    @model_validator(mode="after")
    def lease_outlives_provider_call(self) -> "Settings":
        # Connect/DNS stalls are bounded by the per-operation timeout, not by
        # closing the client, so it must stay strictly inside the deadline.
        if self.openai_timeout >= self.openai_call_deadline_seconds:
            raise ValueError(
                "OPENAI_TIMEOUT must be less than OPENAI_CALL_DEADLINE_SECONDS "
                f"(got {self.openai_timeout:g} >= {self.openai_call_deadline_seconds:g})"
            )
        # A lease must never expire while a legitimate provider call is running.
        required = self.openai_call_deadline_seconds + LEASE_SAFETY_MARGIN_SECONDS
        if self.analysis_lease_seconds < required:
            raise ValueError(
                "ANALYSIS_LEASE_SECONDS must be at least OPENAI_CALL_DEADLINE_SECONDS + "
                f"{LEASE_SAFETY_MARGIN_SECONDS} (got {self.analysis_lease_seconds}, "
                f"need >= {required:g})"
            )
        return self

    @field_validator("openai_base_url")
    @classmethod
    def base_url_is_http(cls, value: str) -> str:
        text = value.strip() or _DEFAULT_OPENAI_BASE_URL
        parts = urlsplit(text)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("OPENAI_BASE_URL must start with http:// or https://")
        return text

    @field_validator("openai_input_price", "openai_output_price", mode="before")
    @classmethod
    def empty_price_is_unset(cls, value):
        return None if value == "" else value

    @field_validator("analysis_max_seconds", "analysis_max_cost_usd")
    @classmethod
    def analysis_ceilings_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("ANALYSIS_MAX_SECONDS and ANALYSIS_MAX_COST_USD must be > 0")
        return value

    @model_validator(mode="after")
    def model_prices_known(self) -> "Settings":
        known = _MODEL_PRICES.get(self.openai_model, (None, None))
        if self.openai_input_price is None:
            self.openai_input_price = known[0]
        if self.openai_output_price is None:
            self.openai_output_price = known[1]
        if self.openai_input_price is None or self.openai_output_price is None:
            raise ValueError(
                f"No price is known for OPENAI_MODEL={self.openai_model}. Set "
                "OPENAI_INPUT_PRICE and OPENAI_OUTPUT_PRICE in USD per million tokens."
            )
        if self.openai_input_price < 0 or self.openai_output_price < 0:
            raise ValueError("OPENAI_INPUT_PRICE and OPENAI_OUTPUT_PRICE must not be negative")
        return self

    @model_validator(mode="after")
    def session_settings_consistent(self) -> "Settings":
        if self.session_idle_minutes > self.session_absolute_hours * 60:
            raise ValueError(
                "SESSION_IDLE_MINUTES must not exceed SESSION_ABSOLUTE_HOURS"
            )
        if self.login_lockout_minutes > self.login_max_lockout_minutes:
            raise ValueError(
                "LOGIN_LOCKOUT_MINUTES must not exceed LOGIN_MAX_LOCKOUT_MINUTES"
            )
        if (
            self.session_cookie_name.startswith(_HOST_COOKIE_PREFIX)
            and not self.session_cookie_secure
        ):
            raise ValueError(
                "A __Host- session cookie requires SESSION_COOKIE_SECURE=true"
            )
        if self.cors_origins is None:
            if self.environment == "production":
                raise ValueError("CORS_ORIGINS must be set explicitly when ENVIRONMENT=production")
            self.cors_origins = _DEV_CORS_ORIGINS
        if self.environment == "production" and any(
            not origin.startswith("https://") for origin in self.cors_origin_list
        ):
            raise ValueError("CORS_ORIGINS must use https:// when ENVIRONMENT=production")
        if self.environment == "production" and not self.session_cookie_secure:
            raise ValueError(
                "SESSION_COOKIE_SECURE must be true when ENVIRONMENT=production"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [item for item in (self.cors_origins or "").split(",") if item]


@lru_cache
def get_settings() -> Settings:
    """Return the process settings. The first call reads the environment; later calls reuse it."""
    return Settings()
