"""HTTP endpoints for explicit document analysis and insight history.

All routes require a session and inherit document ownership (Phase 1D.6).
Analyze is a state change and also requires Origin + CSRF. Ownership is
resolved before any Insight row is written. Provider calls happen only in the
worker (``python -m app.worker``), never in a request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_csrf_user
from app.database import get_db
from app.models import Insight, User
from app.schemas.insights import (
    InsightDetailResponse,
    InsightHistoryItem,
    InsightHistoryResponse,
)
from app.services.document_analysis import (
    AnalysisInProgressError,
    DocumentNotAnalysableError,
    DocumentNotFoundError,
    InsightNotFoundError,
    cancel_analysis,
    get_analysis_insight,
    get_latest_completed_analysis,
    list_analysis_history,
    request_analysis,
)
from app.services.limits import DailyLimitError

router = APIRouter()


def _detail_response(insight: Insight) -> InsightDetailResponse:
    status = insight.analysis_status or "failed"
    return InsightDetailResponse(
        id=insight.id,
        document_id=insight.document_id,
        analysis_status=status,  # type: ignore[arg-type]
        provider=insight.provider,
        model_name=insight.model_name,
        prompt_version=insight.prompt_version,
        input_hash=insight.input_hash,
        generated_at=insight.generated_at,
        completed_at=insight.completed_at,
        error_message=insight.error_message,
        attempts=insight.attempts,
        progress_done=insight.progress_done,
        progress_total=insight.progress_total,
        summary=insight.summary,
        result_json=insight.result_json if status == "completed" else None,
    )


def _history_item(insight: Insight) -> InsightHistoryItem:
    status = insight.analysis_status or "failed"
    return InsightHistoryItem(
        id=insight.id,
        document_id=insight.document_id,
        analysis_status=status,  # type: ignore[arg-type]
        provider=insight.provider,
        model_name=insight.model_name,
        prompt_version=insight.prompt_version,
        input_hash=insight.input_hash,
        generated_at=insight.generated_at,
        completed_at=insight.completed_at,
        error_message=insight.error_message,
        attempts=insight.attempts,
        progress_done=insight.progress_done,
        progress_total=insight.progress_total,
        summary=insight.summary,
    )


@router.post(
    "/{document_id}/analyze",
    response_model=InsightDetailResponse,
    status_code=202,
)
def analyze_document_endpoint(
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    """Queue an analysis. Poll the returned insight until it is finished."""
    try:
        insight = request_analysis(db, document_id, owner_id=user.id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    except DocumentNotAnalysableError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except DailyLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail={"code": "analysis_quota_exceeded", "message": str(exc)},
        ) from exc
    except AnalysisInProgressError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "insight_id": exc.insight_id,
            },
        ) from exc
    return _detail_response(insight)


@router.post(
    "/{document_id}/insights/{insight_id}/cancel",
    response_model=InsightDetailResponse,
)
def cancel_analysis_endpoint(
    document_id: int,
    insight_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_csrf_user),
):
    """Cancel a queued or running analysis. Finished analyses are unchanged."""
    try:
        insight = cancel_analysis(db, document_id, insight_id, owner_id=user.id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    except InsightNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Insight not found") from exc
    return _detail_response(insight)


@router.get(
    "/{document_id}/insights",
    response_model=InsightHistoryResponse,
)
def list_document_insights(
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return analysis-engine history newest-first. Excludes legacy pipeline rows."""
    try:
        items = list_analysis_history(db, document_id, owner_id=user.id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    return InsightHistoryResponse(
        document_id=document_id,
        items=[_history_item(item) for item in items],
    )


@router.get(
    "/{document_id}/insights/latest",
    response_model=InsightDetailResponse,
)
def get_latest_document_insight(
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return the latest successful analysis by completed_at, then id."""
    try:
        insight = get_latest_completed_analysis(db, document_id, owner_id=user.id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    if insight is None:
        raise HTTPException(
            status_code=404,
            detail="No successful analysis found for this document",
        )
    return _detail_response(insight)


@router.get(
    "/{document_id}/insights/{insight_id}",
    response_model=InsightDetailResponse,
)
def get_document_insight(
    document_id: int,
    insight_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        insight = get_analysis_insight(db, document_id, insight_id, owner_id=user.id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Document not found") from exc
    except InsightNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Insight not found") from exc
    return _detail_response(insight)
