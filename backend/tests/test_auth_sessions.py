"""Server-side session lifecycle (Phase 1D.6)."""

from datetime import timedelta

import pytest

from app.auth.sessions import (
    REVOKE_LOGOUT,
    TOUCH_INTERVAL,
    count_active_sessions,
    create_session,
    find_session_by_token,
    hash_token,
    purge_sessions,
    resolve_session,
    revoke_session,
    revoke_user_sessions,
)
from app.models import UserSession
from app.models.types import utcnow
from tests.auth_helpers import make_settings, make_user


@pytest.fixture
def settings():
    return make_settings(session_idle_minutes=30, session_absolute_hours=2)


@pytest.fixture
def user(db_session):
    return make_user(db_session)


def _new(db, user, settings, now=None):
    created = create_session(db, user, settings, user_agent="pytest", now=now)
    db.commit()
    return created


def test_only_token_hash_is_stored(db_session, user, settings):
    created = _new(db_session, user, settings)
    row = db_session.get(UserSession, created.session.id)

    assert len(created.token) >= 43
    assert row.token_hash == hash_token(created.token)
    assert created.token not in row.token_hash
    assert len(row.token_hash) == 64
    assert row.csrf_token and row.csrf_token != created.token
    assert row.expires_at - row.created_at == timedelta(hours=2)
    assert row.created_at.tzinfo is not None


def test_tokens_and_csrf_are_unique_per_session(db_session, user, settings):
    first = _new(db_session, user, settings)
    second = _new(db_session, user, settings)
    assert first.token != second.token
    assert first.session.csrf_token != second.session.csrf_token


def test_resolve_valid_session(db_session, user, settings):
    created = _new(db_session, user, settings)
    resolved = resolve_session(db_session, created.token, settings)
    assert resolved is not None
    assert resolved.user.id == user.id
    assert resolved.session.id == created.session.id


@pytest.mark.parametrize("token", [None, "", "unknown-token", "x" * 500])
def test_resolve_rejects_missing_unknown_or_oversized(db_session, settings, token):
    assert resolve_session(db_session, token, settings) is None


def test_revoked_session_is_rejected(db_session, user, settings):
    created = _new(db_session, user, settings)
    assert revoke_session(db_session, created.session.id, REVOKE_LOGOUT) is True
    db_session.commit()
    assert revoke_session(db_session, created.session.id, REVOKE_LOGOUT) is False
    assert resolve_session(db_session, created.token, settings) is None
    row = db_session.get(UserSession, created.session.id)
    db_session.refresh(row)
    assert row.revoke_reason == REVOKE_LOGOUT


def test_absolute_expiry_is_enforced_even_when_active(db_session, user, settings):
    start = utcnow()
    created = _new(db_session, user, settings, now=start)
    # Keep the session busy so idle never triggers.
    t = start
    while t < start + timedelta(hours=2) - timedelta(minutes=10):
        t += timedelta(minutes=10)
        assert resolve_session(db_session, created.token, settings, now=t) is not None
        db_session.commit()
    assert (
        resolve_session(db_session, created.token, settings, now=start + timedelta(hours=2))
        is None
    )


def test_idle_expiry(db_session, user, settings):
    start = utcnow()
    created = _new(db_session, user, settings, now=start)
    assert (
        resolve_session(db_session, created.token, settings, now=start + timedelta(minutes=29))
        is not None
    )
    db_session.commit()
    # Idle is measured from the last touch (minute 29).
    assert (
        resolve_session(db_session, created.token, settings, now=start + timedelta(minutes=58))
        is not None
    )
    db_session.commit()
    assert (
        resolve_session(
            db_session, created.token, settings, now=start + timedelta(minutes=58 + 30)
        )
        is None
    )


def test_last_seen_is_touched_at_most_once_per_interval(db_session, user, settings):
    start = utcnow()
    created = _new(db_session, user, settings, now=start)
    soon = start + TOUCH_INTERVAL / 2
    resolve_session(db_session, created.token, settings, now=soon)
    db_session.commit()
    row = db_session.get(UserSession, created.session.id)
    db_session.refresh(row)
    assert row.last_seen_at == start

    later = start + TOUCH_INTERVAL * 2
    resolve_session(db_session, created.token, settings, now=later)
    db_session.commit()
    db_session.refresh(row)
    assert row.last_seen_at == later


def test_inactive_user_session_fails_even_if_not_revoked(db_session, user, settings):
    created = _new(db_session, user, settings)
    user.is_active = False
    db_session.commit()
    assert resolve_session(db_session, created.token, settings) is None
    row = db_session.get(UserSession, created.session.id)
    assert row.revoked_at is None  # fail-closed independently of revocation


def test_revoke_user_sessions_counts_only_active(db_session, user, settings):
    a = _new(db_session, user, settings)
    _new(db_session, user, settings)
    revoke_session(db_session, a.session.id, REVOKE_LOGOUT)
    db_session.commit()
    assert revoke_user_sessions(db_session, user.id, "admin") == 1
    db_session.commit()
    assert count_active_sessions(db_session, user.id) == 0


def test_sessions_are_isolated_per_user(db_session, settings):
    a = make_user(db_session, "a@example.test")
    b = make_user(db_session, "b@example.test")
    sa = _new(db_session, a, settings)
    sb = _new(db_session, b, settings)
    revoke_user_sessions(db_session, a.id, "admin")
    db_session.commit()
    assert resolve_session(db_session, sa.token, settings) is None
    resolved = resolve_session(db_session, sb.token, settings)
    assert resolved is not None and resolved.user.id == b.id


def test_find_session_by_token(db_session, user, settings):
    created = _new(db_session, user, settings)
    assert find_session_by_token(db_session, created.token).id == created.session.id
    assert find_session_by_token(db_session, None) is None


def test_purge_removes_only_old_expired_or_revoked(db_session, user, settings):
    now = utcnow()
    old = _new(db_session, user, settings, now=now - timedelta(days=30))
    revoked_old = _new(db_session, user, settings, now=now - timedelta(hours=1))
    revoke_session(
        db_session, revoked_old.session.id, REVOKE_LOGOUT, now=now - timedelta(days=10)
    )
    current = _new(db_session, user, settings, now=now)
    db_session.commit()
    old_id, current_id = old.session.id, current.session.id

    removed = purge_sessions(db_session, older_than=now - timedelta(days=7))
    db_session.commit()

    assert removed == 2
    remaining = {row.id for row in db_session.query(UserSession).all()}
    assert remaining == {current_id}
    assert old_id not in remaining


def test_user_agent_is_truncated_and_sanitised(db_session, user, settings):
    created = create_session(
        db_session, user, settings, user_agent="ua\x00\n" + "x" * 1000
    )
    db_session.commit()
    assert len(created.session.user_agent) == 256
    assert "\x00" not in created.session.user_agent
    assert "\n" not in created.session.user_agent
