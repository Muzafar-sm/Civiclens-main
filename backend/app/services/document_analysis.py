"""Queue, run and record document analyses. The Insight row is the job.

    request_analysis   API: inserts a ``queued`` row and returns at once
    claim_next_insight worker: queued -> processing, takes a lease
    execute_insight    worker: runs the engine, then completed or failed
    cancel_analysis    API: queued or processing -> cancelled
    sweep_stale        worker: an expired lease is requeued, or failed once
                       ANALYSIS_MAX_ATTEMPTS runs have been used

Ownership (Phase 1D.6): API entry points take ``owner_id`` and resolve the
document through ``app.services.access``. Workers act on already-queued rows.

Leases use the database clock. Before every provider call the worker renews its
lease, which succeeds only while the row is still processing, the lease has not
expired and ``attempts`` is the number it claimed. Zero rows means the job was
cancelled, recovered or given to another worker, so it stops before another
paid call. Completion and failure writes carry the same conditions, so a late
worker can never overwrite someone else's attempt.

Finished parts of a long document are saved in ``result_json`` with each lease
renewal, as ``{"checkpoint": {"key", "chunks"}}``. A restarted job, or a new
request after a failure or cancellation, continues from them instead of paying
again. The API returns ``result_json`` only for completed analyses. Rows without a lease are
recovered only by the admin CLI with ``--include-unleased``.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.providers.base import ProviderError, ProviderInvalidResponseError
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.analysis_service import DocumentAnalysisService
from app.ai.services.exceptions import AnalysisError, AnalysisLimitExceededError
from app.ai.services.planning import plan_analysis
from app.ai.services.prompts import PROMPT_VERSION
from app.auth.audit import record_event
from app.core.config import get_settings
from app.models import AuditEvent, Document, Insight, User
from app.models.types import db_now, db_now_plus, utcnow
from app.services.access import get_owned_document

logger = logging.getLogger(__name__)

ANALYSIS_STATUS_QUEUED = "queued"
ANALYSIS_STATUS_PROCESSING = "processing"
ANALYSIS_STATUS_COMPLETED = "completed"
ANALYSIS_STATUS_FAILED = "failed"
ANALYSIS_STATUS_CANCELLED = "cancelled"

_READY_STATUS = "ready"
_ACTIVE_STATUSES = (ANALYSIS_STATUS_QUEUED, ANALYSIS_STATUS_PROCESSING)
_ENGINE_STATUSES = (
    ANALYSIS_STATUS_QUEUED,
    ANALYSIS_STATUS_CANCELLED,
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


class AnalysisQuotaExceededError(Exception):
    """The user has reached the daily analysis limit."""


class JobReleased(Exception):
    """Raised between provider calls when the worker is shutting down."""


class AnalysisLeaseLostError(Exception):
    """The processing lease expired or the row left 'processing'."""


ABANDONED_MESSAGE = (
    "Analysis was abandoned before completion (its processing lease expired). "
    "No result was saved. You can run the analysis again."
)


def _processing(insight_id: int):
    return (Insight.id == insight_id, Insight.analysis_status == ANALYSIS_STATUS_PROCESSING)


def _claimed(insight_id: int, attempt: int):
    return (*_processing(insight_id), Insight.attempts == attempt)


def renew_lease(
    session: Session, insight_id: int, lease_seconds: int, *, attempt: int, **progress: Any
) -> None:
    """Extend the lease only if still processing and NOT already expired.

    An expired lease is never resurrected, even if nobody has recovered the
    row yet: the worker must stop. Commits on success.
    """
    result = session.execute(
        update(Insight)
        .where(*_claimed(insight_id, attempt), Insight.lease_expires_at > db_now())
        .values(lease_expires_at=db_now_plus(lease_seconds), **progress)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        session.rollback()
        raise AnalysisLeaseLostError(insight_id)
    session.commit()


def recover_expired_insight(
    session: Session,
    insight_id: int,
    *,
    actor: str,
    include_unleased: bool = False,
) -> bool:
    """Mark an abandoned processing Insight failed. True only for the winner.

    The status change and its audit event commit in one transaction, and the
    event is written only when this call's UPDATE changed the row.
    """
    expired = Insight.lease_expires_at <= db_now()
    if include_unleased:
        expired = or_(Insight.lease_expires_at.is_(None), expired)
    row = session.execute(
        update(Insight)
        .where(*_processing(insight_id), expired)
        .values(
            analysis_status=ANALYSIS_STATUS_FAILED,
            error_message=ABANDONED_MESSAGE,
            completed_at=datetime.now(),
        )
        .returning(Insight.document_id, Insight.lease_expires_at, Insight.generated_at)
        .execution_options(synchronize_session=False)
    ).first()
    if row is None:
        session.rollback()
        return False
    record_event(
        session,
        actor=actor,
        action="insight.recover_abandoned",
        target_type="insight",
        target_id=insight_id,
        details={
            "document_id": row.document_id,
            "lease_expires_at": row.lease_expires_at.isoformat()
            if row.lease_expires_at
            else None,
            "generated_at": row.generated_at.isoformat(),
        },
    )
    session.commit()
    logger.warning("Recovered abandoned analysis insight_id=%s", insight_id)
    return True


def list_stale_insights(session: Session, *, include_unleased: bool = False) -> list[Insight]:
    """Processing rows whose lease has expired (database clock), oldest first."""
    expired = Insight.lease_expires_at <= db_now()
    if include_unleased:
        expired = or_(Insight.lease_expires_at.is_(None), expired)
    return list(
        session.execute(
            select(Insight)
            .where(Insight.analysis_status == ANALYSIS_STATUS_PROCESSING, expired)
            .order_by(Insight.id.asc())
        ).scalars()
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_error_message(exc: BaseException) -> str:
    """The message of our own errors; anything else could quote internals."""
    if isinstance(exc, (ProviderError, AnalysisError)):
        return str(exc)[:500] or exc.__class__.__name__
    return "Analysis failed unexpectedly. No result was saved."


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


def _active_analysis(session: Session, document_id: int) -> Insight | None:
    return (
        session.query(Insight)
        .filter(
            Insight.document_id == document_id,
            Insight.analysis_status.in_(_ACTIVE_STATUSES),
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


def _checkpoint_key(input_hash: str, model_name: str) -> str:
    """Finished parts fit only the same text, prompt, model and chunk settings."""
    settings = get_settings()
    return sha256_text(
        f"{input_hash}|{PROMPT_VERSION}|{model_name}|{settings.openai_reasoning_effort}|"
        f"{settings.analysis_chunk_size}|{settings.analysis_chunk_overlap}"
    )


def _has_checkpoint(insight: Insight | None) -> bool:
    return (
        insight is not None
        and isinstance(insight.result_json, dict)
        and "checkpoint" in insight.result_json
    )


def _load_checkpoint(insight: Insight, key: str) -> list[AnalysisResult]:
    if not _has_checkpoint(insight) or insight.result_json["checkpoint"]["key"] != key:
        return []
    return [
        AnalysisResult.model_validate(chunk)
        for chunk in insight.result_json["checkpoint"]["chunks"]
    ]


def _take_saved_parts(session: Session, document_id: int) -> dict | None:
    """Move finished parts out of the latest attempt if it failed or was cancelled."""
    latest = (
        _engine_insights_query(session, document_id).order_by(Insight.id.desc()).first()
    )
    if not _has_checkpoint(latest) or latest.analysis_status not in (
        ANALYSIS_STATUS_FAILED,
        ANALYSIS_STATUS_CANCELLED,
    ):
        return None
    saved, latest.result_json = latest.result_json, None
    return saved


def _enforce_daily_limit(session: Session, owner_id: int) -> None:
    limit = get_settings().analysis_daily_limit_per_user
    # The row lock makes concurrent requests by one user count each other.
    session.execute(select(User.id).where(User.id == owner_id).with_for_update())
    # Audit events, not Insights: deleting a document must not refund the limit.
    used = session.execute(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.occurred_at > utcnow() - timedelta(hours=24),
            AuditEvent.action == "analysis.request",
            AuditEvent.actor == f"user:{owner_id}",
        )
    ).scalar_one()
    if used >= limit:
        session.rollback()
        raise AnalysisQuotaExceededError(
            f"You have reached the limit of {limit} analyses in 24 hours."
        )


def request_analysis(session: Session, document_id: int, *, owner_id: int) -> Insight:
    """Queue an analysis of the owner's document. No provider call is made here."""
    document = _require_analysable_document(
        get_owned_document(session, document_id, owner_id), document_id
    )
    try:
        # Refused here, a too large document costs neither money nor quota.
        plan_analysis(document.raw_text, get_settings())
    except AnalysisLimitExceededError as exc:
        raise DocumentNotAnalysableError(str(exc), status_code=413) from exc
    active = _active_analysis(session, document_id)
    if active is not None and not recover_expired_insight(
        session, active.id, actor=f"user:{owner_id}"
    ):
        # Queued, a live lease, or a pre-lease row only the CLI may recover.
        raise AnalysisInProgressError(active.id)
    _enforce_daily_limit(session, owner_id)

    insight = Insight(
        document_id=document_id,
        generated_at=datetime.now(),
        analysis_status=ANALYSIS_STATUS_QUEUED,
        prompt_version=PROMPT_VERSION,
        input_hash=sha256_text(document.raw_text or ""),
        result_json=_take_saved_parts(session, document_id),
    )
    session.add(insight)
    try:
        session.flush()
        record_event(
            session,
            actor=f"user:{owner_id}",
            action="analysis.request",
            target_type="insight",
            target_id=insight.id,
            details={"document_id": document_id},
        )
        session.commit()
    except IntegrityError as exc:
        # Lost a race: another request queued first, or the document was deleted.
        session.rollback()
        if get_owned_document(session, document_id, owner_id) is None:
            raise DocumentNotFoundError(document_id) from exc
        active = _active_analysis(session, document_id)
        raise AnalysisInProgressError(active.id if active is not None else 0) from exc
    logger.info("Queued analysis insight_id=%s document_id=%s", insight.id, document_id)
    return insight


def cancel_analysis(
    session: Session, document_id: int, insight_id: int, *, owner_id: int
) -> Insight:
    """Stop a queued or running analysis. A finished one is returned unchanged.

    A provider call already in flight is not interrupted; its result is dropped.
    """
    get_analysis_insight(session, document_id, insight_id, owner_id=owner_id)
    session.execute(
        update(Insight)
        .where(Insight.id == insight_id, Insight.analysis_status.in_(_ACTIVE_STATUSES))
        .values(analysis_status=ANALYSIS_STATUS_CANCELLED, completed_at=datetime.now())
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.expire_all()
    return get_analysis_insight(session, document_id, insight_id, owner_id=owner_id)


def claim_next_insight(session: Session) -> Insight | None:
    """Take the oldest queued job. Concurrent workers never claim the same row."""
    insight = session.execute(
        select(Insight)
        .where(Insight.analysis_status == ANALYSIS_STATUS_QUEUED)
        .order_by(Insight.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if insight is None:
        session.rollback()
        return None
    insight.analysis_status = ANALYSIS_STATUS_PROCESSING
    insight.attempts += 1
    insight.lease_expires_at = db_now_plus(get_settings().analysis_lease_seconds)
    session.commit()
    return insight


def _requeue(session: Session, insight_id: int, attempt: int, *conditions, **values) -> bool:
    requeued = session.execute(
        update(Insight)
        .where(*_claimed(insight_id, attempt), *conditions)
        .values(analysis_status=ANALYSIS_STATUS_QUEUED, lease_expires_at=None, **values)
        .execution_options(synchronize_session=False)
    ).rowcount
    return requeued == 1


def sweep_stale(session: Session) -> int:
    """Requeue jobs whose worker died, or fail them when attempts are used up."""
    max_attempts = get_settings().analysis_max_attempts
    stale = [(row.id, row.attempts) for row in list_stale_insights(session)]
    session.rollback()
    handled = 0
    for insight_id, attempt in stale:
        if attempt >= max_attempts:
            handled += recover_expired_insight(
                session, insight_id, actor="system:analysis-worker"
            )
        elif _requeue(session, insight_id, attempt, Insight.lease_expires_at <= db_now()):
            record_event(
                session,
                actor="system:analysis-worker",
                action="insight.requeue_abandoned",
                target_type="insight",
                target_id=insight_id,
                details={"attempt": attempt},
            )
            session.commit()
            logger.warning("Requeued abandoned analysis insight_id=%s", insight_id)
            handled += 1
        else:
            session.rollback()
    return handled


def execute_insight(
    session: Session,
    insight: Insight,
    analysis_service: DocumentAnalysisService,
    *,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[], None] = lambda: None,
) -> None:
    """Run a claimed job to its end. Failures are recorded on the row, not raised."""
    insight_id, attempt, document_id = insight.id, insight.attempts, insight.document_id
    provider = analysis_service.provider
    settings = get_settings()
    lease_seconds = settings.analysis_lease_seconds
    text = session.execute(
        select(Document.raw_text).where(Document.id == document_id)
    ).scalar_one_or_none()
    key = _checkpoint_key(sha256_text(text or ""), provider.model_name)
    finished = _load_checkpoint(insight, key)
    saved = 0
    started = time.monotonic()
    session.commit()  # hold no transaction open during provider calls

    def before_provider_call(
        done: int, total: int, results: list[AnalysisResult]
    ) -> None:
        nonlocal saved
        # Saved first, so neither a shutdown nor the time limit loses a paid part.
        checkpoint = {"key": key, "chunks": [r.model_dump(mode="json") for r in results]}
        renew_lease(
            session,
            insight_id,
            lease_seconds,
            attempt=attempt,
            progress_done=done,
            progress_total=total,
            result_json={"checkpoint": checkpoint} if results else None,
        )
        saved = len(results)
        on_progress()
        if should_stop():
            raise JobReleased(insight_id)
        if time.monotonic() - started >= settings.analysis_max_seconds:
            raise AnalysisLimitExceededError(
                f"Analysis reached its time limit of {settings.analysis_max_seconds:.0f} seconds."
            )

    try:
        result = analysis_service.analyze_document(
            text or "",
            before_provider_call=before_provider_call,
            finished_chunks=finished,
        )
        if not isinstance(result, AnalysisResult):
            raise ProviderInvalidResponseError(
                "Analysis service returned an unexpected result type."
            )
        values = {
            "analysis_status": ANALYSIS_STATUS_COMPLETED,
            "summary": result.executive_summary,
            "result_json": result.model_dump(mode="json"),
            "error_message": None,
            "progress_done": Insight.progress_total,
        }
    except JobReleased:
        # A planned shutdown is not a failed attempt.
        if _requeue(session, insight_id, attempt, attempts=attempt - 1):
            logger.info("Returned insight_id=%s to the queue for shutdown", insight_id)
        session.commit()
        return
    except AnalysisLeaseLostError:
        logger.warning("Stopped insight_id=%s: cancelled or lease lost", insight_id)
        return
    except Exception as exc:
        logger.exception("Document analysis failed insight_id=%s", insight_id)
        values = {
            "analysis_status": ANALYSIS_STATUS_FAILED,
            "error_message": _safe_error_message(exc)
            + (f" {saved} finished parts are saved. Run it again to continue." if saved else ""),
        }
    _finish(session, insight_id, attempt, provider, values)


def _finish(session: Session, insight_id: int, attempt: int, provider, values: dict) -> None:
    """Write the outcome only if this attempt still holds the job."""
    values |= {
        "completed_at": datetime.now(),
        "provider": provider.provider_name,
        "model_name": provider.model_name,
        "input_tokens": provider.input_tokens or None,
        "output_tokens": provider.output_tokens or None,
    }
    written = session.execute(
        update(Insight)
        .where(*_claimed(insight_id, attempt))
        .values(**values)
        .execution_options(synchronize_session=False)
    ).rowcount
    session.commit()
    if written != 1:
        logger.warning("Discarded late outcome for insight_id=%s", insight_id)
        return
    logger.info(
        "Analysis %s insight_id=%s attempt=%s input_tokens=%s output_tokens=%s",
        values["analysis_status"],
        insight_id,
        attempt,
        values["input_tokens"],
        values["output_tokens"],
    )
