"""Explicit, auditable assignment of ownerless (legacy/ETL) documents.

Never called automatically. Only the admin CLI uses it, with explicit
document IDs and a named active user.

Each document is processed inside its own SAVEPOINT:
* a missing, already-owned or duplicate-hash document is reported and
  skipped without affecting the others;
* the ownership UPDATE is conditional on ``owner_id IS NULL``, so a row that
  was assigned concurrently is never re-assigned;
* the audit event is written inside the same savepoint as the UPDATE, so an
  audit row exists exactly for each assignment that is finally committed.

The caller commits (or, for ``--dry-run``, rolls back) the outer transaction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.audit import record_event
from app.models import Document, User
from app.models.types import utcnow
from app.services.indexing import index_document

ASSIGNED = "assigned"
MISSING = "missing"
ALREADY_OWNED = "already_owned"
DUPLICATE_CONFLICT = "duplicate_conflict"

SOURCE_UPLOAD = "upload"
SOURCE_PIPELINE = "pipeline"


@dataclass
class AssignmentOutcome:
    document_id: int
    status: str
    conflicting_document_id: int | None = None


@dataclass
class AssignmentReport:
    owner_id: int
    outcomes: list[AssignmentOutcome] = field(default_factory=list)

    def ids(self, status: str) -> list[int]:
        return [o.document_id for o in self.outcomes if o.status == status]

    @property
    def assigned(self) -> list[int]:
        return self.ids(ASSIGNED)

    @property
    def all_assigned(self) -> bool:
        return all(o.status == ASSIGNED for o in self.outcomes)


def list_unowned_documents(db: Session, source: str | None = None) -> list[Document]:
    """Ownerless documents, oldest first. ``source`` filters by origin.

    ``source_url`` is nullable; NULL is treated as pipeline/legacy (not an
    API upload) rather than silently dropped by ``!=`` semantics.
    """
    query = select(Document).where(Document.owner_id.is_(None))
    if source == SOURCE_UPLOAD:
        query = query.where(Document.source_url == "upload")
    elif source == SOURCE_PIPELINE:
        query = query.where(
            or_(Document.source_url.is_(None), Document.source_url != "upload")
        )
    elif source is not None:
        raise ValueError("source must be 'upload', 'pipeline' or None")
    return list(db.execute(query.order_by(Document.id.asc())).scalars())


def _owner_duplicate(
    db: Session, owner_id: int, content_hash: str, exclude_id: int
) -> int | None:
    return db.execute(
        select(Document.id).where(
            Document.owner_id == owner_id,
            Document.content_hash == content_hash,
            Document.id != exclude_id,
        )
    ).scalar_one_or_none()


def assign_documents(
    db: Session,
    *,
    document_ids: list[int],
    owner: User,
    actor: str,
    now: datetime | None = None,
) -> AssignmentReport:
    if not owner.is_active:
        raise ValueError("Documents can only be assigned to an active user")
    now = now or utcnow()
    report = AssignmentReport(owner_id=owner.id)

    seen: set[int] = set()
    for document_id in document_ids:
        if document_id in seen:
            continue
        seen.add(document_id)

        savepoint = db.begin_nested()
        try:
            document = db.execute(
                select(Document)
                .where(Document.id == document_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if document is None:
                savepoint.rollback()
                report.outcomes.append(AssignmentOutcome(document_id, MISSING))
                continue
            if document.owner_id is not None:
                savepoint.rollback()
                report.outcomes.append(AssignmentOutcome(document_id, ALREADY_OWNED))
                continue

            conflict = _owner_duplicate(db, owner.id, document.content_hash, document_id)
            if conflict is not None:
                savepoint.rollback()
                report.outcomes.append(
                    AssignmentOutcome(document_id, DUPLICATE_CONFLICT, conflict)
                )
                continue

            result = db.execute(
                update(Document)
                .where(Document.id == document_id, Document.owner_id.is_(None))
                .values(owner_id=owner.id)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                savepoint.rollback()
                report.outcomes.append(AssignmentOutcome(document_id, ALREADY_OWNED))
                continue

            record_event(
                db,
                actor=actor,
                action="document.assign_owner",
                target_type="document",
                target_id=document_id,
                details={"owner_id": owner.id, "previous_owner_id": None},
                occurred_at=now,
            )
            db.refresh(document)
            index_document(db, document)
            db.flush()
            savepoint.commit()
            report.outcomes.append(AssignmentOutcome(document_id, ASSIGNED))
        except IntegrityError:
            # Concurrent upload/assignment created the same (owner, hash)
            # between the pre-check and the UPDATE. Only this document's
            # savepoint is rolled back.
            savepoint.rollback()
            report.outcomes.append(AssignmentOutcome(document_id, DUPLICATE_CONFLICT))
    return report
