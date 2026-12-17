"""Login brute-force throttling backed by the ``login_throttle`` table.

Keys are SHA-256 digests of ``email:<normalized email>`` or ``ip:<address>``.
Email keys are tracked whether or not the account exists, so lockout
behaviour does not reveal which emails are registered. The raw email and IP
are never stored.

Policy per key:
* failures are counted inside a rolling window (``login_window_minutes``);
* reaching the limit locks the key for ``login_lockout_minutes`` doubled per
  successive lockout, capped at ``login_max_lockout_minutes``;
* the lockout escalation resets after a successful login (email key) or
  after 24 hours without a lockout.

Concurrency: the row is created with an idempotent insert, then locked with
``SELECT ... FOR UPDATE`` (PostgreSQL) before it is read and updated, so
parallel failures cannot both read a stale count. Functions here never
commit; the caller does.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import LoginThrottle
from app.models.types import utcnow

ESCALATION_RESET = timedelta(hours=24)


@dataclass(frozen=True)
class ThrottleKey:
    key_hash: str
    limit: int


def email_key(normalized_email: str, settings: Settings) -> ThrottleKey:
    digest = hashlib.sha256(f"email:{normalized_email}".encode("utf-8")).hexdigest()
    return ThrottleKey(digest, settings.login_max_failures)


def ip_key(address: str, settings: Settings) -> ThrottleKey:
    digest = hashlib.sha256(f"ip:{address}".encode("utf-8")).hexdigest()
    return ThrottleKey(digest, settings.login_ip_max_failures)


def retry_after_seconds(
    db: Session, keys: list[ThrottleKey], *, now: datetime | None = None
) -> int | None:
    """Seconds until every given key is unlocked, or None if none is locked."""
    now = now or utcnow()
    hashes = [key.key_hash for key in keys]
    rows = db.execute(
        select(LoginThrottle.locked_until).where(LoginThrottle.key_hash.in_(hashes))
    ).scalars()
    remaining = [
        (locked_until - now).total_seconds()
        for locked_until in rows
        if locked_until is not None and locked_until > now
    ]
    if not remaining:
        return None
    return max(1, math.ceil(max(remaining)))


def _ensure_row(db: Session, key_hash: str, now: datetime) -> None:
    values = {
        "key_hash": key_hash,
        "failure_count": 0,
        "window_started_at": now,
        "locked_until": None,
        "lockout_count": 0,
        "updated_at": now,
    }
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = postgresql.insert(LoginThrottle).values(**values)
    elif dialect == "sqlite":
        stmt = sqlite.insert(LoginThrottle).values(**values)
    else:  # pragma: no cover - only PostgreSQL and SQLite are supported
        raise RuntimeError(f"Unsupported dialect for login throttle: {dialect}")
    db.execute(stmt.on_conflict_do_nothing(index_elements=["key_hash"]))


def record_failure(
    db: Session,
    key: ThrottleKey,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> LoginThrottle:
    now = now or utcnow()
    _ensure_row(db, key.key_hash, now)
    row = db.execute(
        select(LoginThrottle)
        .where(LoginThrottle.key_hash == key.key_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()

    window = timedelta(minutes=settings.login_window_minutes)
    if row.locked_until is not None and row.locked_until > now:
        # Already locked: do not extend; the lock simply runs its course.
        row.updated_at = now
        db.flush()
        return row

    last_lock_end = row.locked_until
    if last_lock_end is not None and now - last_lock_end >= ESCALATION_RESET:
        row.lockout_count = 0
    if row.window_started_at + window <= now:
        row.failure_count = 0
        row.window_started_at = now

    row.failure_count += 1
    if row.failure_count >= key.limit:
        minutes = min(
            settings.login_lockout_minutes * (2 ** row.lockout_count),
            settings.login_max_lockout_minutes,
        )
        row.locked_until = now + timedelta(minutes=minutes)
        row.lockout_count += 1
        row.failure_count = 0
        row.window_started_at = now
    row.updated_at = now
    db.flush()
    return row


def clear(db: Session, key: ThrottleKey) -> None:
    db.execute(
        delete(LoginThrottle)
        .where(LoginThrottle.key_hash == key.key_hash)
        .execution_options(synchronize_session=False)
    )
