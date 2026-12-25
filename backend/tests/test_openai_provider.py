"""OpenAI provider unit tests. The OpenAI SDK is mocked; no network calls."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.ai.providers.base import (
    AnalysisRequest,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
    ProviderTimeoutError,
)
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from app.ai.schemas.analysis import AnalysisResult
from app.core.config import Settings, get_settings
from main import app


def _settings(**overrides) -> Settings:
    values = {
        "openai_api_key": "sk-test",
        "openai_model": "gpt-4o-mini",
        "openai_base_url": "https://api.openai.com/v1",
        "openai_timeout": 30.0,
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def _valid_result() -> AnalysisResult:
    return AnalysisResult.model_validate(
        {
            "executive_summary": "Summary of the civic document.",
            "key_findings": [
                {
                    "title": "Finding",
                    "description": "Description",
                    "supporting_evidence": "Exact quote from the document.",
                    "confidence": 0.8,
                }
            ],
            "entities": [],
            "important_dates_and_figures": [],
            "topics": ["policy"],
        }
    )


def test_missing_api_key_raises_configuration_error():
    provider = OpenAIAnalysisProvider(_settings(openai_api_key=None))
    with pytest.raises(ProviderConfigurationError, match="OPENAI_API_KEY"):
        provider.analyze(AnalysisRequest(text="document text"))


def test_valid_structured_response():
    provider = OpenAIAnalysisProvider(_settings())
    parsed = _valid_result()
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(parsed=parsed, refusal=None),
            )
        ]
    )
    client = MagicMock()
    client.beta.chat.completions.parse.return_value = completion
    provider._client = client

    result = provider.analyze(AnalysisRequest(text="Prepared civic document text."))
    assert isinstance(result, AnalysisResult)
    assert result.executive_summary == parsed.executive_summary
    client.beta.chat.completions.parse.assert_called_once()
    assert provider.provider_name == "openai"
    assert provider.model_name == "gpt-4o-mini"


def test_timeout_is_translated():
    from openai import APITimeoutError

    provider = OpenAIAnalysisProvider(_settings())
    client = MagicMock()
    client.beta.chat.completions.parse.side_effect = APITimeoutError(request=MagicMock())
    provider._client = client

    with pytest.raises(ProviderTimeoutError):
        provider.analyze(AnalysisRequest(text="text"))


def test_api_error_is_translated():
    from openai import APIStatusError

    provider = OpenAIAnalysisProvider(_settings())
    client = MagicMock()
    error = APIStatusError(
        message="boom",
        response=MagicMock(status_code=500, headers={}),
        body=None,
    )
    error.status_code = 500
    client.beta.chat.completions.parse.side_effect = error
    provider._client = client

    with pytest.raises(ProviderRequestError, match="status 500"):
        provider.analyze(AnalysisRequest(text="text"))


def test_authentication_error_is_translated():
    from openai import AuthenticationError

    provider = OpenAIAnalysisProvider(_settings())
    client = MagicMock()
    client.beta.chat.completions.parse.side_effect = AuthenticationError(
        message="bad key",
        response=MagicMock(status_code=401, headers={}),
        body=None,
    )
    provider._client = client

    with pytest.raises(ProviderAuthenticationError):
        provider.analyze(AnalysisRequest(text="text"))


def test_refusal_raises_incomplete():
    provider = OpenAIAnalysisProvider(_settings())
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(parsed=None, refusal="I cannot help with that."),
            )
        ]
    )
    client = MagicMock()
    client.beta.chat.completions.parse.return_value = completion
    provider._client = client

    with pytest.raises(ProviderIncompleteResponseError, match="refused"):
        provider.analyze(AnalysisRequest(text="text"))


def test_truncated_response_raises_incomplete():
    provider = OpenAIAnalysisProvider(_settings())
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(parsed=None, refusal=None),
            )
        ]
    )
    client = MagicMock()
    client.beta.chat.completions.parse.return_value = completion
    provider._client = client

    with pytest.raises(ProviderIncompleteResponseError, match="output limit"):
        provider.analyze(AnalysisRequest(text="text"))


def test_invalid_structured_payload_raises():
    provider = OpenAIAnalysisProvider(_settings())
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(parsed={"executive_summary": ""}, refusal=None),
            )
        ]
    )
    client = MagicMock()
    client.beta.chat.completions.parse.return_value = completion
    provider._client = client

    with pytest.raises(ProviderInvalidResponseError):
        provider.analyze(AnalysisRequest(text="text"))


def test_importing_app_does_not_construct_openai_client(monkeypatch):
    """Startup must not require OPENAI_API_KEY or create an OpenAI client."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    with patch("openai.OpenAI") as openai_ctor:
        # Importing/using the FastAPI app object must not touch OpenAI.
        assert app.title
        openai_ctor.assert_not_called()
    get_settings.cache_clear()
