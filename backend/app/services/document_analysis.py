"""Persist analysis lifecycle around DocumentAnalysisService.

Creates Insight rows, commits before provider calls, and records failures.
Does not implement chunking, prompts, or provider SDK details.

Ownership (Phase 1D.6): every entry point takes ``owner_id`` and resolves the
document through ``app.services.access``. Insights inherit ownership from
their document; an Insight is reachable only through its owned document.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.providers.base import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderError,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
    ProviderTimeoutError,
)
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.analysis_service import DocumentAnalysisService
from app.ai.services.exceptions import (
    AnalysisConfigurationError,
    AnalysisError,
    AnalysisLimitExceededError,
    EmptyDocumentError,
    EvidencePolicyError,
    InvalidPreparedTextError,
)
from app.ai.services.prompts import PROMPT_VERSION
from app.models import Document, Insight
from app.services.access import get_owned_document

logger = logging.getLogger(__name__)

ANALYSIS_STATUS_PROCESSING = "processing"
ANALYSIS_STATUS_COMPLETED = "completed"
ANALYSIS_STATUS_FAILED = "failed"

_READY_STATUS = "ready"
_ENGINE_STATUSES = (
    ANALYSIS_STATUS_PROCESSING,
    ANALYSIS_STATUS_COMPLETED,
    ANALYSIS_STATUS_FAILED,
)


class DocumentNotFoundError(Exception):
    """Document does not exist, is not owned by the caller, or is ownerless."""

    def __init__(self, document_id: int) -> None:
        self.document_id = document_id
        super().__init__(f"Document {document_id} not found")


class DocumentNotAnalysableError(Exception):
    """Document exists but is not in a state that can be analysed."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        self.status_code = status_code
        super().__init__(message)


class AnalysisInProgressError(Exception):
    """Another analysis for this document is already processing."""

    def __init__(self, insight_id: int) -> None:
        self.insight_id = insight_id
        super().__init__(
            f"Analysis already in progress for this document (insight_id={insight_id})."
        )


class InsightNotFoundError(Exception):
    """Insight missing or not owned by the requested document."""

    def __init__(self, insight_id: int) -> None:
        self.insight_id = insight_id
        super().__init__(f"Insight {insight_id} not found")


class AnalysisExecutionError(Exception):
    """Analysis failed after a processing Insight was persisted."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        insight: Insight,
    ) -> None:
        self.status_code = status_code
        self.insight = insight
        super().__init__(message)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_error_message(exc: BaseException) -> str:
    """Human-readable error without credentials or document body."""
    text = str(exc).strip() or exc.__class__.__name__
    if len(text) > 500:
        return text[:497] + "..."
    return text


def _http_status_for_exception(exc: BaseException) -> int:
    if isinstance(exc, ProviderConfigurationError):
        return 503
    if isinstance(exc, ProviderTimeoutError):
        return 504
    if isinstance(
        exc,
        (
            ProviderAuthenticationError,
            ProviderRequestError,
            ProviderInvalidResponseError,
            ProviderIncompleteResponseError,
            ProviderError,
        ),
    ):
        return 502
    if isinstance(exc, AnalysisLimitExceededError):
        return 413
    if isinstance(
        exc,
        (
            EmptyDocumentError,
            InvalidPreparedTextError,
            AnalysisConfigurationError,
            EvidencePolicyError,
            AnalysisError,
        ),
    ):
        return 502
    return 502


def _require_analysable_document(document: Document | None, document_id: int) -> Document:
    if document is None:
        raise DocumentNotFoundError(document_id)
    if document.status != _READY_STATUS:
        raise DocumentNotAnalysableError(
            f"Document status '{document.status}' cannot be analysed. "
            "Only documents with status 'ready' are accepted.",
            status_code=409,
        )
    if document.raw_text is None or not document.raw_text.strip():
        raise DocumentNotAnalysableError(
            "Document has no usable extracted text to analyse.",
            status_code=422,
        )
    return document


def _active_processing(session: Session, document_id: int) -> Insight | None:
    return (
        session.query(Insight)
        .filter(
            Insight.document_id == document_id,
            Insight.analysis_status == ANALYSIS_STATUS_PROCESSING,
        )
        .order_by(Insight.id.asc())
        .first()
    )


def _engine_insights_query(session: Session, document_id: int):
    return session.query(Insight).filter(
        Insight.document_id == document_id,
        Insight.analysis_status.in_(_ENGINE_STATUSES),
    )


def list_analysis_history(
    session: Session, document_id: int, *, owner_id: int
) -> list[Insight]:
    document = get_owned_document(session, document_id, owner_id)
    if document is None:
        raise DocumentNotFoundError(document_id)
    return (
        _engine_insights_query(session, document_id)
        .order_by(Insight.generated_at.desc(), Insight.id.desc())
        .all()
    )


def get_latest_completed_analysis(
    session: Session, document_id: int, *, owner_id: int
) -> Insight | None:
    document = get_owned_document(session, document_id, owner_id)
    if document is None:
        raise DocumentNotFoundError(document_id)
    return (
        _engine_insights_query(session, document_id)
        .filter(Insight.analysis_status == ANALYSIS_STATUS_COMPLETED)
        .order_by(Insight.completed_at.desc(), Insight.id.desc())
        .first()
    )


def get_analysis_insight(
    session: Session, document_id: int, insight_id: int, *, owner_id: int
) -> Insight:
    document = get_owned_document(session, document_id, owner_id)
    if document is None:
        raise DocumentNotFoundError(document_id)
    insight = session.get(Insight, insight_id)
    if (
        insight is None
        or insight.document_id != document_id
        or insight.analysis_status not in _ENGINE_STATUSES
    ):
        raise InsightNotFoundError(insight_id)
    return insight


def run_document_analysis(
    session: Session,
    document_id: int,
    analysis_service: DocumentAnalysisService,
    *,
    owner_id: int,
) -> Insight:
    """Create a processing Insight, analyse, then complete or fail the row.

    The processing row is committed before any provider call so failures leave
    an auditable failed Insight instead of rolling back the attempt.
    """
    # Ownership is checked before any Insight row or provider call exists.
    document = _require_analysable_document(
        get_owned_document(session, document_id, owner_id), document_id
    )

    active = _active_processing(session, document_id)
    if active is not None:
        raise AnalysisInProgressError(active.id)

    text = document.raw_text or ""
    input_hash = sha256_text(text)
    now = datetime.now()
    insight = Insight(
        document_id=document.id,
        summary=None,
        sentiment_label=None,
        sentiment_score=None,
        model_name=analysis_service.provider.model_name,
        generated_at=now,
        result_json=None,
        analysis_status=ANALYSIS_STATUS_PROCESSING,
        provider=analysis_service.provider.provider_name,
        prompt_version=analysis_service.prompt_version or PROMPT_VERSION,
        input_hash=input_hash,
        error_message=None,
        completed_at=None,
    )
    session.add(insight)
    try:
        session.commit()
    except IntegrityError as exc:
        # Partial unique index race: always surface as conflict, never 500.
        session.rollback()
        active = _active_processing(session, document_id)
        raise AnalysisInProgressError(
            active.id if active is not None else 0
        ) from exc

    session.refresh(insight)
    insight_id = insight.id
    # Document status is intentionally unchanged during AI analysis.

    try:
        result = analysis_service.analyze_document(text)
        if not isinstance(result, AnalysisResult):
            raise ProviderInvalidResponseError(
                "Analysis service returned an unexpected result type."
            )
        payload = result.model_dump(mode="json")
    except Exception as exc:
        # Log class name only — do not interpolate exception text (may echo content).
        logger.exception(
            "Document analysis failed for document_id=%s insight_id=%s (%s)",
            document_id,
            insight_id,
            exc.__class__.__name__,
        )
        failed = _mark_insight_failed(
            session,
            insight_id,
            error_message=_safe_error_message(exc),
        )
        if failed is None:
            raise
        raise AnalysisExecutionError(
            failed.error_message or "Analysis failed.",
            status_code=_http_status_for_exception(exc),
            insight=failed,
        ) from exc

    completed = session.get(Insight, insight_id)
    if completed is None:
        raise AnalysisExecutionError(
            "Processing insight disappeared before completion.",
            status_code=500,
            insight=insight,
        )
    completed.analysis_status = ANALYSIS_STATUS_COMPLETED
    completed.summary = result.executive_summary
    completed.result_json = payload
    completed.error_message = None
    completed.completed_at = datetime.now()
    completed.model_name = analysis_service.provider.model_name
    completed.provider = analysis_service.provider.provider_name
    completed.prompt_version = analysis_service.prompt_version or PROMPT_VERSION
    try:
        session.commit()
    except Exception as exc:
        logger.exception(
            "Failed to persist completed analysis document_id=%s insight_id=%s (%s)",
            document_id,
            insight_id,
            exc.__class__.__name__,
        )
        session.rollback()
        failed = _mark_insight_failed(
            session,
            insight_id,
            error_message="Failed to persist completed analysis result.",
        )
        if failed is None:
            raise AnalysisExecutionError(
                "Failed to persist completed analysis result.",
                status_code=500,
                insight=insight,
            ) from exc
        raise AnalysisExecutionError(
            failed.error_message or "Failed to persist completed analysis result.",
            status_code=500,
            insight=failed,
        ) from exc
    session.refresh(completed)
    return completed


def _mark_insight_failed(
    session: Session,
    insight_id: int,
    *,
    error_message: str,
) -> Insight | None:
    """Best-effort transition of a processing Insight to failed."""
    failed = session.get(Insight, insight_id)
    if failed is None:
        return None
    failed.analysis_status = ANALYSIS_STATUS_FAILED
    failed.error_message = error_message
    failed.completed_at = datetime.now()
    failed.result_json = None
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception(
            "Failed to persist failed analysis status for insight_id=%s",
            insight_id,
        )
        return session.get(Insight, insight_id)
    session.refresh(failed)
    return failed
