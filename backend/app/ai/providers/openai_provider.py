"""OpenAI-backed analysis provider.

Does not construct prompts, chunk documents, or persist results. Those belong
to a later orchestration phase. The client is created lazily on first use.
"""

from __future__ import annotations

import logging
from typing import Any, NoReturn

from pydantic import ValidationError

from app.ai.providers.base import (
    AnalysisProvider,
    AnalysisRequest,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
    ProviderTimeoutError,
)
from app.ai.schemas.analysis import AnalysisResult
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_PROVIDER_NAME = "openai"


class OpenAIAnalysisProvider(AnalysisProvider):
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: Any | None = None

    @property
    def provider_name(self) -> str:
        return _PROVIDER_NAME

    @property
    def model_name(self) -> str:
        return self._settings.openai_model

    def _require_api_key(self) -> str:
        key = self._settings.openai_api_key
        if not key or not key.strip():
            raise ProviderConfigurationError(
                "OPENAI_API_KEY is not configured. Set it before using the OpenAI provider."
            )
        return key.strip()

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        api_key = self._require_api_key()
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ProviderConfigurationError(
                "The openai package is not installed."
            ) from exc
        self._client = OpenAI(
            api_key=api_key,
            timeout=self._settings.openai_timeout,
        )
        return self._client

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        text = (request.text or "").strip()
        if not text:
            raise ProviderInvalidResponseError("Analysis input text is empty.")

        client = self._get_client()
        try:
            # Structured output via SDK parse. Prompt content is intentionally
            # minimal in 1D.1; orchestration will supply real prompts later.
            completion = client.beta.chat.completions.parse(
                model=self.model_name,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Return a structured civic document analysis that "
                            "matches the provided schema. Do not invent evidence."
                        ),
                    },
                    {"role": "user", "content": text},
                ],
                response_format=AnalysisResult,
                max_tokens=self._settings.analysis_max_output_tokens,
            )
        except Exception as exc:
            self._translate_exception(exc)

        assert completion is not None
        choice = completion.choices[0] if completion.choices else None
        if choice is None:
            raise ProviderIncompleteResponseError("OpenAI returned no choices.")

        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason == "content_filter":
            raise ProviderIncompleteResponseError(
                "OpenAI refused the request due to content filtering."
            )
        if finish_reason == "length":
            raise ProviderIncompleteResponseError(
                "OpenAI response was truncated before completion."
            )

        message = choice.message
        if getattr(message, "refusal", None):
            raise ProviderIncompleteResponseError("OpenAI refused to generate analysis.")

        parsed = getattr(message, "parsed", None)
        if parsed is None:
            raise ProviderIncompleteResponseError(
                "OpenAI did not return a parsed structured response."
            )

        if isinstance(parsed, AnalysisResult):
            return parsed

        try:
            return AnalysisResult.model_validate(parsed)
        except ValidationError as exc:
            logger.warning("OpenAI structured response failed schema validation")
            raise ProviderInvalidResponseError(
                "OpenAI response failed analysis schema validation."
            ) from exc

    def _translate_exception(self, exc: Exception) -> NoReturn:
        try:
            from openai import (
                APIConnectionError,
                APIStatusError,
                APITimeoutError,
                AuthenticationError,
            )
        except ImportError:
            raise ProviderRequestError("OpenAI request failed.") from exc

        if isinstance(exc, AuthenticationError):
            raise ProviderAuthenticationError("OpenAI authentication failed.") from exc
        if isinstance(exc, APITimeoutError):
            raise ProviderTimeoutError("OpenAI request timed out.") from exc
        if isinstance(exc, APIConnectionError):
            raise ProviderRequestError("OpenAI connection failed.") from exc
        if isinstance(exc, APIStatusError):
            raise ProviderRequestError(
                f"OpenAI API error (status {exc.status_code})."
            ) from exc
        if isinstance(exc, ValidationError):
            raise ProviderInvalidResponseError(
                "OpenAI response failed analysis schema validation."
            ) from exc
        raise ProviderRequestError("OpenAI request failed.") from exc
