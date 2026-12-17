"""Login and logout orchestration (used by the auth endpoints in a later step).

``login`` is the one function in this package that commits on failure:
throttle counters must persist even though the login is rejected.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import throttle
from app.auth.audit import record_event
from app.auth.exceptions import (
    InvalidCredentialsError,
    InvalidEmailError,
    LoginThrottledError,
)
from app.auth.passwords import (
    MAX_PASSWORD_LENGTH,
    hash_password,
    needs_rehash,
    normalize_email,
    verify_dummy_password,
    verify_password,
)
from app.auth.sessions import (
    REVOKE_LOGOUT,
    REVOKE_SUPERSEDED,
    NewSession,
    create_session,
    find_session_by_token,
    revoke_session,
)
from app.core.config import Settings
from app.models import User
from app.models.types import utcnow

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginResult:
    user: User
    new_session: NewSession


def _throttle_keys(
    email_for_key: str, client_ip: str | None, settings: Settings
) -> list[throttle.ThrottleKey]:
    keys = [throttle.email_key(email_for_key, settings)]
    if client_ip:
        keys.append(throttle.ip_key(client_ip, settings))
    return keys


def login(
    db: Session,
    *,
    email: str,
    password: str,
    settings: Settings,
    client_ip: str | None,
    user_agent: str | None = None,
    presented_token: str | None = None,
    now: datetime | None = None,
) -> LoginResult:
    """Authenticate and mint a fresh session.

    Raises ``LoginThrottledError`` or ``InvalidCredentialsError``. Wrong
    password, unknown email, malformed email and inactive account are
    indistinguishable to the caller, and each spends one Argon2 verification.
    """
    now = now or utcnow()
    try:
        normalized = normalize_email(email)
    except InvalidEmailError:
        # Throttle by the raw (bounded) string so garbage still counts.
        normalized = None
    email_for_key = normalized or str(email)[:320].strip().lower()
    keys = _throttle_keys(email_for_key, client_ip, settings)

    retry_after = throttle.retry_after_seconds(db, keys, now=now)
    if retry_after is not None:
        db.rollback()
        raise LoginThrottledError(retry_after)

    user: User | None = None
    if normalized is not None:
        user = db.execute(select(User).where(User.email == normalized)).scalar_one_or_none()

    ok = False
    if (
        user is not None
        and isinstance(password, str)
        and len(password) <= MAX_PASSWORD_LENGTH
    ):
        ok = verify_password(user.password_hash, password)
    else:
        verify_dummy_password()
    if ok and not user.is_active:
        ok = False

    if not ok:
        for key in keys:
            throttle.record_failure(db, key, settings, now=now)
        db.commit()
        logger.info("Login rejected")
        raise InvalidCredentialsError()

    # Success. Only the email key is cleared; the IP key keeps counting other
    # accounts' failures from the same address.
    throttle.clear(db, keys[0])
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        user.updated_at = now

    # Session fixation defence: whatever session the client presented is
    # revoked, and a brand-new token is always issued.
    previous = find_session_by_token(db, presented_token)
    if previous is not None and previous.revoked_at is None:
        revoke_session(db, previous.id, REVOKE_SUPERSEDED, now=now)

    new_session = create_session(db, user, settings, user_agent=user_agent, now=now)
    record_event(
        db,
        actor=f"user:{user.id}",
        action="auth.login",
        target_type="user",
        target_id=user.id,
        details={"session_id": new_session.session.id},
        occurred_at=now,
    )
    db.commit()
    db.refresh(user)
    return LoginResult(user=user, new_session=new_session)


def logout(
    db: Session, *, token: str | None, now: datetime | None = None
) -> bool:
    """Revoke the presented session if it is still active. Idempotent."""
    now = now or utcnow()
    row = find_session_by_token(db, token)
    if row is None or row.revoked_at is not None:
        return False
    revoked = revoke_session(db, row.id, REVOKE_LOGOUT, now=now)
    if revoked:
        record_event(
            db,
            actor=f"user:{row.user_id}",
            action="auth.logout",
            target_type="user",
            target_id=row.user_id,
            details={"session_id": row.id},
            occurred_at=now,
        )
    db.commit()
    return revoked
