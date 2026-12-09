"""add insight analysis fields

Revision ID: add_insight_analysis_fields
Revises: add_document_ingestion_fields
Create Date: 2026-12-09

Extends insights for Phase 1D.1 structured analysis metadata. Existing pipeline
rows stay valid: all new columns are nullable and are not backfilled with
analysis status defaults.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_insight_analysis_fields"
down_revision: Union[str, None] = "add_document_ingestion_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "insights",
        sa.Column("result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("insights", sa.Column("analysis_status", sa.String(), nullable=True))
    op.add_column("insights", sa.Column("provider", sa.String(), nullable=True))
    op.add_column("insights", sa.Column("prompt_version", sa.String(), nullable=True))
    op.add_column("insights", sa.Column("input_hash", sa.String(length=64), nullable=True))
    op.add_column("insights", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column(
        "insights",
        sa.Column("completed_at", sa.DateTime(timezone=False), nullable=True),
    )

    # Supports "latest insight for document" ordering without scanning all rows.
    # document_id alone is already indexed; this composite is for generated_at sort.
    op.create_index(
        "idx_insights_document_id_generated_at",
        "insights",
        ["document_id", "generated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_insights_document_id_generated_at", table_name="insights")
    op.drop_column("insights", "completed_at")
    op.drop_column("insights", "error_message")
    op.drop_column("insights", "input_hash")
    op.drop_column("insights", "prompt_version")
    op.drop_column("insights", "provider")
    op.drop_column("insights", "analysis_status")
    op.drop_column("insights", "result_json")
