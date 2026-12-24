import io
import logging

from app.core.logging import SafeFormatter
from app.database import get_engine


def test_exception_message_is_withheld_but_location_is_kept():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SafeFormatter())
    logger = logging.getLogger("test.safe")
    logger.propagate = False
    logger.addHandler(handler)
    text = " ".join(["confidential", "sentence"])  # not a literal on the raise line
    try:
        raise ValueError(text)
    except ValueError:
        logger.exception("Extraction failed")
    out = stream.getvalue()
    assert "confidential" not in out
    assert "ValueError" in out and "test_logging.py" in out


def test_engine_hides_statement_parameters(monkeypatch):
    monkeypatch.setattr("app.database._engine", None)  # restored after the test
    assert get_engine().hide_parameters is True


def test_requests_get_an_id_and_a_log_line_without_the_query(anon_client, caplog):
    caplog.set_level("INFO", logger="app.request")
    response = anon_client.get("/api/documents?secret=1", headers={"X-Request-ID": "trace-12345"})
    assert response.headers["x-request-id"] == "trace-12345"
    assert "GET /api/documents 401" in caplog.text and "secret" not in caplog.text
    forged = anon_client.get("/api/documents", headers={"X-Request-ID": "bad id\"}"})
    assert len(forged.headers["x-request-id"]) == 32
