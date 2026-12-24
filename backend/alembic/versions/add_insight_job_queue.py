"""turn insights into a durable analysis job queue

Revision ID: add_insight_job_queue
Revises: add_insight_processing_lease
Create Date: 2026-12-24

Phase 1F. New columns are nullable or have a server default, so existing rows
keep their meaning. ``analysis_status`` gains 'queued' and 'cancelled'. The
one-active-analysis index is widened from 'processing' to 'queued' as well;
no 'queued' row can exist before this revision, so it cannot conflict.

Downgrade marks queued and cancelled rows failed, because the older code does
not know those statuses. No Insight row is deleted.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_insight_job_queue"
down_revision: Union[str, None] = "add_insight_processing_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COUNTERS = ("progress_done", "progress_total", "input_tokens", "output_tokens")


def upgrade() -> None:
    op.add_column(
        "insights",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    for name in _COUNTERS:
        op.add_column("insights", sa.Column(name, sa.Integer(), nullable=True))
    op.create_index(
        "uq_insights_one_active_per_document",
        "insights",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("analysis_status IN ('queued', 'processing')"),
    )
    op.drop_index("uq_insights_one_processing_per_document", table_name="insights")
    op.create_index(
        "ix_insights_queued",
        "insights",
        ["id"],
        postgresql_where=sa.text("analysis_status = 'queued'"),
    )


def downgrade() -> None:
    op.execute(
        "UPDATE insights SET analysis_status = 'failed', completed_at = now(), "
        "error_message = 'Not run: the job queue was removed.' "
        "WHERE analysis_status IN ('queued', 'cancelled')"
    )
    op.drop_index("ix_insights_queued", table_name="insights")
    op.create_index(
        "uq_insights_one_processing_per_document",
        "insights",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("analysis_status = 'processing'"),
    )
    op.drop_index("uq_insights_one_active_per_document", table_name="insights")
    for name in (*reversed(_COUNTERS), "attempts"):
        op.drop_column("insights", name)
