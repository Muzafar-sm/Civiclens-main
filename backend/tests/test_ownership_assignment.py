"""Explicit legacy-document assignment with per-document savepoints (Phase 1D.6)."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import AuditEvent, Document
from app.services.ownership import (
    ALREADY_OWNED,
    ASSIGNED,
    DUPLICATE_CONFLICT,
    MISSING,
    assign_documents,
    list_unowned_documents,
)
from tests.auth_helpers import make_document, make_user


@pytest.fixture
def db(savepoint_session_factory):
    session = savepoint_session_factory()
    try:
        yield session
    finally:
        session.close()


def _owners(db):
    db.expire_all()
    return {d.id: d.owner_id for d in db.query(Document).all()}


def test_migration_style_rows_are_unowned_by_default(db):
    doc = make_document(db)
    assert doc.owner_id is None
    assert [d.id for d in list_unowned_documents(db)] == [doc.id]


def test_assign_success_writes_one_audit_event_per_document(db):
    owner = make_user(db, "owner@example.test")
    d1, d2 = make_document(db), make_document(db)

    report = assign_documents(db, document_ids=[d1.id, d2.id], owner=owner, actor="cli:test")
    db.commit()

    assert report.assigned == [d1.id, d2.id]
    assert _owners(db) == {d1.id: owner.id, d2.id: owner.id}
    events = db.query(AuditEvent).filter_by(action="document.assign_owner").all()
    assert sorted(e.target_id for e in events) == sorted([str(d1.id), str(d2.id)])
    assert all(e.actor == "cli:test" for e in events)


def test_conflict_does_not_roll_back_unrelated_assignments(db):
    owner = make_user(db, "owner@example.test")
    owned = make_document(db, owner_id=owner.id, content=b"same bytes")
    good_before = make_document(db)
    conflicting = make_document(db, content=b"same bytes")
    good_after = make_document(db)

    report = assign_documents(
        db,
        document_ids=[good_before.id, conflicting.id, good_after.id],
        owner=owner,
        actor="cli:test",
    )
    db.commit()

    statuses = {o.document_id: o.status for o in report.outcomes}
    assert statuses == {
        good_before.id: ASSIGNED,
        conflicting.id: DUPLICATE_CONFLICT,
        good_after.id: ASSIGNED,
    }
    conflict = next(o for o in report.outcomes if o.document_id == conflicting.id)
    assert conflict.conflicting_document_id == owned.id
    owners = _owners(db)
    assert owners[good_before.id] == owner.id
    assert owners[good_after.id] == owner.id
    assert owners[conflicting.id] is None
    audited = {
        e.target_id for e in db.query(AuditEvent).filter_by(action="document.assign_owner")
    }
    assert audited == {str(good_before.id), str(good_after.id)}


def test_two_legacy_duplicates_in_one_batch(db):
    owner = make_user(db, "owner@example.test")
    first = make_document(db, content=b"dup")
    second = make_document(db, content=b"dup")

    report = assign_documents(
        db, document_ids=[first.id, second.id], owner=owner, actor="cli:test"
    )
    db.commit()

    assert [o.status for o in report.outcomes] == [ASSIGNED, DUPLICATE_CONFLICT]
    assert _owners(db) == {first.id: owner.id, second.id: None}


def test_unique_index_race_is_isolated_to_one_savepoint(db, monkeypatch):
    """Simulate a concurrent writer winning between pre-check and UPDATE."""
    import app.services.ownership as ownership

    owner = make_user(db, "owner@example.test")
    ok = make_document(db)
    racing = make_document(db, content=b"race")
    make_document(db, owner_id=owner.id, content=b"race")

    monkeypatch.setattr(ownership, "_owner_duplicate", lambda *a, **k: None)
    report = assign_documents(db, document_ids=[ok.id, racing.id], owner=owner, actor="t")
    db.commit()

    assert [o.status for o in report.outcomes] == [ASSIGNED, DUPLICATE_CONFLICT]
    owners = _owners(db)
    assert owners[ok.id] == owner.id
    assert owners[racing.id] is None
    assert db.query(AuditEvent).filter_by(action="document.assign_owner").count() == 1


def test_already_owned_and_missing_are_skipped(db):
    owner = make_user(db, "owner@example.test")
    other = make_user(db, "other@example.test")
    owned_by_other = make_document(db, owner_id=other.id)

    report = assign_documents(
        db, document_ids=[owned_by_other.id, 999_999], owner=owner, actor="t"
    )
    db.commit()

    assert [o.status for o in report.outcomes] == [ALREADY_OWNED, MISSING]
    assert _owners(db)[owned_by_other.id] == other.id
    assert db.query(AuditEvent).filter_by(action="document.assign_owner").count() == 0


def test_dry_run_rollback_leaves_no_trace(db):
    owner = make_user(db, "owner@example.test")
    doc = make_document(db)

    report = assign_documents(db, document_ids=[doc.id], owner=owner, actor="t")
    db.rollback()

    assert report.assigned == [doc.id]
    assert _owners(db)[doc.id] is None
    assert db.query(AuditEvent).filter_by(action="document.assign_owner").count() == 0


def test_inactive_owner_is_refused(db):
    owner = make_user(db, "owner@example.test")
    owner.is_active = False
    db.commit()
    doc = make_document(db)
    with pytest.raises(ValueError):
        assign_documents(db, document_ids=[doc.id], owner=owner, actor="t")


def test_duplicate_ids_are_processed_once(db):
    owner = make_user(db, "owner@example.test")
    doc = make_document(db)
    report = assign_documents(db, document_ids=[doc.id, doc.id], owner=owner, actor="t")
    db.commit()
    assert [o.status for o in report.outcomes] == [ASSIGNED]


def test_list_unowned_source_filter_handles_null_source_url(db):
    owner = make_user(db, "owner@example.test")
    upload = make_document(db, source_url="upload")
    pipeline = make_document(db, source_url="https://council.example/minutes.pdf")
    null_source = make_document(db, source_url=None)
    make_document(db, owner_id=owner.id)

    assert [d.id for d in list_unowned_documents(db, "upload")] == [upload.id]
    assert {d.id for d in list_unowned_documents(db, "pipeline")} == {
        pipeline.id,
        null_source.id,
    }
    assert {d.id for d in list_unowned_documents(db)} == {
        upload.id,
        pipeline.id,
        null_source.id,
    }


def test_owner_content_hash_unique_index_allows_unowned_duplicates(db):
    owner = make_user(db, "owner@example.test")
    other = make_user(db, "other@example.test")
    make_document(db, content=b"x")
    make_document(db, content=b"x")  # unowned duplicates: allowed
    make_document(db, owner_id=owner.id, content=b"x")
    make_document(db, owner_id=other.id, content=b"x")  # different owner: allowed
    with pytest.raises(IntegrityError):
        make_document(db, owner_id=owner.id, content=b"x")
    db.rollback()
