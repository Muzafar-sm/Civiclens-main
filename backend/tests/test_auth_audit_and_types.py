"""Audit event guard rails and UTC timestamp type (Phase 1D.6)."""

from datetime import datetime, timezone

import pytest

from app.auth.audit import record_event
from app.models import AuditEvent, User
from app.models.types import utcnow
from tests.auth_helpers import make_user


@pytest.mark.parametrize(
    "key", ["password", "new_password", "session_token", "api_secret", "raw_text", "Cookie"]
)
def test_audit_details_reject_sensitive_keys(db_session, key):
    with pytest.raises(ValueError):
        record_event(db_session, actor="t", action="x", details={key: "v"})


def test_audit_event_is_not_committed_by_record_event(db_session):
    record_event(db_session, actor="t", action="x.y", target_type="user", target_id=5)
    db_session.rollback()
    assert db_session.query(AuditEvent).count() == 0


def test_audit_requires_actor_and_action(db_session):
    with pytest.raises(ValueError):
        record_event(db_session, actor="", action="x")


def test_utc_datetime_round_trips_as_aware_utc(db_session):
    user = make_user(db_session)
    db_session.expire_all()
    loaded = db_session.get(User, user.id)
    assert loaded.created_at.tzinfo is not None
    assert loaded.created_at.utcoffset().total_seconds() == 0


def test_utc_datetime_rejects_naive_values(db_session):
    user = make_user(db_session)
    user.updated_at = datetime.now()
    with pytest.raises(Exception):
        db_session.commit()
    db_session.rollback()


def test_utcnow_is_aware():
    assert utcnow().tzinfo == timezone.utc


def test_email_must_be_lowercase_at_database_level(db_session):
    from sqlalchemy.exc import IntegrityError

    now = utcnow()
    db_session.add(
        User(email="Upper@Example.test", password_hash="x", is_active=True,
             created_at=now, updated_at=now, password_changed_at=now)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
