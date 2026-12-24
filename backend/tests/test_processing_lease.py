"""Processing lease, conditional writes and stale recovery (Phase 1D.6 Stage 4).

Time is the SQLite "database clock" (``db_clock``), moved without sleeping.
The provider is a fake: no OpenAI calls.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app.models import AuditEvent, Insight
from app.services.document_analysis import (
    ABANDONED_MESSAGE,
    AnalysisLeaseLostError,
    recover_expired_insight,
    renew_lease,
)
from tests.test_analysis_api import (
    FakeProvider,
    _clear_provider_override,
    _override_provider,
    post_analyze,
    work,
)

LEASE = 300
PARAGRAPH = "The council approved the library hours for evenings. "


@pytest.fixture
def other_session(db_session):
    """A second session, as another request/instance would use."""
    Session = sessionmaker(bind=db_session.get_bind())
    session = Session()
    yield session
    session.close()


@pytest.fixture
def small_chunks(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("ANALYSIS_CHUNK_SIZE", "200")
    monkeypatch.setenv("ANALYSIS_CHUNK_OVERLAP", "20")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _upload(client, text: str = PARAGRAPH) -> int:
    response = client.post(
        "/api/documents/upload", files={"file": ("m.txt", text.encode(), "text/plain")}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _analyze(client, doc_id, provider):
    _override_provider(provider)
    try:
        return post_analyze(client, doc_id)
    finally:
        _clear_provider_override()


def _row(session, insight_id) -> Insight:
    session.expire_all()
    return session.get(Insight, insight_id)


def _processing_row(session, doc_id, lease_expires_at):
    row = Insight(
        document_id=doc_id,
        generated_at=datetime.now(),
        analysis_status="processing",
        provider="fake",
        model_name="fake-model",
        lease_expires_at=lease_expires_at,
    )
    session.add(row)
    session.commit()
    return row.id


def _audits(session, action="insight.recover_abandoned"):
    session.expire_all()
    return session.query(AuditEvent).filter_by(action=action).all()


# --- lease lifecycle -----------------------------------------------------------


def test_lease_created_and_renewed_before_every_provider_call(
    client, small_chunks, db_clock, other_session
):
    doc_id = _upload(client, PARAGRAPH * 20)
    leases = []

    def on_call(_request):
        row = other_session.query(Insight).filter_by(document_id=doc_id).one()
        other_session.expire_all()
        leases.append(_row(other_session, row.id).lease_expires_at)
        db_clock.advance(10)

    provider = FakeProvider(on_analyze=on_call)
    response = _analyze(client, doc_id, provider)

    assert response.status_code == 200, response.text
    assert provider.calls >= 3  # multi-chunk: chunks + summary
    assert len(leases) == provider.calls
    assert leases == sorted(leases) and len(set(leases)) == len(leases)


def test_slow_but_live_analysis_is_never_recovered(client, small_chunks, db_clock, other_session):
    """Total runtime far beyond one lease; each call fits inside its lease."""
    doc_id = _upload(client, PARAGRAPH * 20)
    attempts = []

    def on_call(_request):
        db_clock.advance(LEASE - 100)  # 200s per call, renewed before each
        row = other_session.query(Insight).filter_by(document_id=doc_id).one()
        attempts.append(recover_expired_insight(other_session, row.id, actor="cli:test"))

    provider = FakeProvider(on_analyze=on_call)
    response = _analyze(client, doc_id, provider)

    assert response.status_code == 200, response.text
    assert response.json()["analysis_status"] == "completed"
    assert provider.calls * (LEASE - 100) > LEASE * 2
    assert attempts and not any(attempts)
    assert _audits(other_session) == []


def test_expired_lease_cannot_be_renewed(client, db_session, db_clock):
    """Regression: an expired lease is never resurrected, even if unrecovered."""
    doc_id = _upload(client)
    insight_id = _processing_row(db_session, doc_id, db_clock.now() + timedelta(seconds=5))
    db_clock.advance(6)

    with pytest.raises(AnalysisLeaseLostError):
        renew_lease(db_session, insight_id, LEASE, attempt=0)
    row = _row(db_session, insight_id)
    assert row.analysis_status == "processing"
    assert row.lease_expires_at <= db_clock.now()  # unchanged, still expired


def test_unleased_row_cannot_be_renewed(client, db_session):
    doc_id = _upload(client)
    insight_id = _processing_row(db_session, doc_id, None)
    with pytest.raises(AnalysisLeaseLostError):
        renew_lease(db_session, insight_id, LEASE, attempt=0)
    assert _row(db_session, insight_id).lease_expires_at is None


def test_live_lease_can_be_renewed(client, db_session, db_clock):
    doc_id = _upload(client)
    insight_id = _processing_row(db_session, doc_id, db_clock.now() + timedelta(seconds=5))
    renew_lease(db_session, insight_id, LEASE, attempt=0)
    remaining = (_row(db_session, insight_id).lease_expires_at - db_clock.now()).total_seconds()
    assert LEASE - 5 < remaining <= LEASE


def test_worker_stops_after_lease_expires_mid_run(client, small_chunks, db_clock, db_session):
    doc_id = _upload(client, PARAGRAPH * 20)

    def on_call(_request):
        db_clock.advance(LEASE + 1)  # this call outlives the lease

    provider = FakeProvider(on_analyze=on_call)
    insight_id = _analyze(client, doc_id, provider).json()["id"]

    assert provider.calls == 1  # no further paid call after the lease is lost
    assert _row(db_session, insight_id).analysis_status == "processing"

    # The next worker iteration requeues the job and spends its last attempt.
    work(provider)
    assert provider.calls == 2
    assert _row(db_session, insight_id).attempts == 2
    assert len(_audits(db_session, "insight.requeue_abandoned")) == 1

    # Attempts are used up: failed for good, with no further paid call.
    assert work(provider) is False
    assert provider.calls == 2
    row = _row(db_session, insight_id)
    assert row.analysis_status == "failed"
    assert row.error_message == ABANDONED_MESSAGE
    assert row.result_json is None
    assert [e.actor for e in _audits(db_session)] == ["system:analysis-worker"]


# --- recovery winning while a call is in flight ---------------------------------


def test_recovery_during_final_call_discards_late_result(client, db_clock, db_session, other_session):
    doc_id = _upload(client)  # single chunk: the only call is the last call
    won = []

    def on_call(_request):
        db_clock.advance(LEASE + 1)
        row = other_session.query(Insight).filter_by(document_id=doc_id).one()
        won.append(recover_expired_insight(other_session, row.id, actor="cli:ops"))

    provider = FakeProvider(on_analyze=on_call)
    response = _analyze(client, doc_id, provider)

    assert won == [True]
    row = _row(db_session, response.json()["id"])
    assert row.analysis_status == "failed"  # never overwritten to completed
    assert row.result_json is None and row.summary is None
    assert [e.actor for e in _audits(db_session)] == ["cli:ops"]  # winner only


def test_recovery_mid_run_stops_further_calls(client, small_chunks, db_clock, other_session):
    doc_id = _upload(client, PARAGRAPH * 20)

    def on_call(_request):
        if provider.calls == 1:
            db_clock.advance(LEASE + 1)
            row = other_session.query(Insight).filter_by(document_id=doc_id).one()
            assert recover_expired_insight(other_session, row.id, actor="cli:ops")

    provider = FakeProvider(on_analyze=on_call)
    response = _analyze(client, doc_id, provider)
    assert provider.calls == 1
    assert response.json()["analysis_status"] == "failed"
    assert len(_audits(other_session)) == 1


def test_late_failure_does_not_overwrite_recovered_row(client, db_clock, db_session, other_session):
    from app.ai.providers.base import ProviderRequestError

    doc_id = _upload(client)

    def on_call(_request):
        db_clock.advance(LEASE + 1)
        row = other_session.query(Insight).filter_by(document_id=doc_id).one()
        recover_expired_insight(other_session, row.id, actor="cli:ops")

    provider = FakeProvider(error=ProviderRequestError("boom"), on_analyze=on_call)
    response = _analyze(client, doc_id, provider)
    insight_id = response.json()["id"]
    assert _row(db_session, insight_id).error_message == ABANDONED_MESSAGE


# --- recovery by the next analyze request ----------------------------------------


def test_expired_lease_recovered_by_next_analyze(client, db_session, db_clock):
    doc_id = _upload(client)
    stale_id = _processing_row(db_session, doc_id, db_clock.now() - timedelta(seconds=1))

    provider = FakeProvider()
    response = _analyze(client, doc_id, provider)

    assert response.status_code == 200, response.text
    assert response.json()["id"] != stale_id
    stale = _row(db_session, stale_id)
    assert stale.analysis_status == "failed"
    assert stale.error_message == ABANDONED_MESSAGE
    events = _audits(db_session)
    assert len(events) == 1 and events[0].actor == f"user:{client.user_id}"
    assert events[0].target_id == str(stale_id)
    assert events[0].details["document_id"] == doc_id
    history = client.get(f"/api/documents/{doc_id}/insights").json()["items"]
    assert {item["id"] for item in history} == {stale_id, response.json()["id"]}


def test_live_lease_still_conflicts(client, db_session, db_clock):
    doc_id = _upload(client)
    live_id = _processing_row(db_session, doc_id, db_clock.now() + timedelta(seconds=60))
    provider = FakeProvider()
    response = _analyze(client, doc_id, provider)
    assert response.status_code == 409
    assert response.json()["detail"]["insight_id"] == live_id
    assert provider.calls == 0
    assert _row(db_session, live_id).analysis_status == "processing"
    assert _audits(db_session) == []


def test_pre_lease_processing_row_is_not_auto_recovered(client, db_session, db_clock):
    doc_id = _upload(client)
    unleased = _processing_row(db_session, doc_id, None)
    db_clock.advance(86_400 * 30)
    response = _analyze(client, doc_id, FakeProvider())
    assert response.status_code == 409
    assert _row(db_session, unleased).analysis_status == "processing"
    assert recover_expired_insight(db_session, unleased, actor="t") is False
    assert recover_expired_insight(db_session, unleased, actor="t", include_unleased=True)


def test_recovery_never_touches_non_processing_or_other_rows(client, db_session, db_clock):
    doc_id = _upload(client)
    other_doc = _upload(client, "Another council text for the library.")
    past = db_clock.now() - timedelta(seconds=10)
    rows = {}
    for status in ("completed", "failed", None):
        row = Insight(document_id=doc_id, generated_at=datetime.now(), analysis_status=status,
                      summary=f"keep-{status}", lease_expires_at=past)
        db_session.add(row)
        db_session.commit()
        rows[status] = row.id
    other = _processing_row(db_session, other_doc, past)

    for insight_id in rows.values():
        assert recover_expired_insight(db_session, insight_id, actor="t",
                                       include_unleased=True) is False
    for status, insight_id in rows.items():
        row = _row(db_session, insight_id)
        assert row.analysis_status == status and row.summary == f"keep-{status}"
    assert _row(db_session, other).analysis_status == "processing"  # untouched
    assert recover_expired_insight(db_session, other, actor="t") is True
    assert recover_expired_insight(db_session, other, actor="t") is False  # idempotent
    assert len(_audits(db_session)) == 1


def test_job_survives_a_database_failure_at_completion(
    client, db_session, db_clock, monkeypatch
):
    """The completion commit fails: the job stays leased and is run again later."""
    from sqlalchemy.orm import Session

    doc_id = _upload(client)
    real_commit = Session.commit

    def fail_after_call(_request):
        monkeypatch.setattr(
            Session, "commit", lambda self: (_ for _ in ()).throw(RuntimeError("db down"))
        )

    with pytest.raises(RuntimeError):
        _analyze(client, doc_id, FakeProvider(on_analyze=fail_after_call))
    monkeypatch.setattr(Session, "commit", real_commit)
    db_session.rollback()

    row = db_session.query(Insight).filter_by(document_id=doc_id).one()
    assert row.analysis_status == "processing" and row.lease_expires_at is not None
    db_clock.advance(LEASE + 1)
    assert work(FakeProvider())
    assert _row(db_session, row.id).analysis_status == "completed"


def test_audit_event_rolls_back_with_failed_recovery_commit(
    client, db_session, db_clock, monkeypatch
):
    doc_id = _upload(client)
    insight_id = _processing_row(db_session, doc_id, db_clock.now() - timedelta(seconds=1))
    from sqlalchemy.orm import Session

    monkeypatch.setattr(Session, "commit", lambda self: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        recover_expired_insight(db_session, insight_id, actor="t")
    monkeypatch.undo()
    db_session.rollback()
    assert _row(db_session, insight_id).analysis_status == "processing"
    assert _audits(db_session) == []


# --- CLI -----------------------------------------------------------------------


@pytest.fixture
def cli(db_session):
    import io

    from app.cli.__main__ import CliContext, main

    Session = sessionmaker(bind=db_session.get_bind())

    def run(argv, interactive=False, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        ctx = CliContext(Session, stdin=io.StringIO(stdin), stdout=out, stderr=err,
                         actor="cli:tester", interactive=interactive)
        return main(argv, ctx), out.getvalue(), err.getvalue()

    return run


def test_cli_list_and_recover_stale(client, db_session, db_clock, cli):
    doc_id = _upload(client)
    other_doc = _upload(client, "Second council text about the library.")
    stale = _processing_row(db_session, doc_id, db_clock.now() - timedelta(seconds=1))
    live = _processing_row(db_session, other_doc, db_clock.now() + timedelta(seconds=60))

    code, out, _ = cli(["analyses", "list-stale"])
    # Compare whole columns: a timestamp ending in the live id's digit must not match.
    listed = {tuple(line.split("\t")[:2]) for line in out.splitlines()[1:-1]}
    assert code == 0 and listed == {(str(stale), str(doc_id))}
    assert _row(db_session, stale).analysis_status == "processing"  # read-only

    code, out, _ = cli(["analyses", "recover-stale", "--dry-run"])
    assert code == 0 and "DRY RUN" in out
    assert _row(db_session, stale).analysis_status == "processing"

    code, _, err = cli(["analyses", "recover-stale"])  # non-interactive, no --yes
    assert code == 3 and "--yes" in err
    assert _row(db_session, stale).analysis_status == "processing"

    code, out, _ = cli(["analyses", "recover-stale", "--yes"])
    assert code == 0 and "Recovered 1 of 1." in out
    assert _row(db_session, stale).analysis_status == "failed"
    assert _row(db_session, live).analysis_status == "processing"
    assert [e.actor for e in _audits(db_session)] == ["cli:tester"]

    code, out, _ = cli(["analyses", "recover-stale", "--yes"])
    assert code == 0 and "Nothing to recover." in out


def test_cli_unleased_rows_need_explicit_flag(client, db_session, cli):
    doc_id = _upload(client)
    unleased = _processing_row(db_session, doc_id, None)
    assert "Nothing to recover." in cli(["analyses", "recover-stale", "--yes"])[1]
    code, out, _ = cli(["analyses", "recover-stale", "--include-unleased", "--yes"])
    assert code == 0 and "Recovered 1 of 1." in out
    assert _row(db_session, unleased).analysis_status == "failed"
