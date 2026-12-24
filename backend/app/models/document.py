"""Tables defined in sql/schema.sql plus ingestion fields from later revisions.

Insights carry no owner column: ownership always resolves through
``insights.document_id -> documents.owner_id``.

These classes describe the database. API responses stay in the route's
Pydantic models and are not these classes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.types import UTCDateTime

# JSONB on PostgreSQL; plain JSON on SQLite test databases.
_InsightJSON = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")

# At most one queued or running analysis per document. Legacy/pipeline rows
# have analysis_status NULL and are unaffected. SQLite tests use sqlite_where.
_ACTIVE_UNIQUE = Index(
    "uq_insights_one_active_per_document",
    "document_id",
    unique=True,
    postgresql_where=text("analysis_status IN ('queued', 'processing')"),
    sqlite_where=text("analysis_status IN ('queued', 'processing')"),
)


# Per-owner duplicate detection (Phase 1D.6). Ownerless legacy/ETL rows are
# excluded so pre-existing duplicate hashes never block the migration.
_OWNER_CONTENT_UNIQUE = Index(
    "uq_documents_owner_content_hash",
    "owner_id",
    "content_hash",
    unique=True,
    postgresql_where=text("owner_id IS NOT NULL"),
    sqlite_where=text("owner_id IS NOT NULL"),
)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("idx_documents_ingested_at", "ingested_at"),
        Index("idx_documents_content_hash", "content_hash"),
        Index("ix_documents_storage_key", "storage_key", unique=True),
        Index("ix_documents_owner_ingested", "owner_id", "ingested_at", "id"),
        _OWNER_CONTENT_UNIQUE,
        # Target of the document_chunks foreign key.
        UniqueConstraint("id", "owner_id", name="uq_documents_id_owner"),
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
    # NULL means unowned (legacy upload or ETL). Unowned rows are invisible to
    # every user until an operator assigns them through the admin CLI.
    owner_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT", name="fk_documents_owner_id_users"), nullable=True
    )

    insights: Mapped[list["Insight"]] = relationship(back_populates="document")


class Insight(Base):
    __tablename__ = "insights"
    __table_args__ = (
        Index("idx_insights_document_id", "document_id"),
        Index("idx_insights_document_id_generated_at", "document_id", "generated_at"),
        _ACTIVE_UNIQUE,
        Index(
            "ix_insights_queued",
            "id",
            postgresql_where=text("analysis_status = 'queued'"),
            sqlite_where=text("analysis_status = 'queued'"),
        ),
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
    # Phase 1D.6 processing lease (database clock, UTC). NULL on legacy rows
    # and on rows created before the lease migration.
    lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    # Phase 1F job state. ``attempts`` is also the fencing token: a worker may
    # write only while the row still carries the attempt number it claimed.
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    progress_done: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    document: Mapped[Document] = relationship(back_populates="insights")
