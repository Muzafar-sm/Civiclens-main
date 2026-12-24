"""Search the caller's documents. Returns source passages, never generated text."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import require_csrf_user
from app.database import get_db
from app.models import User
from app.services.search import (
    MAX_QUERY_CHARS,
    MAX_RESULTS,
    SearchDocumentNotFoundError,
    search_passages,
)

router = APIRouter()


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(max_length=MAX_QUERY_CHARS)
    document_id: int | None = Field(default=None, gt=0, le=2**31 - 1)
    limit: int = Field(default=10, ge=1, le=MAX_RESULTS)


class PassageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chunk_id: int
    document_id: int
    filename: str
    page: int | None
    heading: str | None
    char_start: int
    char_end: int
    text: str
    score: float


class SearchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    match: Literal["all", "any", "none"]
    notices: list[str]
    passages: list[PassageResponse]


# POST, so search terms stay out of URLs, proxy logs and browser history.
@router.post("", response_model=SearchResponse)
def search_endpoint(
    body: SearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    try:
        return search_passages(
            db, body.query, owner_id=user.id, document_id=body.document_id, limit=body.limit
        )
    except SearchDocumentNotFoundError:
        raise HTTPException(status_code=404, detail="Document not found") from None
