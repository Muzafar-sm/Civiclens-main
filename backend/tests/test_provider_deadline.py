"""Hard wall-clock deadline per provider call (Phase 1D.6 Stage 4).

Uses a local 127.0.0.1 server that trickles bytes slowly enough to never trip
httpx's per-operation read timeout. No OpenAI traffic: OPENAI_BASE_URL points
at the local server and the key is a placeholder.
"""

import socket
import threading
import time

import pytest
from pydantic import ValidationError

from app.ai.providers.base import AnalysisRequest, ProviderTimeoutError
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from app.core.config import LEASE_SAFETY_MARGIN_SECONDS, Settings


@pytest.fixture
def trickle_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    sock.settimeout(30)
    state = {"connections": 0, "stop": threading.Event()}

    def serve():
        while not state["stop"].is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            state["connections"] += 1
            try:
                conn.recv(65536)
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    b"Content-Length: 100000\r\n\r\n"
                )
                while not state["stop"].is_set():
                    conn.sendall(b" ")
                    time.sleep(0.1)
            except OSError:
                pass
            finally:
                conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{sock.getsockname()[1]}/v1", state
    state["stop"].set()
    sock.close()


def _settings(**overrides):
    values = dict(
        _env_file=None,
        openai_api_key="placeholder-not-a-real-key",
        # Per-operation timeout (1.0s) never trips: a byte arrives every 0.1s.
        # It must be below the deadline (startup validation).
        openai_timeout=1.0,
        openai_call_deadline_seconds=1.5,
        analysis_lease_seconds=120,
    )
    values.update(overrides)
    return Settings(**values)


def test_total_deadline_aborts_a_trickling_call(trickle_server, monkeypatch):
    base_url, state = trickle_server
    monkeypatch.setenv("OPENAI_BASE_URL", base_url)
    provider = OpenAIAnalysisProvider(_settings())

    provider._get_client()  # the first SDK import is slow and is not part of the deadline
    started = time.monotonic()
    with pytest.raises(ProviderTimeoutError, match="total deadline"):
        provider.analyze(AnalysisRequest(text="civic text"))
    elapsed = time.monotonic() - started

    assert 1.4 <= elapsed < 3.0  # aborted by the 1.5s total deadline
    time.sleep(0.5)
    assert state["connections"] == 1  # no automatic retry of the paid call


def test_client_has_retries_disabled(monkeypatch):
    provider = OpenAIAnalysisProvider(_settings())
    assert provider._get_client().max_retries == 0


def test_new_client_after_deadline(trickle_server, monkeypatch):
    base_url, _ = trickle_server
    monkeypatch.setenv("OPENAI_BASE_URL", base_url)
    provider = OpenAIAnalysisProvider(_settings(openai_timeout=0.4,
                                                openai_call_deadline_seconds=0.5,
                                                analysis_lease_seconds=61))
    first = provider._get_client()
    with pytest.raises(ProviderTimeoutError):
        provider.analyze(AnalysisRequest(text="civic text"))
    assert provider._get_client() is not first  # the closed client is not reused


@pytest.mark.parametrize("timeout", [120.0, 150.0])
def test_per_operation_timeout_must_be_below_deadline(timeout):
    with pytest.raises(ValidationError, match="OPENAI_TIMEOUT must be less than"):
        Settings(_env_file=None, openai_timeout=timeout, openai_call_deadline_seconds=120,
                 analysis_lease_seconds=300)
    ok = Settings(_env_file=None, openai_timeout=119.9, openai_call_deadline_seconds=120,
                  analysis_lease_seconds=300)
    assert ok.openai_timeout < ok.openai_call_deadline_seconds


def test_lease_must_exceed_deadline_by_margin():
    with pytest.raises(ValidationError, match="ANALYSIS_LEASE_SECONDS"):
        Settings(_env_file=None, openai_timeout=60, openai_call_deadline_seconds=120,
                 analysis_lease_seconds=179)
    with pytest.raises(ValidationError, match="ANALYSIS_LEASE_SECONDS"):
        Settings(_env_file=None, openai_timeout=60, openai_call_deadline_seconds=120,
                 analysis_lease_seconds=120)
    ok = Settings(_env_file=None, openai_timeout=60, openai_call_deadline_seconds=120,
                 analysis_lease_seconds=180)
    assert ok.analysis_lease_seconds - ok.openai_call_deadline_seconds == LEASE_SAFETY_MARGIN_SECONDS


@pytest.mark.parametrize("field", ["openai_call_deadline_seconds", "analysis_lease_seconds"])
def test_deadline_and_lease_must_be_positive(field):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})


def test_defaults_satisfy_the_lease_relationship():
    settings = Settings(_env_file=None)
    assert settings.openai_timeout == 120
    assert settings.openai_call_deadline_seconds == 180
    assert settings.analysis_lease_seconds == 300
    assert settings.openai_timeout < settings.openai_call_deadline_seconds
    assert (
        settings.analysis_lease_seconds
        >= settings.openai_call_deadline_seconds + LEASE_SAFETY_MARGIN_SECONDS
    )


def _read_request(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        data += conn.recv(65536)
    head, _, rest = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    while len(rest) < length:
        rest += conn.recv(65536)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_rate_limit_and_server_errors_are_not_retried(status, monkeypatch):
    """Documented behaviour: one attempt only; maps to ProviderRequestError (HTTP 502)."""
    from app.ai.providers.base import ProviderRequestError

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    sock.settimeout(5)
    hits = []

    def serve():
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            hits.append(1)
            _read_request(conn)  # unread request bytes would make close() send RST
            body = b'{"error":{"message":"x","type":"x"}}'
            conn.sendall(
                f"HTTP/1.1 {status} Error\r\nContent-Type: application/json\r\n"
                f"Retry-After: 0\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n".encode() + body
            )
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{sock.getsockname()[1]}/v1")
    try:
        provider = OpenAIAnalysisProvider(_settings())
        with pytest.raises(ProviderRequestError, match=f"status {status}"):
            provider.analyze(AnalysisRequest(text="civic text"))
        time.sleep(0.3)
        assert len(hits) == 1
    finally:
        sock.close()
