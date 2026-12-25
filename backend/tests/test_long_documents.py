"""Long reports through the real queue, worker, lease and database code.

The provider is a fake. Its delay moves both the database clock (leases) and
the worker's clock (time limit), so no test sleeps.
"""

import json
from types import SimpleNamespace

import pytest

from app.ai.providers.base import ProviderTimeoutError
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.exceptions import AnalysisLimitExceededError
from app.ai.services.planning import plan_analysis
from app.core.config import get_settings
from app.models import AuditEvent, Insight
from app.services import document_analysis
from app.services.document_analysis import claim_next_insight, execute_insight
from app.ai.services.analysis_service import DocumentAnalysisService
from tests.auth_helpers import make_settings
from tests.test_analysis_api import FakeProvider, work
from tests.test_processing_lease import LEASE, _upload


def report(pages: int) -> str:
    """Pages of about 3,000 characters, each with its own figures."""
    return "\n\n".join(
        "\n".join(
            f"Item {page}.{line} The committee approved Rs. {page * 1000 + line} for ward "
            f"{page}-{line} after\nhearing public comment on the proposal."
            for line in range(28)
        )
        for page in range(1, pages + 1)
    )


@pytest.fixture(autouse=True)
def small_parts(monkeypatch):
    """About one part per page, whatever the defaults and prices are."""
    monkeypatch.setenv("ANALYSIS_CHUNK_SIZE", "4000")
    monkeypatch.setenv("ANALYSIS_MAX_COST_USD", "10")
    get_settings.cache_clear()


class Reader(FakeProvider):
    """Reports the first and last item of each chunk, so parts can be told apart."""

    def __init__(self, on_analyze=None):
        super().__init__(on_analyze=on_analyze)
        self.requests = []

    def analyze(self, request):
        self.requests.append(request.text)
        super().analyze(request)
        findings = []
        if request.text.startswith("{"):
            assert "key_findings" in json.loads(request.text)  # the summary call
        else:
            lines = [x for x in request.text.split("\n") if x.startswith("Item")]
            findings = [{"title": line.split()[1], "description": "Money approved.",
                         "supporting_evidence": line} for line in (lines[0], lines[-1])]
        return AnalysisResult.model_validate(
            {"executive_summary": "Wards received funds.", "key_findings": findings}
        )


@pytest.fixture
def clocks(db_clock, monkeypatch):
    now = SimpleNamespace(value=0.0)
    monkeypatch.setattr(document_analysis.time, "monotonic", lambda: now.value)

    def advance(seconds):
        now.value += seconds
        db_clock.advance(seconds)

    return SimpleNamespace(advance=advance, now=now)


def queue(client, pages):
    doc_id = _upload(client, report(pages))
    response = client.post(f"/api/documents/{doc_id}/analyze")
    assert response.status_code == 202, response.text
    return f"/api/documents/{doc_id}", response.json()["id"]


def get(client, url, insight_id):
    return client.get(f"{url}/insights/{insight_id}").json()


@pytest.mark.parametrize("pages", [20, 45, 100])
def test_whole_report_completes_within_lease_and_time_limit(client, clocks, pages):
    url, insight_id = queue(client, pages)
    seen = []

    def slow(_request):
        seen.append(get(client, url, insight_id)["progress_done"])
        clocks.advance(30)

    provider = Reader(on_analyze=slow)
    assert work(provider)
    body = get(client, url, insight_id)
    assert body["analysis_status"] == "completed", body["error_message"]
    calls = len(provider.requests)
    assert calls >= pages  # nothing was skipped to make it fit
    assert body["progress_done"] == body["progress_total"] == calls
    assert seen == list(range(calls))  # progress counts finished parts only
    assert clocks.now.value == calls * 30 <= get_settings().analysis_max_seconds
    # Every page was really read, including the last.
    titles = {f["title"].split(".")[0] for f in body["result_json"]["key_findings"]}
    assert titles == {str(p) for p in range(1, pages + 1)}
    assert calls < 45 or calls * 30 > LEASE * 4  # far longer than one lease


def test_every_character_of_a_long_report_is_covered():
    plan = plan_analysis(report(100), make_settings())
    assert plan.chunks[0].start_offset == 0
    assert plan.chunks[-1].end_offset == len(plan.prepared.text)
    assert all(b.start_offset <= a.end_offset for a, b in zip(plan.chunks, plan.chunks[1:]))


def test_too_long_is_refused_before_quota_or_any_call(client, db_session):
    doc_id = _upload(client, report(200))
    response = client.post(f"/api/documents/{doc_id}/analyze")
    assert response.status_code == 413
    assert "more than 150 chunks" in response.json()["detail"]
    assert db_session.query(Insight).count() == 0
    assert db_session.query(AuditEvent).filter_by(action="analysis.request").count() == 0


def test_crashed_worker_repeats_at_most_the_running_call(client, clocks, db_session):
    url, insight_id = queue(client, 45)
    first = Reader()

    class Killed(BaseException):
        """Like a killed process: no error handling runs."""

    def die(_request):
        if len(first.requests) == 20:
            raise Killed

    first.on_analyze = die
    with pytest.raises(Killed):
        work(first)
    db_session.rollback()
    clocks.advance(LEASE + 1)
    second = Reader()
    assert work(second)
    body = get(client, url, insight_id)
    assert (body["analysis_status"], body["attempts"]) == ("completed", 2)
    assert second.requests[0] == first.requests[-1]  # only the interrupted call
    assert not set(second.requests[1:]) & set(first.requests)


def test_failure_keeps_finished_parts_for_the_next_request(client, clocks, db_session):
    url, failed_id = queue(client, 45)
    first = Reader()

    def time_out(_request):
        if len(first.requests) == 30:
            raise ProviderTimeoutError("OpenAI request timed out.")

    first.on_analyze = time_out
    work(first)
    failed = get(client, url, failed_id)
    assert failed["analysis_status"] == "failed" and len(first.requests) == 30  # no retry
    assert failed["error_message"] == (
        "OpenAI request timed out. 29 finished parts are saved. Run it again to continue."
    )
    assert failed["result_json"] is None  # partial results are not served

    second_id = client.post(f"{url}/analyze").json()["id"]
    second = Reader()
    assert work(second)
    done = get(client, url, second_id)
    assert done["analysis_status"] == "completed"
    assert set(first.requests[:29]).isdisjoint(second.requests)
    assert len(first.requests) + len(second.requests) == done["progress_total"] + 1
    assert db_session.get(Insight, failed_id).result_json is None  # moved, not copied

    third = Reader()  # after a completed analysis, "analyse again" starts fresh
    client.post(f"{url}/analyze")
    work(third)
    assert len(third.requests) == done["progress_total"]


def test_saved_parts_are_not_reused_after_a_settings_change(client, clocks, monkeypatch):
    url, insight_id = queue(client, 20)
    first = Reader()

    def cancel_during_call_5(_request):
        if len(first.requests) == 5:
            client.post(f"{url}/insights/{insight_id}/cancel")

    first.on_analyze = cancel_during_call_5
    work(first)
    assert len(first.requests) == 5
    monkeypatch.setenv("ANALYSIS_CHUNK_OVERLAP", "100")
    get_settings.cache_clear()
    client.post(f"{url}/analyze")
    second = Reader()
    work(second)
    assert second.requests[0].startswith("Item 1.0")


def test_shutdown_saves_the_part_that_just_finished(client, clocks, db_session):
    url, insight_id = queue(client, 20)
    provider = Reader()
    execute_insight(
        db_session, claim_next_insight(db_session), DocumentAnalysisService(provider),
        should_stop=lambda: len(provider.requests) == 7,
    )
    assert get(client, url, insight_id)["analysis_status"] == "queued"
    second = Reader()
    assert work(second)
    body = get(client, url, insight_id)
    assert (body["analysis_status"], body["attempts"]) == ("completed", 1)
    assert set(provider.requests).isdisjoint(second.requests)


def test_time_limit_stops_the_run_and_keeps_its_work(client, clocks):
    url, insight_id = queue(client, 100)
    provider = Reader(on_analyze=lambda _r: clocks.advance(110))
    work(provider)
    body = get(client, url, insight_id)
    assert body["analysis_status"] == "failed"
    assert "time limit of 3600 seconds" in body["error_message"]
    assert len(provider.requests) == 33  # 3,630 s: at most one call over the limit
    assert "33 finished parts are saved" in body["error_message"]


def test_cost_ceiling_is_checked_before_the_job(client, monkeypatch):
    doc_id = _upload(client, report(20))
    monkeypatch.setenv("ANALYSIS_MAX_COST_USD", "0.01")
    get_settings.cache_clear()
    response = client.post(f"/api/documents/{doc_id}/analyze")
    assert response.status_code == 413 and "could cost up to $" in response.json()["detail"]


def test_cost_estimate_covers_actual_usage_and_every_script():
    settings = make_settings(analysis_chunk_size=8000, analysis_max_cost_usd=2.5)
    for text in (report(100), "समिति ने वार्ड के लिए राशि मंजूर की। " * 8000):
        plan = plan_analysis(text, settings)
        # Real use can reach the output limit on each call, and never exceeds one
        # input token per byte.
        sent = sum(len(c.text.encode()) for c in plan.chunks)
        spent = (sent * 0.30 + plan.provider_calls * 8192 * 2.50) / 1e6
        assert spent < plan.max_cost_usd <= settings.analysis_max_cost_usd


def test_provider_call_limit_still_applies():
    with pytest.raises(AnalysisLimitExceededError, match="PROVIDER_CALLS"):
        plan_analysis(report(20), make_settings(analysis_max_provider_calls=10))
