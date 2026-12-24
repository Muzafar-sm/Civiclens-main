"""Daily limits per user on actions that cost money."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditEvent, User
from app.models.types import utcnow


class DailyLimitError(Exception):
    """The user has used up a daily limit."""


def enforce_daily_limit(
    session: Session, owner_id: int, *, action: str, limit: int, noun: str
) -> None:
    """Count the user's ``action`` audit events of the last 24 hours."""
    # The row lock makes concurrent requests by one user count each other.
    session.execute(select(User.id).where(User.id == owner_id).with_for_update())
    # Audit events, so that deleting something does not refund the limit.
    used = session.execute(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.occurred_at > utcnow() - timedelta(hours=24),
            AuditEvent.action == action,
            AuditEvent.actor == f"user:{owner_id}",
        )
    ).scalar_one()
    if used >= limit:
        session.rollback()
        raise DailyLimitError(f"You have reached the limit of {limit} {noun} in 24 hours.")
