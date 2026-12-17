"""The ask/summary/sentiment placeholder routes were removed (Phase 1D.6).

They returned hard-coded data and ``ask`` ran a local QA model over a fixed
paragraph regardless of the document. These tests keep them from returning.
"""

import pytest


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/documents/1/summary"),
        ("get", "/api/documents/1/sentiment"),
        ("post", "/api/documents/1/ask"),
    ],
)
def test_placeholder_routes_are_gone(client, method, path):
    kwargs = {"json": {"question": "q"}} if method == "post" else {}
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code in (404, 405)


def test_placeholder_routes_absent_from_openapi(client):
    paths = client.app.openapi()["paths"]
    assert not any(p.endswith(("/ask", "/summary", "/sentiment")) for p in paths)
