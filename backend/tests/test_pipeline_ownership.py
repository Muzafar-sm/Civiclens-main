"""ETL loader never matches or overwrites user-owned documents (Phase 1D.6).

The pre-1D.6 loader matched on ``filename`` alone, so a pipeline run could
overwrite ``raw_text`` of a user's upload that happened to share a filename.
"""

from __future__ import annotations

import hashlib
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base
from app.models import Document
from tests.auth_helpers import make_user

FILENAME = "minutes.pdf"


def _load_module():
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "civiclens_pipeline_load_ownership", repo / "pipeline" / "load.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(tmp_path, monkeypatch):
    storage_root = tmp_path / "docs"
    storage_root.mkdir()
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    load = _load_module()
    monkeypatch.setattr(load, "get_db_session", lambda: Session())
    yield load, Session, storage_root
    get_settings.cache_clear()
    engine.dispose()


def _doc(session, *, owner_id, source_url, storage_key, raw_text="original user text"):
    now = datetime.now()
    data = raw_text.encode()
    doc = Document(
        filename=FILENAME,
        source_url=source_url,
        ingested_at=now,
        raw_text=raw_text,
        word_count=3,
        page_count=1,
        status="ready",
        storage_key=storage_key,
        content_type="text/plain",
        byte_size=len(data),
        content_hash=hashlib.sha256(data + storage_key.encode()).hexdigest(),
        error_message=None,
        updated_at=now,
        owner_id=owner_id,
    )
    session.add(doc)
    session.commit()
    return doc.id


def _run(load, text="pipeline replacement text", source="https://council.example/m.pdf"):
    load.load_documents_and_insights(
        [{"filename": FILENAME, "source_url": source, "ingested_at": datetime.now()}],
        [{"filename": FILENAME, "raw_text": text, "word_count": 3, "page_count": 1}],
    )


def _rows(Session):
    with Session() as s:
        return {d.id: (d.owner_id, d.source_url, d.raw_text) for d in s.query(Document).all()}


def test_user_upload_with_same_filename_is_never_overwritten(env):
    load, Session, _ = env
    with Session() as s:
        owner_id = make_user(s, "u@example.test").id
        user_doc = _doc(s, owner_id=owner_id, source_url="upload",
                        storage_key="0f6c1c2e/minutes.pdf")

    _run(load)

    rows = _rows(Session)
    assert rows[user_doc] == (owner_id, "upload", "original user text")
    new = [i for i in rows if i != user_doc]
    assert len(new) == 1
    assert rows[new[0]][0] is None  # new ETL row is ownerless
    assert rows[new[0]][2] == "pipeline replacement text"


def test_assigned_legacy_pipeline_document_is_not_updated(env):
    load, Session, _ = env
    with Session() as s:
        owner = make_user(s, "u@example.test")
        assigned = _doc(s, owner_id=owner.id, source_url="https://council.example/m.pdf",
                        storage_key=f"legacy/7/{FILENAME}")
    _run(load)
    rows = _rows(Session)
    assert rows[assigned][2] == "original user text"
    assert len(rows) == 2


def test_ownerless_api_upload_is_not_treated_as_pipeline(env):
    load, Session, _ = env
    with Session() as s:
        legacy_upload = _doc(s, owner_id=None, source_url="upload",
                             storage_key="5b0a/minutes.pdf")
    _run(load)
    rows = _rows(Session)
    assert rows[legacy_upload] == (None, "upload", "original user text")
    assert len(rows) == 2


def test_null_source_url_legacy_pipeline_row_is_updated_not_duplicated(env):
    """SQL NULL semantics: NULL <> 'upload' is not true, so IS NULL is explicit."""
    load, Session, _ = env
    with Session() as s:
        legacy = _doc(s, owner_id=None, source_url=None,
                      storage_key=f"legacy/3/{FILENAME}", raw_text="old etl text")
    _run(load)
    rows = _rows(Session)
    assert len(rows) == 1
    assert rows[legacy][0] is None
    assert rows[legacy][2] == "pipeline replacement text"


def test_ownerless_pipeline_row_is_updated_in_place(env):
    load, Session, _ = env
    _run(load, text="first run")
    _run(load, text="second run")
    rows = _rows(Session)
    assert len(rows) == 1
    (owner_id, _, text), = rows.values()
    assert owner_id is None and text == "second run"


def test_upload_key_namespace_is_never_matched(env):
    """Even an ownerless non-upload source with an upload-shaped key is skipped."""
    load, Session, _ = env
    with Session() as s:
        odd = _doc(s, owner_id=None, source_url="https://x.example/m.pdf",
                   storage_key="1d2e3f/minutes.pdf")
    _run(load)
    rows = _rows(Session)
    assert rows[odd][2] == "original user text"
    assert len(rows) == 2


def test_oldest_ownerless_pipeline_row_wins_deterministically(env):
    load, Session, _ = env
    with Session() as s:
        first = _doc(s, owner_id=None, source_url=None,
                     storage_key=f"legacy/1/{FILENAME}", raw_text="a")
        second = _doc(s, owner_id=None, source_url="local",
                      storage_key=f"pipeline/x/{FILENAME}", raw_text="b")
    _run(load)
    rows = _rows(Session)
    assert rows[first][2] == "pipeline replacement text"
    assert rows[second][2] == "b"


def test_reserved_upload_source_is_rejected_before_any_write(env):
    load, Session, storage_root = env
    with pytest.raises(ValueError, match="reserved for API uploads"):
        _run(load, source="upload")
    assert _rows(Session) == {}
    assert not any(p.is_file() for p in storage_root.rglob("*"))
