"""Shared builders for Phase 1D.6 auth tests. Not collected as tests."""

from __future__ import annotations

import hashlib
from datetime import datetime
from itertools import count

from app.auth.users import create_user
from app.core.config import Settings
from app.models import Document, User

TEST_ORIGIN = "http://localhost:3000"
PASSWORD_A = "correct horse battery A"
PASSWORD_B = "correct horse battery B"

_counter = count(1)


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def make_user(db, email: str = "a@example.test", password: str = PASSWORD_A) -> User:
    user = create_user(db, email=email, password=password, actor="test")
    db.commit()
    return user


def make_document(
    db,
    *,
    owner_id: int | None = None,
    content: bytes | None = None,
    filename: str | None = None,
    source_url: str | None = "upload",
) -> Document:
    n = next(_counter)
    content = content if content is not None else f"document {n}".encode()
    now = datetime.now()
    doc = Document(
        filename=filename or f"doc-{n}.txt",
        source_url=source_url,
        ingested_at=now,
        raw_text=content.decode(errors="ignore"),
        word_count=2,
        page_count=None,
        status="ready",
        storage_key=f"test/{n}.txt",
        content_type="text/plain",
        byte_size=len(content),
        content_hash=hashlib.sha256(content).hexdigest(),
        error_message=None,
        updated_at=now,
        owner_id=owner_id,
    )
    db.add(doc)
    db.commit()
    return doc


def login_test_client(test_client, email: str, password: str):
    """Log in through the real endpoint and attach Origin + CSRF headers."""
    response = test_client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": TEST_ORIGIN},
    )
    assert response.status_code == 200, response.text
    test_client.headers.update(
        {"Origin": TEST_ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}
    )
    test_client.user_id = response.json()["user"]["id"]
    return test_client
