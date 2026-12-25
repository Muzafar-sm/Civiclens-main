"""Phase 1F: queueing, fencing, cancellation, retries, limits and shutdown."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app import worker
from app.ai.providers.base import AnalysisRequest, ProviderRequestError, ProviderTransientError
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from app.core.config import get_settings
from app.models import Insight
from app.services.document_analysis import claim_next_insight, execute_insight
from app.ai.services.analysis_service import DocumentAnalysisService
from tests.auth_helpers import PASSWORD_B, login_test_client, make_settings, make_user
from tests.test_analysis_api import FakeProvider, _analysis_result, work
from tests.test_processing_lease import LEASE, PARAGRAPH, _upload, cli, small_chunks  # noqa: F401


@pytest.fixture
def queued(client):
    doc_id = _upload(client)
    return doc_id, client.post(f"/api/documents/{doc_id}/analyze").json()["id"]


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr("app.ai.services.analysis_service.time.sleep", waits.append)
    return waits


def _get(client, queued):
    return client.get(f"/api/documents/{queued[0]}/insights/{queued[1]}").json()


def test_request_only_queues_and_a_second_request_conflicts(client, queued):
    assert _get(client, queued)["analysis_status"] == "queued"
    again = client.post(f"/api/documents/{queued[0]}/analyze")
    assert again.status_code == 409
    assert again.json()["detail"]["insight_id"] == queued[1]


def test_jobs_run_oldest_first_then_the_worker_is_idle(client, queued):
    second = _upload(client, "Another text: approved the library hours.")
    client.post(f"/api/documents/{second}/analyze")
    provider = FakeProvider()
    assert work(provider)
    assert _get(client, queued)["analysis_status"] == "completed"
    assert work(provider)
    assert work(provider) is False
    assert provider.calls == 2


def test_stalled_worker_cannot_touch_the_next_attempt(client, queued, db_session, db_clock):
    """A worker stalls past its lease while the job is requeued and re-claimed."""
    fresh = FakeProvider(result=_analysis_result(summary="From the second attempt."))

    def stall(_request):
        db_clock.advance(LEASE + 1)
        assert work(fresh)

    assert work(FakeProvider(result=_analysis_result(summary="Too late."), on_analyze=stall))
    body = _get(client, queued)
    assert (body["analysis_status"], body["summary"]) == ("completed", "From the second attempt.")
    assert body["attempts"] == 2


def test_cancel_queued_job_never_calls_the_provider(client, queued):
    url = f"/api/documents/{queued[0]}/insights/{queued[1]}/cancel"
    assert client.post(url).json()["analysis_status"] == "cancelled"
    provider = FakeProvider()
    assert work(provider) is False and provider.calls == 0
    assert client.post(f"/api/documents/{queued[0]}/analyze").status_code == 202


def test_cancel_while_running_stops_before_the_next_paid_call(client, small_chunks):  # noqa: F811
    doc_id = _upload(client, PARAGRAPH * 20)
    insight_id = client.post(f"/api/documents/{doc_id}/analyze").json()["id"]
    url = f"/api/documents/{doc_id}/insights/{insight_id}"
    provider = FakeProvider(on_analyze=lambda _r: client.post(f"{url}/cancel"))
    assert work(provider)
    assert provider.calls == 1
    body = client.get(url).json()
    assert body["analysis_status"] == "cancelled" and body["result_json"] is None


def test_cancel_leaves_a_finished_analysis_alone(client, queued):
    work(FakeProvider())
    url = f"/api/documents/{queued[0]}/insights/{queued[1]}/cancel"
    assert client.post(url).json()["analysis_status"] == "completed"


def test_cancel_requires_ownership_and_csrf(client, client_factory, db_session, queued):
    make_user(db_session, "bob@example.test", PASSWORD_B)
    bob = login_test_client(client_factory(), "bob@example.test", PASSWORD_B)
    url = f"/api/documents/{queued[0]}/insights/{queued[1]}/cancel"
    assert bob.post(url).status_code == 404
    assert client_factory().post(url).status_code == 401
    assert client.post(url, headers={"X-CSRF-Token": "bad"}).status_code == 403
    assert _get(client, queued)["analysis_status"] == "queued"


def test_transient_failure_repeats_only_the_failed_call(client, small_chunks, no_sleep):  # noqa: F811
    doc_id = _upload(client, PARAGRAPH * 20)
    insight_id = client.post(f"/api/documents/{doc_id}/analyze").json()["id"]
    prompts = []

    def flaky(request):
        prompts.append(request.text)
        if len(prompts) == 2:
            raise ProviderTransientError("OpenAI API error (status 429).")

    assert work(FakeProvider(on_analyze=flaky))
    body = client.get(f"/api/documents/{doc_id}/insights/{insight_id}").json()
    assert body["analysis_status"] == "completed"
    assert len(prompts) == len(set(prompts)) + 1  # one repeat, nothing re-paid
    assert body["progress_done"] == body["progress_total"] == len(set(prompts))
    assert no_sleep == [5]


def test_transient_failures_give_up(client, queued, no_sleep):
    provider = FakeProvider(error=ProviderTransientError("AI service error (status 503)."))
    work(provider)
    assert provider.calls == 3 and no_sleep == [5, 20]
    assert _get(client, queued)["error_message"] == "AI service error (status 503)."


def test_unexpected_error_text_is_not_shown(client, queued, monkeypatch):
    monkeypatch.setattr(
        DocumentAnalysisService, "analyze_document",
        MagicMock(side_effect=KeyError("internal detail")),
    )
    work(FakeProvider())
    body = _get(client, queued)
    assert body["analysis_status"] == "failed" and "internal" not in body["error_message"]


def test_daily_limit_survives_document_deletion(client, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DAILY_LIMIT_PER_USER", "1")
    get_settings.cache_clear()
    first = _upload(client)
    assert client.post(f"/api/documents/{first}/analyze").status_code == 202
    assert client.delete(f"/api/documents/{first}").status_code == 204
    second = _upload(client, "Second text.")
    blocked = client.post(f"/api/documents/{second}/analyze")
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "analysis_quota_exceeded"


def test_shutdown_returns_the_job_without_using_an_attempt(client, queued, db_session):
    insight = claim_next_insight(db_session)
    provider = FakeProvider()
    execute_insight(
        db_session, insight, DocumentAnalysisService(provider), should_stop=lambda: True
    )
    assert provider.calls == 0
    row = db_session.get(Insight, queued[1])
    assert (row.analysis_status, row.attempts, row.lease_expires_at) == ("queued", 0, None)
    assert worker.run_once(db_session, provider)
    assert _get(client, queued)["attempts"] == 1


def test_token_usage_is_recorded(client, queued, db_session):
    provider = FakeProvider()
    provider.input_tokens, provider.output_tokens = 120, 30
    work(provider)
    row = db_session.get(Insight, queued[1])
    assert (row.input_tokens, row.output_tokens) == (120, 30)


@pytest.mark.parametrize(
    ("status", "code", "transient"),
    [(429, "rate_limit_exceeded", True), (429, "insufficient_quota", False),
     (503, None, True), (400, None, False)],
)
def test_openai_status_classification(status, code, transient):
    from openai import APIStatusError

    exc = APIStatusError(
        "x", response=MagicMock(status_code=status, headers={}), body={"code": code}
    )
    with pytest.raises(ProviderRequestError) as caught:
        OpenAIAnalysisProvider(make_settings())._translate_exception(exc)
    assert isinstance(caught.value, ProviderTransientError) is transient


def test_openai_usage_is_counted_even_when_the_answer_is_rejected():
    provider = OpenAIAnalysisProvider(make_settings(openai_api_key="placeholder"))
    provider._client = MagicMock()
    provider._client.beta.chat.completions.parse.return_value = SimpleNamespace(
        choices=[], usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3)
    )
    with pytest.raises(Exception, match="no choices"):
        provider.analyze(AnalysisRequest(text="t", instructions="i"))
    assert (provider.input_tokens, provider.output_tokens) == (7, 3)


def test_cli_stats(client, queued, cli):  # noqa: F811
    assert "queued\t1" in cli(["analyses", "stats"])[1]
    provider = FakeProvider()
    provider.input_tokens = 40
    work(provider)
    out = cli(["analyses", "stats"])[1]
    assert "queued\t0" in out and "succeeded_24h\t1" in out and "failed_24h\t0" in out and "input_tokens_24h\t40" in out


def test_cli_stats_count_questions(db_session, test_user, cli):  # noqa: F811
    from datetime import timedelta

    from app.models import Question
    from app.models.types import utcnow

    now = utcnow()
    done = {"answered": now, "insufficient": now, "failed": now}
    for status, completed in ({"queued": None} | done).items():
        db_session.add(Question(owner_id=test_user.id, text="q", status=status,
                                created_at=now - timedelta(seconds=90), completed_at=completed))
    old = now - timedelta(days=2)
    db_session.add(Question(owner_id=test_user.id, text="q", status="failed", created_at=old,
                            completed_at=old))
    db_session.commit()
    out = dict(line.split("\t") for line in cli(["analyses", "stats"])[1].splitlines())
    assert out["questions_queued"] == "1" and 90 <= int(out["questions_oldest_queued_seconds"]) < 120
    assert (out["questions_succeeded_24h"], out["questions_failed_24h"]) == ("2", "1")
