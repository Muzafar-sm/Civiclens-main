"""Questions answered from the caller's documents. Providers run only in the worker."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_csrf_user
from app.database import get_db
from app.models import User
from app.services.limits import DailyLimitError
from app.services.search import SearchDocumentNotFoundError
from app.services.questions import (
    QuestionNotFoundError,
    ask_question,
    delete_question,
    get_question,
    list_questions,
)

router = APIRouter()


DocumentId = Annotated[int, Field(gt=0, le=2**31 - 1)]


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # PostgreSQL cannot store NUL.
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=3, max_length=500, pattern=r"^[^\x00]*$"
        ),
    ]
    document_id: DocumentId | None = None


class QuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int | None
    text: str
    status: Literal["queued", "processing", "answered", "insufficient", "failed"]
    answer: dict[str, Any] | None
    error_message: str | None
    model_name: str | None
    created_at: datetime
    completed_at: datetime | None


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Question not found")


@router.post("", response_model=QuestionResponse, status_code=202)
def ask_endpoint(
    body: QuestionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    """Store the question. Poll it until its status is final."""
    try:
        return ask_question(
            db, body.question, owner_id=user.id, document_id=body.document_id
        )
    except SearchDocumentNotFoundError:
        raise HTTPException(status_code=404, detail="Document not found") from None
    except DailyLimitError as exc:
        raise HTTPException(
            status_code=429, detail={"code": "question_quota_exceeded", "message": str(exc)}
        ) from exc


@router.get("", response_model=list[QuestionResponse])
def list_endpoint(
    document_id: DocumentId | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The most recent questions, newest first, optionally about one document."""
    return list_questions(db, owner_id=user.id, document_id=document_id)


@router.get("/{question_id}", response_model=QuestionResponse)
def get_endpoint(
    question_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    try:
        return get_question(db, question_id, owner_id=user.id)
    except QuestionNotFoundError:
        raise _not_found() from None


@router.delete("/{question_id}", status_code=204)
def delete_endpoint(
    question_id: int, db: Session = Depends(get_db), user: User = Depends(require_csrf_user)
):
    try:
        delete_question(db, question_id, owner_id=user.id)
    except QuestionNotFoundError:
        raise _not_found() from None
