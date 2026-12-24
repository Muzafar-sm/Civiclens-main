"""Workers: ``python -m app.worker`` runs analyses, ``... app.worker questions`` answers.

Questions have their own process, so a long analysis cannot hold them up.

One process runs one job at a time, so the number of worker processes is
the concurrency limit towards the provider. Workers share nothing but the
database and can be started, stopped or killed at any time.

SIGTERM/SIGINT: the provider call in flight finishes. An analysis then goes back
to the queue; a question is complete. Give the process at least OPENAI_CALL_DEADLINE_SECONDS to stop.
"""

from __future__ import annotations

import logging
import signal
import sys
import tempfile
import threading
from pathlib import Path

from sqlalchemy.orm import Session

from app.ai.providers.base import AnalysisProvider
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from app.ai.services.analysis_service import DocumentAnalysisService
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database import SessionLocal, get_engine
from app.services.document_analysis import claim_next_insight, execute_insight, sweep_stale
from app.services.questions import answer_next, fail_interrupted

logger = logging.getLogger(__name__)

IDLE_SECONDS = 2
ERROR_SECONDS = 10
# Touched while the worker makes progress; the container health check reads its age.
HEARTBEAT = Path(tempfile.gettempdir()) / "civiclens-worker-heartbeat"

_stop = threading.Event()


def run_once(session: Session, provider: AnalysisProvider | None = None) -> bool:
    """Recover abandoned jobs, then run one queued job. False when idle."""
    sweep_stale(session)
    # Built before claiming, so a configuration error does not use up an attempt.
    service = DocumentAnalysisService(provider or OpenAIAnalysisProvider())
    insight = claim_next_insight(session)
    if insight is None:
        return False
    execute_insight(
        session, insight, service, should_stop=_stop.is_set, on_progress=HEARTBEAT.touch
    )
    return True


def answer_once(session: Session, provider: AnalysisProvider | None = None) -> bool:
    """Fail interrupted questions, then answer one. False when idle."""
    fail_interrupted(session)
    return answer_next(session, provider or OpenAIAnalysisProvider())


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else "analyses"
    run = {"analyses": run_once, "questions": answer_once}[kind]
    configure_logging(get_settings().log_level)
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: _stop.set())
    logger.info("Worker for %s started", kind)
    while not _stop.is_set():
        try:
            with SessionLocal(bind=get_engine()) as session:
                busy = run(session)
            HEARTBEAT.touch()
            if not busy:
                _stop.wait(IDLE_SECONDS)
        except Exception:
            # Usually the database. A lost job keeps its lease and is swept later.
            logger.exception("Worker iteration failed")
            _stop.wait(ERROR_SECONDS)
    logger.info("Worker for %s stopped", kind)


if __name__ == "__main__":
    main()
