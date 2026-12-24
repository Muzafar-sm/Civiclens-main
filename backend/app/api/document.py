"""Document HTTP API.

Upload persists original bytes and runs synchronous extraction only.

Every route requires an authenticated session (Phase 1D.6). Reads use
``get_current_user``; state changes use ``require_csrf_user`` (session +
allow-listed Origin + X-CSRF-Token). Documents are owner-scoped: missing,
foreign and ownerless documents all return the same 404.

The former ask/summary/sentiment placeholder routes were removed.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_csrf_user
from app.core.config import get_settings
from app.database import get_db
from app.models import Document, User
from app.schemas.insights import ServerTime
from app.services.ingestion import (
    DocumentConflictError,
    DocumentValidationError,
    DuplicateDocumentError,
    delete_document,
    get_document,
    ingest_upload,
    list_documents,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class DocumentMetadataResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    status: str
    content_type: Optional[str]
    byte_size: int
    word_count: Optional[int]
    page_count: Optional[int]
    ingested_at: ServerTime
    updated_at: ServerTime
    error_message: Optional[str]
    raw_text: Optional[str] = None


class DocumentStatusResponse(BaseModel):
    id: int
    status: str
    error_message: Optional[str]
    updated_at: ServerTime


def _metadata_response(document: Document, *, include_text: bool = False) -> DocumentMetadataResponse:
    return DocumentMetadataResponse(
        id=document.id,
        filename=document.filename,
        status=document.status,
        content_type=document.content_type,
        byte_size=document.byte_size,
        word_count=document.word_count,
        page_count=document.page_count,
        ingested_at=document.ingested_at,
        updated_at=document.updated_at,
        error_message=document.error_message,
        raw_text=document.raw_text if include_text else None,
    )


@router.post("/upload", response_model=DocumentMetadataResponse, status_code=201)
def upload_document(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    """Upload a PDF or TXT file, persist original bytes, and extract text."""
    # One byte over the limit is enough for ingestion to reject it.
    data = file.file.read(get_settings().max_upload_bytes + 1)
    try:
        document = ingest_upload(
            db,
            filename=file.filename,
            content_type=file.content_type,
            data=data,
            owner_id=user.id,
        )
    except DuplicateDocumentError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "A document with the same content already exists.",
                "existing_id": exc.existing_id,
            },
        ) from exc
    except DocumentValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:
        # Internal details stay in the server log, never in the response.
        logger.exception("Upload ingestion failed (%s)", exc.__class__.__name__)
        raise HTTPException(
            status_code=500,
            detail="Failed to ingest upload.",
        ) from None

    return _metadata_response(document)


@router.get("", response_model=list[DocumentMetadataResponse])
@router.get("/", response_model=list[DocumentMetadataResponse], include_in_schema=False)
def list_uploaded_documents(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    documents = list_documents(db, user.id)
    return [_metadata_response(document) for document in documents]


@router.get("/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    document = get_document(db, document_id, user.id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentStatusResponse(
        id=document.id,
        status=document.status,
        error_message=document.error_message,
        updated_at=document.updated_at,
    )


@router.get("/{document_id}", response_model=DocumentMetadataResponse)
def get_document_detail(
    document_id: int,
    include_text: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    document = get_document(db, document_id, user.id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _metadata_response(document, include_text=include_text)


@router.delete("/{document_id}", status_code=204)
def remove_document(
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    try:
        delete_document(db, document_id, user.id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Document not found") from None
    except DocumentConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Document delete failed (%s)", exc.__class__.__name__)
        raise HTTPException(
            status_code=500,
            detail="Failed to delete document.",
        ) from None
    return None
