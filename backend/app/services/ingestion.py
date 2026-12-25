"""Coordinate API document upload persistence and synchronous extraction.

Every function is scoped to an owner (Phase 1D.6). Duplicate detection only
considers the uploader's own documents, so a 409 never reveals that another
user (or an ownerless legacy row) holds the same content.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.auth.audit import record_event
from app.core.config import get_settings
from app.models import Document, Insight, Question, QuestionSource
from app.models.types import db_now
from app.services.access import get_owned_document, owned_documents, require_owner_id
from app.services.extraction import extract_document
from app.services.indexing import index_document
from app.storage.local import LocalStorage, build_storage_key

logger = logging.getLogger(__name__)

_ALLOWED_TYPES = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
}


class DuplicateDocumentError(Exception):
    def __init__(self, existing_id: int) -> None:
        self.existing_id = existing_id
        super().__init__(f"Duplicate document content; existing id={existing_id}")


class DocumentValidationError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        self.status_code = status_code
        super().__init__(message)


class DocumentConflictError(Exception):
    """Raised when a document cannot be deleted while an analysis is running."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


@dataclass
class IngestionResult:
    document: Document
    created: bool


def _normalize_content_type(content_type: str | None) -> str:
    return (content_type or "").split(";")[0].strip().lower()


def _validate_upload(
    filename: str | None,
    content_type: str | None,
    data: bytes,
) -> str:
    settings = get_settings()
    if not data:
        raise DocumentValidationError("Empty files are not allowed.")
    if len(data) > settings.max_upload_bytes:
        raise DocumentValidationError(
            f"Upload exceeds maximum size of {settings.max_upload_bytes} bytes.",
            status_code=413,
        )
    normalized = _normalize_content_type(content_type)
    if normalized not in _ALLOWED_TYPES:
        raise DocumentValidationError(
            "Unsupported file type. Please upload a PDF or text file."
        )
    lower_name = (filename or "").lower()
    expected_suffix = _ALLOWED_TYPES[normalized]
    if lower_name and not lower_name.endswith(expected_suffix):
        # MIME is authoritative; mismatched extension is still accepted if MIME is valid.
        logger.info(
            "Upload filename suffix %r does not match content type %s",
            filename,
            normalized,
        )
    return normalized


def get_storage() -> LocalStorage:
    return LocalStorage(get_settings().document_storage_dir)


def ingest_upload(
    session: Session,
    *,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    owner_id: int,
    storage: LocalStorage | None = None,
) -> Document:
    """Validate, store original bytes, persist metadata, extract text, update status.

    SHA-256 and byte_size always describe ``data`` (the original uploaded bytes).
    The new document belongs to ``owner_id``.
    """
    owner_id = require_owner_id(owner_id)
    normalized_type = _validate_upload(filename, content_type, data)
    content_hash = hashlib.sha256(data).hexdigest()

    existing_id = _owned_duplicate_id(session, owner_id, content_hash)
    if existing_id is not None:
        raise DuplicateDocumentError(existing_id)

    stored = session.execute(
        select(func.coalesce(func.sum(Document.byte_size), 0)).where(
            Document.owner_id == owner_id
        )
    ).scalar_one()
    # shortcut: parallel uploads can pass this check together and overshoot by a
    # few files; lock the user row if the limit must become exact.
    if stored + len(data) > get_settings().max_storage_bytes_per_user:
        raise DocumentValidationError(
            "Your storage is full. Delete documents to free space.", status_code=413
        )

    storage = storage or get_storage()
    storage_key = build_storage_key(filename)
    storage.put(storage_key, data)

    now = datetime.now()
    document = Document(
        filename=filename or "document",
        source_url="upload",
        ingested_at=now,
        raw_text=None,
        word_count=None,
        page_count=None,
        status="uploaded",
        storage_key=storage_key,
        content_type=normalized_type,
        byte_size=len(data),
        content_hash=content_hash,
        error_message=None,
        updated_at=now,
        owner_id=owner_id,
    )
    try:
        session.add(document)
        session.flush()
    except IntegrityError:
        # Concurrent upload of the same bytes by the same owner lost the race
        # on uq_documents_owner_content_hash.
        session.rollback()
        storage.delete(storage_key)
        existing_id = _owned_duplicate_id(session, owner_id, content_hash)
        if existing_id is not None:
            raise DuplicateDocumentError(existing_id) from None
        raise
    except Exception:
        storage.delete(storage_key)
        raise

    document.status = "processing"
    document.updated_at = datetime.now()
    session.flush()

    extraction = extract_document(data, normalized_type)
    document.updated_at = datetime.now()
    if extraction.outcome == "ready":
        document.raw_text = extraction.text
        document.word_count = extraction.word_count
        document.page_count = extraction.page_count
        document.status = "ready"
        document.error_message = None
    elif extraction.outcome == "needs_ocr":
        document.raw_text = None
        document.word_count = extraction.word_count
        document.page_count = extraction.page_count
        document.status = "needs_ocr"
        document.error_message = extraction.error_message
    else:
        document.raw_text = None
        document.word_count = extraction.word_count
        document.page_count = extraction.page_count
        document.status = "failed"
        document.error_message = extraction.error_message

    index_document(session, document)

    # Original bytes remain in storage for needs_ocr and failed.
    session.commit()
    session.refresh(document)
    return document


def _owned_duplicate_id(session: Session, owner_id: int, content_hash: str) -> int | None:
    return session.execute(
        select(Document.id).where(
            Document.owner_id == require_owner_id(owner_id),
            Document.content_hash == content_hash,
        )
    ).scalars().first()


def list_documents(session: Session, owner_id: int) -> list[Document]:
    return list(
        session.execute(
            owned_documents(owner_id)
            # The text can be megabytes per row and the listing never shows it.
            .options(defer(Document.raw_text, raiseload=True))
            .order_by(
                Document.ingested_at.desc(), Document.id.desc()
            )
        ).scalars()
    )


def get_document(session: Session, document_id: int, owner_id: int) -> Document | None:
    """The owner's document, or None (missing, foreign and ownerless look alike)."""
    return get_owned_document(session, document_id, owner_id)


def delete_document(
    session: Session,
    document_id: int,
    owner_id: int,
    storage: LocalStorage | None = None,
) -> None:
    """Permanently delete the document, its analyses, answers quoting it, and its file."""
    document = get_owned_document(session, document_id, owner_id, for_update=True)
    if document is None:
        raise LookupError(document_id)

    running = session.execute(
        select(Insight.id).where(
            Insight.document_id == document_id,
            Insight.analysis_status == "processing",
            Insight.lease_expires_at > db_now(),
        )
    ).first()
    if running is not None:
        raise DocumentConflictError(
            "An analysis of this document is running. Wait for it to finish, then delete."
        )

    storage = storage or get_storage()
    storage_key = document.storage_key

    # Commit the row removal first. Deleting storage beforehand can leave a
    # database row that points at a missing object if the commit fails.
    try:
        removed = session.execute(
            delete(Insight)
            .where(Insight.document_id == document_id)
            .execution_options(synchronize_session=False)
        ).rowcount
        # An answer about the document, or quoting it, contains its text.
        answers = session.execute(
            delete(Question)
            .where(
                or_(
                    Question.document_id == document_id,
                    Question.id.in_(
                        select(QuestionSource.question_id).where(
                            QuestionSource.document_id == document_id
                        )
                    ),
                )
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        # The relationship would otherwise try to null out the deleted insights.
        session.execute(
            delete(Document)
            .where(Document.id == document_id)
            .execution_options(synchronize_session=False)
        )
        record_event(
            session,
            actor=f"user:{owner_id}",
            action="document.delete",
            target_type="document",
            target_id=document_id,
            details={"insights_deleted": removed}
            | ({"answers_deleted": answers} if answers else {}),
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Database delete failed for document %s", document_id)
        raise

    try:
        storage.delete(storage_key)
    except Exception:
        # Row is already gone. An orphaned file is preferable to a dangling key.
        logger.exception(
            "Storage delete failed after database removal for document %s "
            "(storage_key=%s). Manual filesystem cleanup may be required.",
            document_id,
            storage_key,
        )
        raise
