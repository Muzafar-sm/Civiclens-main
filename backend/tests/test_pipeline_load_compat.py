"""Pipeline loader stores a real extracted-text artifact (not a fake key)."""

import hashlib
import importlib.util
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
import app.models  # noqa: F401
from app.models import Document


def _load_pipeline_module():
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "civiclens_pipeline_load_compat",
        repo / "pipeline" / "load.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pipeline_insert_stores_extracted_text_artifact(tmp_path, monkeypatch):
    storage_root = tmp_path / "docs"
    storage_root.mkdir()
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://civiclens_test:civiclens_test@127.0.0.1:1/civiclens_tests",
    )

    from app.core.config import get_settings

    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    load = _load_pipeline_module()

    def fake_session():
        return Session()

    monkeypatch.setattr(load, "get_db_session", fake_session)

    raw_text = "Pipeline extracted civic text."
    load.load_documents_and_insights(
        [{"filename": "source.pdf", "source_url": "local", "ingested_at": datetime.now()}],
        [{"filename": "source.pdf", "raw_text": raw_text, "word_count": 4, "page_count": 1}],
    )

    session = Session()
    try:
        doc = session.query(Document).one()
        assert doc.status == "ready"
        assert doc.content_type == "text/plain"
        assert doc.storage_key.startswith("pipeline/")
        assert doc.storage_key.endswith(".txt")
        expected = raw_text.encode("utf-8")
        assert doc.byte_size == len(expected)
        assert doc.content_hash == hashlib.sha256(expected).hexdigest()
        stored = storage_root.joinpath(*doc.storage_key.split("/"))
        assert stored.is_file()
        assert stored.read_bytes() == expected
    finally:
        session.close()
        get_settings.cache_clear()


def test_pipeline_db_failure_cleans_created_artifact(tmp_path, monkeypatch):
    storage_root = tmp_path / "docs"
    storage_root.mkdir()
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://civiclens_test:civiclens_test@127.0.0.1:1/civiclens_tests",
    )

    from app.core.config import get_settings

    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    load = _load_pipeline_module()

    def fake_session():
        session = Session()

        def boom_commit():
            raise RuntimeError("pipeline commit failed")

        session.commit = boom_commit  # type: ignore[method-assign]
        return session

    monkeypatch.setattr(load, "get_db_session", fake_session)

    try:
        load.load_documents_and_insights(
            [
                {
                    "filename": "source.pdf",
                    "source_url": "local",
                    "ingested_at": datetime.now(),
                }
            ],
            [
                {
                    "filename": "source.pdf",
                    "raw_text": " orphan me ",
                    "word_count": 2,
                    "page_count": 1,
                }
            ],
        )
        assert False, "expected failure"
    except RuntimeError:
        pass

    assert not any(path.is_file() for path in storage_root.rglob("*"))
    get_settings.cache_clear()
