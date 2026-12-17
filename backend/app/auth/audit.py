"""Append-only audit events.

``record_event`` only adds the row to the caller's transaction. It never
commits, so an audit event exists if and only if the action it describes was
committed with it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent
from app.models.types import utcnow

# Audit details must never carry secrets or document content.
_FORBIDDEN_DETAIL_FRAGMENTS = ("password", "token", "secret", "raw_text", "cookie")


def _check_details(details: dict[str, Any] | None) -> None:
    if not details:
        return
    for key in details:
        lowered = str(key).lower()
        if any(fragment in lowered for fragment in _FORBIDDEN_DETAIL_FRAGMENTS):
            raise ValueError(f"Audit detail key {key!r} is not allowed")


def record_event(
    session: Session,
    *,
    actor: str,
    action: str,
    target_type: str | None = None,
    target_id: str | int | None = None,
    details: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    if not actor or not action:
        raise ValueError("actor and action are required")
    _check_details(details)
    event = AuditEvent(
        occurred_at=occurred_at or utcnow(),
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=None if target_id is None else str(target_id),
        details=details or None,
    )
    session.add(event)
    return event
