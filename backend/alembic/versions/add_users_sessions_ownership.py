"""add users, sessions, login throttle, audit events and document ownership

Revision ID: add_users_sessions_ownership
Revises: add_insights_processing_unique
Create Date: 2026-12-15

Phase 1D.6 authentication foundation.

Additive only:
* Creates users, user_sessions, login_throttle and audit_events.
* Adds nullable documents.owner_id (FK users.id, ON DELETE RESTRICT).
* Adds a listing index and a partial unique index on
  (owner_id, content_hash) WHERE owner_id IS NOT NULL.

No backfill. Every pre-existing document keeps owner_id NULL and stays
inaccessible to ordinary users until an operator explicitly assigns it with
the admin CLI. Pre-existing duplicate content hashes are all ownerless, so the
partial unique index cannot fail on existing data.

DOWNGRADE WARNING: downgrade drops documents.owner_id and the four new
tables. All ownership assignments, user accounts, sessions and audit events
are permanently lost. Documents and insights themselves are not touched.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "add_users_sessions_ownership"
down_revision: Union[str, None] = "add_insights_processing_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("password_changed_at"),
        _ts("deactivated_at", nullable=True),
        sa.CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("last_seen_at"),
        _ts("expires_at"),
        _ts("revoked_at", nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_user_sessions_token_hash", "user_sessions", ["token_hash"], unique=True
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])

    op.create_table(
        "login_throttle",
        sa.Column("key_hash", sa.String(length=64), primary_key=True),
        sa.Column(
            "failure_count", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        _ts("window_started_at"),
        _ts("locked_until", nullable=True),
        sa.Column(
            "lockout_count", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        _ts("updated_at"),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _ts("occurred_at"),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=True),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column(
            "details",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
    )
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])
    op.create_index(
        "ix_audit_events_target", "audit_events", ["target_type", "target_id"]
    )

    op.add_column("documents", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_documents_owner_id_users",
        "documents",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_documents_owner_ingested", "documents", ["owner_id", "ingested_at", "id"]
    )
    op.create_index(
        "uq_documents_owner_content_hash",
        "documents",
        ["owner_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )


def downgrade() -> None:
    # Destroys ownership assignments, accounts, sessions and audit history.
    op.drop_index("uq_documents_owner_content_hash", table_name="documents")
    op.drop_index("ix_documents_owner_ingested", table_name="documents")
    op.drop_constraint("fk_documents_owner_id_users", "documents", type_="foreignkey")
    op.drop_column("documents", "owner_id")

    op.drop_index("ix_audit_events_target", table_name="audit_events")
    op.drop_index("ix_audit_events_occurred_at", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("login_throttle")
    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions")
    op.drop_index("ix_user_sessions_token_hash", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
