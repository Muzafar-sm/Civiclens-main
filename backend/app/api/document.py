"""Document HTTP API.

Upload persists original bytes and runs synchronous extraction only.
Ask/summary/sentiment remain placeholders and are unchanged in behavior.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.ai.models import ai_models
from app.database import get_db
from app.models import Document
from app.services.ingestion import (
    DocumentConflictError,
    DocumentValidationError,
    DuplicateDocumentError,
    delete_document,
    get_document,
    ingest_upload,
    list_documents,
)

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
    ingested_at: datetime
    updated_at: datetime
    error_message: Optional[str]
    raw_text: Optional[str] = None


class DocumentStatusResponse(BaseModel):
    id: int
    status: str
    error_message: Optional[str]
    updated_at: datetime


class QuestionRequest(BaseModel):
    question: str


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
async def upload_document(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Upload a PDF or TXT file, persist original bytes, and extract text."""
    data = await file.read()
    try:
        document = ingest_upload(
            db,
            filename=file.filename,
            content_type=file.content_type,
            data=data,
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
        raise HTTPException(
            status_code=500,
            detail=f"Failed to ingest upload: {exc}",
        ) from exc

    return _metadata_response(document)


@router.get("", response_model=list[DocumentMetadataResponse])
@router.get("/", response_model=list[DocumentMetadataResponse], include_in_schema=False)
def list_uploaded_documents(db: Session = Depends(get_db)):
    documents = list_documents(db)
    return [_metadata_response(document) for document in documents]


@router.get("/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(document_id: int, db: Session = Depends(get_db)):
    document = get_document(db, document_id)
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
):
    document = get_document(db, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _metadata_response(document, include_text=include_text)


@router.delete("/{document_id}", status_code=204)
def remove_document(document_id: int, db: Session = Depends(get_db)):
    try:
        delete_document(db, document_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Document not found") from None
    except DocumentConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete document: {exc}",
        ) from exc
    return None


@router.post("/{document_id}/ask")
async def ask_question(document_id: str, request: QuestionRequest = Body(...)):
    """Ask a question about the document"""
    try:
        question = request.question
        print(f"Backend: Received question for document {document_id}: {question}")

        # Simulate loading document text content (replace with actual DB or storage retrieval)
        document_text = (
            "The slow growth of .IN domain registrations before the new policy was introduced "
            "was mainly due to high registration costs, lack of awareness among potential users, "
            "and limited marketing efforts by the registry. Additionally, complex registration "
            "processes and restrictions on registrants contributed to the slow adoption."
        )

        qa_pipeline = ai_models.get_qa_pipeline()
        qa_result = qa_pipeline(question=question, context=document_text)

        answer = qa_result.get("answer", "Answer not available.")
        confidence = qa_result.get("score", 0.0)

        print(f"Backend: QA answer generated: {answer} with confidence {confidence}")

        return {
            "answer": answer,
            "confidence": confidence,
        }
    except Exception as e:
        print(f"Backend QA error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{document_id}/summary")
async def get_summary(document_id: str, complexity: str = "citizen"):
    """Get document summary at specified complexity level"""
    try:
        print(
            f"Backend: Received request for summary of document {document_id} "
            f"at complexity {complexity}"
        )
        placeholder_summary = (
            f"This is a placeholder summary for document {document_id} "
            f"at {complexity} complexity."
        )
        return {
            "summary": placeholder_summary,
            "complexity": complexity,
        }
    except Exception as e:
        print(f"Backend summary error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{document_id}/sentiment")
async def get_sentiment(document_id: str):
    """Get sentiment analysis for the document"""
    try:
        print(f"Backend: Received request for sentiment of document {document_id}")
        return {
            "positive": 0.6,
            "negative": 0.3,
            "neutral": 0.1,
        }
    except Exception as e:
        print(f"Backend sentiment error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
