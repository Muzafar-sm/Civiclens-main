"""initial schema

Revision ID: initial_schema
Revises:
Create Date: 2026-11-27

Reproduces sql/schema.sql. The column types match the shared SQLAlchemy models.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("word_count", sa.Integer(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_documents_ingested_at", "documents", ["ingested_at"], unique=False
    )
    op.create_table(
        "insights",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("sentiment_label", sa.Text(), nullable=True),
        sa.Column("sentiment_score", sa.Float(), nullable=True),
        sa.Column("model_name", sa.Text(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=False), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_insights_document_id", "insights", ["document_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("idx_insights_document_id", table_name="insights")
    op.drop_table("insights")
    op.drop_index("idx_documents_ingested_at", table_name="documents")
    op.drop_table("documents")
