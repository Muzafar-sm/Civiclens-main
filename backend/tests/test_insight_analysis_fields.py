"""ORM compatibility for insight analysis columns. Uses isolated SQLite."""

from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
import app.models  # noqa: F401
from app.models import Document, Insight


def _session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, Session()


def test_pipeline_style_insight_insert_without_new_fields():
    engine, session = _session()
    try:
        now = datetime.now()
        doc = Document(
            filename="minutes.pdf",
            source_url="local",
            ingested_at=now,
            raw_text="text",
            word_count=1,
            page_count=1,
            status="ready",
            storage_key="pipeline/abc/minutes.txt",
            content_type="text/plain",
            byte_size=4,
            content_hash="abcd",
            error_message=None,
            updated_at=now,
        )
        session.add(doc)
        session.flush()
        insight = Insight(
            document_id=doc.id,
            summary="Pipeline summary",
            sentiment_label="neutral",
            sentiment_score=0.0,
            model_name="pipeline",
            generated_at=now,
        )
        session.add(insight)
        session.commit()

        loaded = session.get(Insight, insight.id)
        assert loaded is not None
        assert loaded.summary == "Pipeline summary"
        assert loaded.result_json is None
        assert loaded.analysis_status is None
        assert loaded.provider is None
        assert loaded.prompt_version is None
        assert loaded.input_hash is None
        assert loaded.error_message is None
        assert loaded.completed_at is None
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_multiple_insights_per_document_allowed():
    engine, session = _session()
    try:
        now = datetime.now()
        doc = Document(
            filename="bill.txt",
            source_url="upload",
            ingested_at=now,
            raw_text="text",
            word_count=1,
            page_count=None,
            status="ready",
            storage_key="uuid/bill.txt",
            content_type="text/plain",
            byte_size=4,
            content_hash="hash",
            error_message=None,
            updated_at=now,
        )
        session.add(doc)
        session.flush()
        session.add_all(
            [
                Insight(
                    document_id=doc.id,
                    summary="first",
                    sentiment_label=None,
                    sentiment_score=None,
                    model_name="gpt-4o-mini",
                    generated_at=now,
                    analysis_status="completed",
                    provider="openai",
                    result_json={"executive_summary": "first"},
                ),
                Insight(
                    document_id=doc.id,
                    summary="second",
                    sentiment_label=None,
                    sentiment_score=None,
                    model_name="gpt-4o-mini",
                    generated_at=now,
                    analysis_status="completed",
                    provider="openai",
                    result_json={"executive_summary": "second"},
                ),
            ]
        )
        session.commit()
        rows = session.query(Insight).filter_by(document_id=doc.id).all()
        assert len(rows) == 2
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_orm_exposes_new_insight_columns():
    table = Insight.__table__
    for name in (
        "result_json",
        "analysis_status",
        "provider",
        "prompt_version",
        "input_hash",
        "error_message",
        "completed_at",
    ):
        assert name in table.c
        assert table.c[name].nullable is True
    index_names = {index.name for index in table.indexes}
    assert "idx_insights_document_id" in index_names
    assert "idx_insights_document_id_generated_at" in index_names
