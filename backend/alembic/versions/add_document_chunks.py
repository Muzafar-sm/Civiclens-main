"""add document_chunks for keyword search

Revision ID: add_document_chunks
Revises: add_insight_job_queue
Create Date: 2026-12-24

Phase 1E. Adds one table and one unique constraint; existing rows are not
changed. Documents uploaded earlier are not searchable until
``python -m app.cli documents index`` has run.

The foreign key covers (document_id, owner_id), so a chunk can never belong to
a different user than its document, and it is deleted with the document.
PostgreSQL computes ``tsv``, so it cannot disagree with the text.

Downgrade drops only the chunks. They can be rebuilt from the documents.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_document_chunks"
down_revision: Union[str, None] = "add_insight_job_queue"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of app.services.search.NORMALIZE at this revision. Changing how
# text is normalised needs a new migration that rebuilds the column.
_NORMALIZED = r"""regexp_replace(regexp_replace(regexp_replace(
    translate({}, '०१२३४५६७८९', '0123456789'),
    '(\d),(?=(?:\d{{2,3}},)*\d{{3}}(?!\d))', '\1', 'g'),
    '(\w)[-/–](?=\d)', '\1 ', 'g'),
    '(\D)\.(?=\d)', '\1. ', 'g')"""


def upgrade() -> None:
    op.create_unique_constraint("uq_documents_id_owner", "documents", ["id", "owner_id"])
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("search_config", postgresql.REGCONFIG(), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector(search_config, "
                + _NORMALIZED.format("coalesce(heading, '')")
                + "), 'A') || to_tsvector(search_config, "
                + _NORMALIZED.format("body")
                + ")",
                persisted=True,
            ),
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "owner_id"],
            ["documents.id", "documents.owner_id"],
            name="fk_document_chunks_document_owner",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_document_chunks_ordinal"),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name="ck_document_chunks_range"
        ),
    )
    op.create_index("ix_document_chunks_owner", "document_chunks", ["owner_id", "document_id"])
    op.create_index("ix_document_chunks_tsv", "document_chunks", ["tsv"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_table("document_chunks")
    op.drop_constraint("uq_documents_id_owner", "documents", type_="unique")
