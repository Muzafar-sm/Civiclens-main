"""Account administration used by the admin CLI.

Nothing here commits: each CLI command wraps one call in one transaction so
that, for example, deactivation and session revocation land together or not
at all, together with their audit events.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.audit import record_event
from app.auth.exceptions import UserExistsError, UserNotFoundError
from app.auth.passwords import hash_password, normalize_email, validate_password_policy
from app.auth.sessions import (
    REVOKE_ADMIN,
    REVOKE_DEACTIVATED,
    REVOKE_PASSWORD_RESET,
    revoke_user_sessions,
)
from app.models import User
from app.models.types import utcnow


def get_user_by_email(db: Session, email: str) -> User | None:
    normalized = normalize_email(email)
    return db.execute(select(User).where(User.email == normalized)).scalar_one_or_none()


def require_user(db: Session, email: str) -> User:
    user = get_user_by_email(db, email)
    if user is None:
        raise UserNotFoundError("No user with that email")
    return user


def create_user(
    db: Session,
    *,
    email: str,
    password: str,
    actor: str,
    now: datetime | None = None,
) -> User:
    now = now or utcnow()
    normalized = normalize_email(email)
    validate_password_policy(password, normalized)
    if db.execute(select(User.id).where(User.email == normalized)).first():
        raise UserExistsError("A user with that email already exists")
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        is_active=True,
        created_at=now,
        updated_at=now,
        password_changed_at=now,
        deactivated_at=None,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:  # concurrent create with the same email
        raise UserExistsError("A user with that email already exists") from exc
    record_event(
        db,
        actor=actor,
        action="user.create",
        target_type="user",
        target_id=user.id,
        details={"email": normalized},
        occurred_at=now,
    )
    return user


def deactivate_user(
    db: Session, user: User, *, actor: str, now: datetime | None = None
) -> int:
    """Deactivate and revoke all sessions. Returns the revoked session count."""
    now = now or utcnow()
    if user.is_active:
        user.is_active = False
        user.deactivated_at = now
        user.updated_at = now
    revoked = revoke_user_sessions(db, user.id, REVOKE_DEACTIVATED, now=now)
    record_event(
        db,
        actor=actor,
        action="user.deactivate",
        target_type="user",
        target_id=user.id,
        details={"revoked_sessions": revoked},
        occurred_at=now,
    )
    db.flush()
    return revoked


def activate_user(
    db: Session, user: User, *, actor: str, now: datetime | None = None
) -> None:
    now = now or utcnow()
    user.is_active = True
    user.deactivated_at = None
    user.updated_at = now
    record_event(
        db,
        actor=actor,
        action="user.activate",
        target_type="user",
        target_id=user.id,
        occurred_at=now,
    )
    db.flush()


def reset_password(
    db: Session,
    user: User,
    *,
    new_password: str,
    actor: str,
    now: datetime | None = None,
) -> int:
    """Set a new password and revoke all sessions. Returns the revoked count."""
    now = now or utcnow()
    validate_password_policy(new_password, user.email)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = now
    user.updated_at = now
    revoked = revoke_user_sessions(db, user.id, REVOKE_PASSWORD_RESET, now=now)
    record_event(
        db,
        actor=actor,
        action="user.reset_password",
        target_type="user",
        target_id=user.id,
        details={"revoked_sessions": revoked},
        occurred_at=now,
    )
    db.flush()
    return revoked


def admin_revoke_sessions(
    db: Session, user: User, *, actor: str, now: datetime | None = None
) -> int:
    now = now or utcnow()
    revoked = revoke_user_sessions(db, user.id, REVOKE_ADMIN, now=now)
    record_event(
        db,
        actor=actor,
        action="user.revoke_sessions",
        target_type="user",
        target_id=user.id,
        details={"revoked_sessions": revoked},
        occurred_at=now,
    )
    return revoked
