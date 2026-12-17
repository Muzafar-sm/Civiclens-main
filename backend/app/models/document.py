"""Tables defined in sql/schema.sql plus ingestion fields from later revisions.

These classes describe the database. API responses stay in the route's
Pydantic models and are not these classes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

# JSONB on PostgreSQL; plain JSON on SQLite test databases.
_InsightJSON = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")

# At most one in-flight analysis per document. Legacy/pipeline rows have
# analysis_status NULL and are unaffected. SQLite tests use sqlite_where.
_PROCESSING_UNIQUE = Index(
    "uq_insights_one_processing_per_document",
    "document_id",
    unique=True,
    postgresql_where=text("analysis_status = 'processing'"),
    sqlite_where=text("analysis_status = 'processing'"),
)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("idx_documents_ingested_at", "ingested_at"),
        Index("idx_documents_content_hash", "content_hash"),
        Index("ix_documents_storage_key", "storage_key", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    word_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    status: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)

    insights: Mapped[list["Insight"]] = relationship(back_populates="document")


class Insight(Base):
    __tablename__ = "insights"
    __table_args__ = (
        Index("idx_insights_document_id", "document_id"),
        Index("idx_insights_document_id_generated_at", "document_id", "generated_at"),
        _PROCESSING_UNIQUE,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("documents.id"), nullable=False
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)

    result_json: Mapped[dict[str, Any] | None] = mapped_column(_InsightJSON, nullable=True)
    analysis_status: Mapped[str | None] = mapped_column(String(), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False), nullable=True
    )

    document: Mapped[Document] = relationship(back_populates="insights")
