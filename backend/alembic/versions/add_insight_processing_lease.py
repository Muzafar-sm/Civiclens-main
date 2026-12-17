"""add insights.lease_expires_at processing lease

Revision ID: add_insight_processing_lease
Revises: add_users_sessions_ownership
Create Date: 2026-12-17

Phase 1D.6 Stage 4. Additive only: one nullable TIMESTAMP WITH TIME ZONE
column. No backfill. Rows already 'processing' keep NULL and are never
recovered automatically (admin CLI --include-unleased only). Legacy pipeline
insights (analysis_status NULL) are untouched.

Downgrade drops only the lease column; no Insight row or status changes.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_insight_processing_lease"
down_revision: Union[str, None] = "add_users_sessions_ownership"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "insights",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("insights", "lease_expires_at")
