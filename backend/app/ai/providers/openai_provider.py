"""Analysis provider for any OpenAI-compatible API. Google Gemini by default.

Does not construct prompts, chunk documents, or persist results. Those belong
to a later orchestration phase. The client is created lazily on first use.

Phase 1D.6: every call has a hard total wall-clock deadline
(OPENAI_CALL_DEADLINE_SECONDS). httpx's per-operation timeout alone does not
bound a response that trickles bytes, so a timer closes the client at the
deadline, which aborts the in-flight request. SDK retries are disabled
(max_retries=0): a paid call is never repeated automatically.

A rate limit (429) or server error (5xx) raises ProviderTransientError, which
the analysis service may retry. Exhausted quota is a 429 that retrying cannot
fix, so it is a plain ProviderRequestError. Timeouts and dropped connections
are never retried: the provider may already have billed the call.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, NoReturn, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel, ValidationError

from app.ai.providers.base import (
    AnalysisProvider,
    AnalysisRequest,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderTransientError,
)
from app.ai.schemas.analysis import AnalysisResult, limited_analysis
from app.ai.schemas.answer import DraftAnswer
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Stored with each analysis and shown in its history.
_PROVIDER_NAMES = {
    "generativelanguage.googleapis.com": "gemini",
    "api.openai.com": "openai",
}

T = TypeVar("T", bound=BaseModel)


class OpenAIAnalysisProvider(AnalysisProvider):
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: Any | None = None

    @property
    def provider_name(self) -> str:
        host = urlsplit(self._settings.openai_base_url).hostname
        return _PROVIDER_NAMES.get(host, "custom")

    @property
    def model_name(self) -> str:
        return self._settings.openai_model

    def _require_api_key(self) -> str:
        key = self._settings.openai_api_key
        if not key or not key.strip():
            raise ProviderConfigurationError(
                "OPENAI_API_KEY is not configured. Set it to the key of the AI service."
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
            base_url=self._settings.openai_base_url,
            timeout=self._settings.openai_timeout,
            max_retries=0,
        )
        return self._client

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        schema = limited_analysis(self._settings.analysis_max_items_per_chunk)
        return self._complete(request, schema)

    def answer(self, request: AnalysisRequest) -> DraftAnswer:
        return self._complete(request, DraftAnswer)

    def _complete(self, request: AnalysisRequest, schema: type[T]) -> T:
        text = (request.text or "").strip()
        if not text:
            raise ProviderInvalidResponseError("Analysis input text is empty.")
        self._check_context(request)

        client = self._get_client()
        deadline_hit = threading.Event()

        def _abort_at_deadline() -> None:
            deadline_hit.set()
            try:
                client.close()  # aborts the in-flight HTTP request
            except Exception:  # pragma: no cover - best effort
                logger.warning("Closing the AI client at the deadline failed")

        timer = threading.Timer(self._settings.openai_call_deadline_seconds, _abort_at_deadline)
        timer.daemon = True
        timer.start()
        try:
            completion = client.beta.chat.completions.parse(
                model=self.model_name,
                messages=[
                    {
                        "role": "system",
                        "content": request.instructions,
                    },
                    {"role": "user", "content": text},
                ],
                response_format=schema,
                # Counts reasoning tokens too. The older max_tokens is rejected
                # by some reasoning models.
                max_completion_tokens=self._settings.analysis_max_output_tokens,
                **(
                    {"reasoning_effort": self._settings.openai_reasoning_effort}
                    if self._settings.openai_reasoning_effort
                    else {}
                ),
            )
        except Exception as exc:
            if deadline_hit.is_set():
                self._client = None  # closed; the next call builds a new one
                raise ProviderTimeoutError(
                    "The AI service exceeded its total deadline."
                ) from exc
            self._translate_exception(exc)
        finally:
            timer.cancel()
        if deadline_hit.is_set():
            # Fired as the call returned: discard rather than race the deadline.
            self._client = None
            raise ProviderTimeoutError("The AI service exceeded its total deadline.")

        assert completion is not None
        self._count_usage(completion)
        choice = completion.choices[0] if completion.choices else None
        if choice is None:
            raise ProviderIncompleteResponseError("The AI service returned no choices.")

        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason == "content_filter":
            raise ProviderIncompleteResponseError(
                "The AI service refused the request due to content filtering."
            )
        if finish_reason == "length":
            raise self._output_limit_error(completion)

        message = choice.message
        if getattr(message, "refusal", None):
            raise ProviderIncompleteResponseError("The AI service refused to answer.")

        parsed = getattr(message, "parsed", None)
        if parsed is None:
            raise ProviderIncompleteResponseError(
                "The AI service did not return a structured response."
            )

        if isinstance(parsed, schema):
            return parsed

        try:
            return schema.model_validate(parsed)
        except ValidationError as exc:
            logger.warning("The structured response failed schema validation")
            raise ProviderInvalidResponseError(
                "The AI service response failed schema validation."
            ) from exc

    def _check_context(self, request: AnalysisRequest) -> None:
        context = self._settings.openai_context_tokens
        if not context:
            return
        sent = request.instructions + request.text
        # On the high side: about 3 letters per token in English, 1 in other scripts.
        ascii_count = sum(char.isascii() for char in sent)
        needed = ascii_count // 3 + len(sent) - ascii_count
        room = context - self._settings.analysis_max_output_tokens
        if needed > room:
            raise ProviderRequestError(
                f"The text needs about {needed} tokens, but this AI model has room for "
                f"{room}. Use a smaller document or a model with a larger context."
            )

    def _count_usage(self, completion: Any) -> int:
        """Add the call's tokens, even if its answer is rejected. Returns reasoning tokens."""
        usage = getattr(completion, "usage", None)
        if usage is None:
            return 0
        self.input_tokens += usage.prompt_tokens
        self.output_tokens += usage.completion_tokens
        details = getattr(usage, "completion_tokens_details", None)
        reasoning = getattr(details, "reasoning_tokens", None) or 0
        if reasoning:
            logger.info("%s used %s reasoning tokens", self.model_name, reasoning)
        return reasoning

    def _output_limit_error(self, completion: Any) -> ProviderIncompleteResponseError:
        details = getattr(getattr(completion, "usage", None), "completion_tokens_details", None)
        reasoning = getattr(details, "reasoning_tokens", None) or 0
        spent = f", {reasoning} of them on reasoning" if reasoning else ""
        return ProviderIncompleteResponseError(
            "The AI service reached the output limit of "
            f"{self._settings.analysis_max_output_tokens} tokens{spent}, before the "
            "answer was complete."
        )

    def _translate_exception(self, exc: Exception) -> NoReturn:
        try:
            from openai import (
                APIConnectionError,
                APIStatusError,
                APITimeoutError,
                AuthenticationError,
                ContentFilterFinishReasonError,
                LengthFinishReasonError,
            )
        except ImportError:
            raise ProviderRequestError("The request to the AI service failed.") from exc

        # parse() raises these two itself, so no completion is returned.
        if isinstance(exc, LengthFinishReasonError):
            self._count_usage(exc.completion)
            raise self._output_limit_error(exc.completion) from exc
        if isinstance(exc, ContentFilterFinishReasonError):
            raise ProviderIncompleteResponseError(
                "The AI service refused the request due to content filtering."
            ) from exc
        if isinstance(exc, AuthenticationError):
            raise ProviderAuthenticationError("The AI service rejected the API key.") from exc
        if isinstance(exc, APITimeoutError):
            raise ProviderTimeoutError("The AI service took too long to answer.") from exc
        if isinstance(exc, APIConnectionError):
            raise ProviderRequestError("The AI service could not be reached.") from exc
        if isinstance(exc, APIStatusError):
            transient = exc.status_code >= 500 or (
                exc.status_code == 429 and exc.code != "insufficient_quota"
            )
            error = ProviderTransientError if transient else ProviderRequestError
            raise error(f"AI service error (status {exc.status_code}).") from exc
        if isinstance(exc, ValidationError):
            raise ProviderInvalidResponseError(
                "The AI service response failed schema validation."
            ) from exc
        raise ProviderRequestError("The request to the AI service failed.") from exc
