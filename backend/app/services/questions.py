"""Ask, answer and list questions. Answers quote the owner's documents only.

    ask_question      API: stores a ``queued`` question and returns at once
    answer_next       worker: searches, makes at most one provider call, verifies
    get/list/delete   API, always filtered by owner

A question is never run twice. If its worker dies, the call may already have been
billed, so the question fails and the user decides whether to ask again.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.providers.base import AnalysisProvider
from app.ai.services.answering import (
    ANSWER_PROMPT_VERSION,
    build_answer_request,
    verify_answer,
)
from app.auth.audit import record_event
from app.core.config import get_settings
from app.models import Question, QuestionSource
from app.models.types import db_now, db_now_plus, utcnow
from app.services.access import get_owned_document, require_owner_id
from app.services.document_analysis import safe_error_message
from app.services.limits import enforce_daily_limit
from app.services.search import (
    Passage,
    SearchDocumentNotFoundError,
    passages_for_question,
)

logger = logging.getLogger(__name__)

RECENT_QUESTIONS = 20


class QuestionNotFoundError(Exception):
    """Missing, or another user's."""


def _check_document(session: Session, document_id: int | None, owner_id: int) -> None:
    if document_id is not None and get_owned_document(session, document_id, owner_id) is None:
        raise SearchDocumentNotFoundError(document_id)


def ask_question(
    session: Session, text: str, *, owner_id: int, document_id: int | None = None
) -> Question:
    _check_document(session, document_id, owner_id)
    enforce_daily_limit(
        session,
        require_owner_id(owner_id),
        action="question.ask",
        limit=get_settings().questions_daily_limit_per_user,
        noun="questions",
    )
    question = Question(
        owner_id=owner_id,
        document_id=document_id,
        text=text,
        status="queued",
        created_at=utcnow(),
    )
    session.add(question)
    try:
        session.flush()
    except IntegrityError as exc:  # the document was deleted just now
        session.rollback()
        raise SearchDocumentNotFoundError(document_id) from exc
    record_event(
        session,
        actor=f"user:{owner_id}",
        action="question.ask",
        target_type="question",
        target_id=question.id,
    )
    session.commit()
    logger.info("Queued question_id=%s", question.id)
    return question


def get_question(session: Session, question_id: int, *, owner_id: int) -> Question:
    question = session.execute(
        select(Question).where(
            Question.id == question_id, Question.owner_id == require_owner_id(owner_id)
        )
    ).scalar_one_or_none()
    if question is None:
        raise QuestionNotFoundError(question_id)
    return question


def list_questions(
    session: Session, *, owner_id: int, document_id: int | None = None
) -> list[Question]:
    query = select(Question).where(Question.owner_id == require_owner_id(owner_id))
    if document_id is not None:
        query = query.where(Question.document_id == document_id)
    query = query.order_by(Question.id.desc()).limit(RECENT_QUESTIONS)
    return list(session.execute(query).scalars())


def delete_question(session: Session, question_id: int, *, owner_id: int) -> None:
    question = get_question(session, question_id, owner_id=owner_id)
    session.execute(
        delete(Question)
        .where(Question.id == question.id)
        .execution_options(synchronize_session=False)
    )
    session.commit()


def fail_interrupted(session: Session) -> int:
    """Fail questions whose worker died. They are not repeated."""
    failed = session.execute(
        update(Question)
        .where(Question.status == "processing", Question.lease_expires_at <= db_now())
        .values(
            status="failed",
            error_message="Answering was interrupted. Ask again to retry.",
            completed_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    ).rowcount
    session.commit()
    return failed


def answer_next(session: Session, provider: AnalysisProvider) -> bool:
    """Answer the oldest queued question. False when there is none."""
    question = session.execute(
        select(Question)
        .where(Question.status == "queued")
        .order_by(Question.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if question is None:
        session.rollback()
        return False
    question_id, owner_id, text = question.id, question.owner_id, question.text
    document_id = question.document_id
    question.status = "processing"
    question.lease_expires_at = db_now_plus(get_settings().analysis_lease_seconds)
    session.commit()

    sources: set[int] = set()
    try:
        passages = passages_for_question(
            session,
            text,
            owner_id=owner_id,
            document_id=document_id,
            limit=get_settings().question_max_passages,
        )
        session.commit()  # hold no transaction open during the provider call
        answer = _answer(text, passages, provider) if passages else None
        values = {"status": "insufficient", "answer": answer}
        if answer and answer["statements"]:
            values["status"] = "answered"
            sources = {
                c["document_id"] for s in answer["statements"] for c in s["citations"]
            }
    except Exception as exc:
        session.rollback()
        logger.exception("Question failed question_id=%s", question_id)
        values = {"status": "failed", "error_message": safe_error_message(exc)}
    _finish(session, question_id, provider, values, sources)
    return True


def _answer(text: str, passages: list[Passage], provider: AnalysisProvider) -> dict:
    texts = [passage.text for passage in passages]
    statements, dropped = verify_answer(
        provider.answer(build_answer_request(text, texts)), texts
    )
    return {
        "statements": [
            {
                "text": statement.text,
                "citations": [
                    {
                        "document_id": passages[q.passage].document_id,
                        "filename": passages[q.passage].filename,
                        "page": passages[q.passage].page,
                        "char_start": passages[q.passage].char_start + q.start,
                        "char_end": passages[q.passage].char_start + q.end,
                        "quote": q.quote,
                    }
                    for q in statement.quotations
                ],
            }
            for statement in statements
        ],
        "dropped_statements": dropped,
    }


def _finish(
    session: Session, question_id: int, provider: AnalysisProvider, values: dict, sources: set[int]
) -> None:
    called = provider.input_tokens or provider.output_tokens
    values |= {
        "completed_at": utcnow(),
        "model_name": provider.model_name if called or values["status"] == "answered" else None,
        "prompt_version": ANSWER_PROMPT_VERSION,
        "input_tokens": provider.input_tokens or None,
        "output_tokens": provider.output_tokens or None,
    }

    def write() -> bool:
        written = session.execute(
            update(Question)
            .where(Question.id == question_id, Question.status == "processing")
            .values(**values)
            .execution_options(synchronize_session=False)
        ).rowcount
        return written == 1

    if not write():
        session.rollback()  # deleted by the user, or already failed as interrupted
        return
    try:
        session.add_all(
            QuestionSource(question_id=question_id, document_id=d) for d in sorted(sources)
        )
        session.commit()
    except IntegrityError:
        # A quoted document was deleted meanwhile. Its text must not be stored.
        session.rollback()
        values |= {
            "status": "failed",
            "answer": None,
            "error_message": "A document used in the answer was deleted. Ask again.",
        }
        write()
        session.commit()
    logger.info("Question %s question_id=%s", values["status"], question_id)
