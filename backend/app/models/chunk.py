"""Searchable passages of a document (Phase 1E)."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    FetchedValue,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import REGCONFIG, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        # Both columns, so a chunk cannot name another owner than its document.
        ForeignKeyConstraint(
            ["document_id", "owner_id"],
            ["documents.id", "documents.owner_id"],
            name="fk_document_chunks_document_owner",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        UniqueConstraint("document_id", "ordinal", name="uq_document_chunks_ordinal"),
        CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name="ck_document_chunks_range"
        ),
        Index("ix_document_chunks_owner", "owner_id", "document_id"),
        Index("ix_document_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"), Identity(), primary_key=True
    )
    document_id: Mapped[int] = mapped_column(Integer, nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    # Range in documents.raw_text: raw_text[char_start:char_end] == body.
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    search_config: Mapped[str] = mapped_column(
        REGCONFIG().with_variant(Text(), "sqlite"), nullable=False
    )
    # Computed by PostgreSQL; the expression is in the add_document_chunks migration.
    tsv: Mapped[str | None] = mapped_column(
        TSVECTOR().with_variant(Text(), "sqlite"), FetchedValue(), nullable=True
    )
