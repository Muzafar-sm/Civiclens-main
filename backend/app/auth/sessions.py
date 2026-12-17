"""Opaque server-side sessions.

The cookie carries a 256-bit random token. Only its SHA-256 is stored, so a
database read does not yield a usable cookie. Functions here never commit;
the caller owns the transaction.

A session is valid only while all of these hold:
* the row exists and ``revoked_at`` is NULL;
* ``now < expires_at`` (absolute lifetime, never extended);
* ``now < last_seen_at + idle timeout``;
* the owning user is active (checked on every request, independent of
  revocation, so a missed revocation still fails closed).
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import User, UserSession
from app.models.types import utcnow

TOKEN_BYTES = 32
# last_seen_at is written at most this often per session.
TOUCH_INTERVAL = timedelta(seconds=60)
MAX_USER_AGENT_LENGTH = 256
# Token format guard: token_urlsafe(32) yields 43 chars. Reject absurd input
# before hashing so oversized cookies cannot cost anything.
_MAX_TOKEN_LENGTH = 128

REVOKE_LOGOUT = "logout"
REVOKE_SUPERSEDED = "superseded"
REVOKE_DEACTIVATED = "deactivated"
REVOKE_PASSWORD_RESET = "password_reset"
REVOKE_ADMIN = "admin"


@dataclass(frozen=True)
class NewSession:
    token: str  # raw cookie value: return to the client once, never store
    session: UserSession


@dataclass(frozen=True)
class ResolvedSession:
    session: UserSession
    user: User
    # True when last_seen_at was written and the caller must commit.
    touched: bool = False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _clean_user_agent(user_agent: str | None) -> str | None:
    if not user_agent:
        return None
    cleaned = "".join(ch for ch in user_agent if ch.isprintable())
    return cleaned[:MAX_USER_AGENT_LENGTH] or None


def create_session(
    db: Session,
    user: User,
    settings: Settings,
    *,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> NewSession:
    now = now or utcnow()
    token = secrets.token_urlsafe(TOKEN_BYTES)
    row = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_token=secrets.token_urlsafe(TOKEN_BYTES),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_absolute_hours),
        revoked_at=None,
        revoke_reason=None,
        user_agent=_clean_user_agent(user_agent),
    )
    db.add(row)
    db.flush()
    return NewSession(token=token, session=row)


def _is_usable_token(token: str | None) -> bool:
    return bool(token) and len(token) <= _MAX_TOKEN_LENGTH


def find_session_by_token(db: Session, token: str | None) -> UserSession | None:
    """Look up a session row by raw token without validating it."""
    if not _is_usable_token(token):
        return None
    return db.execute(
        select(UserSession).where(UserSession.token_hash == hash_token(token))
    ).scalar_one_or_none()


def resolve_session(
    db: Session,
    token: str | None,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> ResolvedSession | None:
    """Return the session and user if the token is currently valid, else None.

    Refreshes ``last_seen_at`` (at most once per ``TOUCH_INTERVAL``) using a
    conditional UPDATE that cannot resurrect a concurrently revoked session.
    """
    if not _is_usable_token(token):
        return None
    now = now or utcnow()
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == hash_token(token))
    ).first()
    if row is None:
        return None
    session_row, user = row
    if session_row.revoked_at is not None:
        return None
    if now >= session_row.expires_at:
        return None
    if now >= session_row.last_seen_at + timedelta(minutes=settings.session_idle_minutes):
        return None
    if not user.is_active:
        return None

    touched = False
    if now - session_row.last_seen_at >= TOUCH_INTERVAL:
        result = db.execute(
            update(UserSession)
            .where(UserSession.id == session_row.id, UserSession.revoked_at.is_(None))
            .values(last_seen_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            return None
        db.refresh(session_row)
        touched = True
    return ResolvedSession(session=session_row, user=user, touched=touched)


def revoke_session(
    db: Session,
    session_id: int,
    reason: str,
    *,
    now: datetime | None = None,
) -> bool:
    """Revoke one session. Returns False if it was already revoked."""
    result = db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now or utcnow(), revoke_reason=reason)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def revoke_user_sessions(
    db: Session,
    user_id: int,
    reason: str,
    *,
    now: datetime | None = None,
) -> int:
    """Revoke every still-active session for a user. Returns the count."""
    result = db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now or utcnow(), revoke_reason=reason)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def count_active_sessions(
    db: Session, user_id: int, *, now: datetime | None = None
) -> int:
    now = now or utcnow()
    return int(
        db.execute(
            select(func.count())
            .select_from(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
        ).scalar_one()
    )


def purge_sessions(db: Session, *, older_than: datetime) -> int:
    """Hard-delete sessions that expired or were revoked before ``older_than``."""
    result = db.execute(
        delete(UserSession)
        .where(
            or_(
                UserSession.expires_at < older_than,
                UserSession.revoked_at < older_than,
            )
        )
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)
