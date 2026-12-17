"""add insights processing unique index

Revision ID: add_insights_processing_unique
Revises: add_insight_analysis_fields
Create Date: 2026-12-10

Enforces at most one Insight with analysis_status='processing' per document.
Required for concurrent analyze requests without holding a DB transaction open
during provider calls. Existing completed/failed/legacy rows are unaffected.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_insights_processing_unique"
down_revision: Union[str, None] = "add_insight_analysis_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_insights_one_processing_per_document",
        "insights",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("analysis_status = 'processing'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_insights_one_processing_per_document",
        table_name="insights",
    )
