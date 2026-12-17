"""Login/logout orchestration, throttling and audit (Phase 1D.6)."""

from datetime import timedelta

import pytest
from argon2 import PasswordHasher

import app.auth.passwords as passwords
from app.auth import throttle
from app.auth.authentication import login, logout
from app.auth.exceptions import InvalidCredentialsError, LoginThrottledError
from app.auth.sessions import REVOKE_SUPERSEDED, resolve_session
from app.models import AuditEvent, LoginThrottle, UserSession
from app.models.types import utcnow
from tests.auth_helpers import PASSWORD_A, make_settings, make_user

IP = "203.0.113.7"


@pytest.fixture
def settings():
    return make_settings(
        login_max_failures=3,
        login_ip_max_failures=10,
        login_window_minutes=15,
        login_lockout_minutes=15,
        login_max_lockout_minutes=60,
    )


@pytest.fixture
def user(db_session):
    return make_user(db_session, "alice@example.test")


def _login(db, settings, email="alice@example.test", password=PASSWORD_A, **kw):
    kw.setdefault("client_ip", IP)
    return login(db, email=email, password=password, settings=settings, **kw)


def test_successful_login_creates_session_and_audit(db_session, user, settings):
    result = _login(db_session, settings, email="  Alice@Example.TEST ", user_agent="ua")

    assert result.user.id == user.id
    resolved = resolve_session(db_session, result.new_session.token, settings)
    assert resolved is not None and resolved.user.id == user.id
    events = db_session.query(AuditEvent).filter_by(action="auth.login").all()
    assert len(events) == 1
    assert events[0].target_id == str(user.id)
    assert result.new_session.token not in str(events[0].details)


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("alice@example.test", "wrong password value"),
        ("nobody@example.test", PASSWORD_A),
        ("not-an-email", PASSWORD_A),
        ("alice@example.test", "x" * 5000),
    ],
)
def test_failures_are_indistinguishable(db_session, user, settings, email, password):
    with pytest.raises(InvalidCredentialsError) as caught:
        _login(db_session, settings, email=email, password=password)
    assert str(caught.value) == "Invalid email or password"
    assert db_session.query(UserSession).count() == 0


def test_inactive_user_cannot_login_with_correct_password(db_session, user, settings):
    user.is_active = False
    db_session.commit()
    with pytest.raises(InvalidCredentialsError):
        _login(db_session, settings)


def test_unknown_email_spends_a_dummy_verification(db_session, settings, monkeypatch):
    calls = []
    real = passwords.verify_dummy_password
    monkeypatch.setattr(
        "app.auth.authentication.verify_dummy_password",
        lambda: (calls.append(1), real())[1],
    )
    with pytest.raises(InvalidCredentialsError):
        _login(db_session, settings, email="ghost@example.test")
    assert calls == [1]


def test_account_lockout_after_limit(db_session, user, settings):
    for _ in range(3):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, password="wrong password value")
    with pytest.raises(LoginThrottledError) as caught:
        _login(db_session, settings)  # correct password, still locked
    assert 0 < caught.value.retry_after_seconds <= 15 * 60


def test_lockout_also_applies_to_nonexistent_accounts(db_session, settings):
    for _ in range(3):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, email="ghost@example.test")
    with pytest.raises(LoginThrottledError):
        _login(db_session, settings, email="ghost@example.test")


def test_lockout_expires(db_session, user, settings):
    start = utcnow()
    for i in range(3):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, password="wrong password value",
                   now=start + timedelta(seconds=i))
    with pytest.raises(LoginThrottledError):
        _login(db_session, settings, now=start + timedelta(minutes=14))
    result = _login(db_session, settings, now=start + timedelta(minutes=16))
    assert result.user.id == user.id


def test_lockout_escalates_and_is_capped(db_session, user, settings):
    key = throttle.email_key("alice@example.test", settings)
    t = utcnow()
    durations = []
    for _ in range(4):
        for _ in range(3):
            row = throttle.record_failure(db_session, key, settings, now=t)
        durations.append(round((row.locked_until - t).total_seconds() / 60))
        t = row.locked_until + timedelta(seconds=1)
    db_session.commit()
    assert durations == [15, 30, 60, 60]


def test_failures_outside_window_do_not_accumulate(db_session, user, settings):
    start = utcnow()
    for i in range(2):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, password="wrong password value",
                   now=start + timedelta(seconds=i))
    later = start + timedelta(minutes=20)
    with pytest.raises(InvalidCredentialsError):
        _login(db_session, settings, password="wrong password value", now=later)
    # Only one failure in the new window: correct password works.
    assert _login(db_session, settings, now=later + timedelta(seconds=1)).user.id == user.id


def test_ip_limit_blocks_spraying_across_accounts(db_session, settings):
    for i in range(10):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, email=f"user{i}@example.test")
    with pytest.raises(LoginThrottledError):
        _login(db_session, settings, email="fresh@example.test")
    # A different address is unaffected.
    with pytest.raises(InvalidCredentialsError):
        _login(db_session, settings, email="fresh@example.test", client_ip="198.51.100.1")


def test_success_clears_email_counter_but_not_ip_counter(db_session, user, settings):
    for _ in range(2):
        with pytest.raises(InvalidCredentialsError):
            _login(db_session, settings, password="wrong password value")
    _login(db_session, settings)
    email_row = db_session.get(
        LoginThrottle, throttle.email_key("alice@example.test", settings).key_hash
    )
    ip_row = db_session.get(LoginThrottle, throttle.ip_key(IP, settings).key_hash)
    assert email_row is None
    assert ip_row is not None and ip_row.failure_count == 2


def test_throttle_never_stores_raw_email_or_ip(db_session, settings):
    with pytest.raises(InvalidCredentialsError):
        _login(db_session, settings, email="ghost@example.test")
    for row in db_session.query(LoginThrottle).all():
        assert "ghost" not in row.key_hash
        assert IP not in row.key_hash
        assert len(row.key_hash) == 64


def test_login_supersedes_presented_session(db_session, user, settings):
    first = _login(db_session, settings)
    second = _login(db_session, settings, presented_token=first.new_session.token)

    assert first.new_session.token != second.new_session.token
    assert resolve_session(db_session, first.new_session.token, settings) is None
    old = db_session.get(UserSession, first.new_session.session.id)
    db_session.refresh(old)
    assert old.revoke_reason == REVOKE_SUPERSEDED


def test_login_rehashes_weak_password_hash(db_session, user, settings):
    weak = PasswordHasher(time_cost=1, memory_cost=256, parallelism=1).hash(PASSWORD_A)
    user.password_hash = weak
    db_session.commit()
    _login(db_session, settings)
    db_session.refresh(user)
    assert user.password_hash != weak
    assert passwords.verify_password(user.password_hash, PASSWORD_A)


def test_logout_revokes_and_is_idempotent(db_session, user, settings):
    result = _login(db_session, settings)
    token = result.new_session.token
    assert logout(db_session, token=token) is True
    assert resolve_session(db_session, token, settings) is None
    assert logout(db_session, token=token) is False
    assert logout(db_session, token=None) is False
    assert db_session.query(AuditEvent).filter_by(action="auth.logout").count() == 1
