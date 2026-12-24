"""The real, pinned OpenAI SDK against a local server. Nothing leaves this machine.

Mocking ``parse()`` hid that the SDK raises on a cut-off answer instead of
returning it, so these tests go through the SDK's own request and parsing code.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.ai.providers.base import (
    AnalysisRequest,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
)
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from tests.auth_helpers import make_settings
from tests.test_analysis_api import _analysis_result

KEY = "placeholder-not-a-real-key"
GOOD = _analysis_result().model_dump_json()


class Server(ThreadingHTTPServer):
    status = 200
    finish_reason = "stop"
    message: dict = {}
    reasoning = 0
    request: dict = {}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        server = self.server
        server.request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        body = json.dumps(
            {"error": {"message": f"secret detail {KEY}", "code": "bad"}}
            if server.status != 200
            else {
                "id": "x", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{"index": 0, "finish_reason": server.finish_reason,
                             "message": {"role": "assistant", **server.message}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 50, "total_tokens": 60,
                          "completion_tokens_details": {"reasoning_tokens": server.reasoning}},
            }
        ).encode()
        self.send_response(server.status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


@pytest.fixture
def server(monkeypatch):
    server = Server(("127.0.0.1", 0), Handler)
    server.message = {"content": GOOD}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    yield server
    server.shutdown()
    server.server_close()


def call(**settings):
    provider = OpenAIAnalysisProvider(make_settings(openai_api_key=KEY, **settings))
    try:
        return provider, provider.analyze(AnalysisRequest(text="doc text", instructions="rules"))
    except Exception as exc:
        return provider, exc


def test_default_model_request_and_valid_answer(server):
    provider, result = call()
    assert result.key_findings
    sent = server.request
    assert sent["model"] == "gpt-6-luna"
    assert sent["reasoning_effort"] == "none"
    assert sent["max_completion_tokens"] == 4096 and "max_tokens" not in sent
    schema = sent["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert (provider.input_tokens, provider.output_tokens) == (10, 50)


def test_every_object_in_the_schema_meets_the_strict_rules(server):
    call()

    def walk(node):
        if isinstance(node, dict):
            assert not {"allOf", "not", "if", "default"} & set(node)
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(server.request["response_format"]["json_schema"]["schema"])


def test_another_model_can_be_configured_without_reasoning(server):
    call(openai_model="gpt-4o-mini", openai_reasoning_effort="")
    assert server.request["model"] == "gpt-4o-mini"
    assert "reasoning_effort" not in server.request


@pytest.mark.parametrize("content", ["", '{"executive_summary": "cut o'])
def test_reasoning_that_uses_up_the_budget_is_a_clear_failure(server, content):
    server.finish_reason, server.reasoning = "length", 45
    server.message = {"content": content}
    provider, error = call()
    assert isinstance(error, ProviderIncompleteResponseError)
    assert "output limit of 4096 tokens, 45 of them on reasoning" in str(error)
    assert provider.output_tokens == 50  # the billed tokens are still counted


@pytest.mark.parametrize(
    ("finish_reason", "message", "expected"),
    [
        ("content_filter", {"content": None}, ProviderIncompleteResponseError),
        ("stop", {"content": None, "refusal": "I cannot."}, ProviderIncompleteResponseError),
        ("stop", {"content": None}, ProviderIncompleteResponseError),
        ("stop", {"content": '{"unexpected": 1}'}, ProviderInvalidResponseError),
        ("stop", {"content": "not json"}, ProviderInvalidResponseError),
    ],
)
def test_unusable_answers(server, finish_reason, message, expected):
    server.finish_reason, server.message = finish_reason, message
    assert isinstance(call()[1], expected)


def test_errors_and_logs_hold_no_key_document_or_response_text(server, caplog):
    caplog.set_level("DEBUG", logger="app")
    server.status = 400
    error = call()[1]
    assert type(error) is ProviderRequestError
    assert str(error) == "OpenAI API error (status 400)."
    server.status, server.reasoning = 200, 7
    call()
    assert "7 reasoning tokens" in caplog.text
    for secret in (KEY, "doc text", "rules", "library"):
        assert secret not in caplog.text


def test_a_model_without_a_known_price_must_be_given_one():
    with pytest.raises(ValueError, match="No price is known"):
        make_settings(openai_model="some-new-model")
    settings = make_settings(
        openai_model="some-new-model", openai_input_price=1, openai_output_price=2
    )
    assert settings.openai_output_price == 2
