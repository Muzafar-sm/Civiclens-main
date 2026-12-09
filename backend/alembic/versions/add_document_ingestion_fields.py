"""add document ingestion fields

Revision ID: add_document_ingestion_fields
Revises: initial_schema
Create Date: 2026-12-07

Adds persistence metadata for Phase 1C.1. Existing rows (for example from the
pipeline) are backfilled before NOT NULL constraints are applied so an
already-populated database can upgrade safely.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_document_ingestion_fields"
down_revision: Union[str, None] = "initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("status", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("storage_key", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("content_type", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("byte_size", sa.Integer(), nullable=True))
    op.add_column("documents", sa.Column("content_hash", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
    )

    # Legacy rows have no uploaded file. Give them stable placeholder keys and
    # treat pipeline-loaded text as already ready. Placeholder hashes are not
    # real SHA-256 digests; new uploads always write a real digest.
    op.execute(
        """
        UPDATE documents
        SET
            status = 'ready',
            storage_key = 'legacy/' || id::text || '/' ||
                replace(replace(coalesce(filename, 'document'), '/', '_'), '\\', '_'),
            byte_size = 0,
            content_hash = 'legacy-unhashed-' || id::text,
            updated_at = ingested_at
        WHERE status IS NULL
           OR storage_key IS NULL
           OR byte_size IS NULL
           OR content_hash IS NULL
           OR updated_at IS NULL
        """
    )

    op.alter_column("documents", "status", existing_type=sa.Text(), nullable=False)
    op.alter_column("documents", "storage_key", existing_type=sa.Text(), nullable=False)
    op.alter_column("documents", "byte_size", existing_type=sa.Integer(), nullable=False)
    op.alter_column("documents", "content_hash", existing_type=sa.Text(), nullable=False)
    op.alter_column(
        "documents",
        "updated_at",
        existing_type=sa.DateTime(timezone=False),
        nullable=False,
    )

    op.create_index(
        "ix_documents_storage_key",
        "documents",
        ["storage_key"],
        unique=True,
    )
    op.create_index(
        "idx_documents_content_hash",
        "documents",
        ["content_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_documents_content_hash", table_name="documents")
    op.drop_index("ix_documents_storage_key", table_name="documents")
    op.drop_column("documents", "updated_at")
    op.drop_column("documents", "error_message")
    op.drop_column("documents", "content_hash")
    op.drop_column("documents", "byte_size")
    op.drop_column("documents", "content_type")
    op.drop_column("documents", "storage_key")
    op.drop_column("documents", "status")
