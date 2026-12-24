"""Analysis API and persistence tests. Fake providers only; no OpenAI calls."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.providers.base import (
    AnalysisProvider,
    AnalysisRequest,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderIncompleteResponseError,
    ProviderInvalidResponseError,
    ProviderRequestError,
    ProviderTimeoutError,
)
from app.ai.schemas.analysis import AnalysisResult
from app.api.deps import get_analysis_provider
from app.database import Base
from app.models import Document, Insight
from app.services.document_analysis import ANALYSIS_STATUS_PROCESSING
from main import app as fastapi_app


def _analysis_result(
    *,
    summary: str = "Council approved the library hours extension.",
    evidence: str = "approved the library hours",
) -> AnalysisResult:
    return AnalysisResult.model_validate(
        {
            "executive_summary": summary,
            "key_findings": [
                {
                    "title": "Library hours",
                    "description": "Hours were extended.",
                    "supporting_evidence": evidence,
                }
            ],
            "entities": [
                {"name": "City Council", "entity_type": "organization"}
            ],
            "important_dates_and_figures": [],
            "topics": ["libraries"],
        }
    )


class FakeProvider(AnalysisProvider):
    def __init__(
        self,
        result: AnalysisResult | None = None,
        error: Exception | None = None,
        *,
        on_analyze=None,
    ):
        self.result = result or _analysis_result()
        self.error = error
        self.on_analyze = on_analyze
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "fake"

    @property
    def model_name(self) -> str:
        return "fake-model"

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        self.calls += 1
        if self.on_analyze is not None:
            self.on_analyze(request)
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture
def ready_document(client):
    text = b"The council approved the library hours for evenings."
    response = client.post(
        "/api/documents/upload",
        files={"file": ("minutes.txt", text, "text/plain")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "ready"
    return body["id"], text.decode("utf-8")


def _override_provider(provider: AnalysisProvider):
    fastapi_app.dependency_overrides[get_analysis_provider] = lambda: provider


def _clear_provider_override():
    fastapi_app.dependency_overrides.pop(get_analysis_provider, None)


def test_analyze_ready_document_persists_completed_insight(client, ready_document, db_session):
    doc_id, text = ready_document
    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 201
    body = response.json()
    assert body["analysis_status"] == "completed"
    assert body["provider"] == "fake"
    assert body["model_name"] == "fake-model"
    assert body["prompt_version"] == "document-analysis-v1"
    assert body["summary"] == "Council approved the library hours extension."
    assert body["result_json"]["executive_summary"] == body["summary"]
    assert body["result_json"]["key_findings"]
    assert body["error_message"] is None
    assert body["completed_at"] is not None
    assert body["input_hash"]
    assert provider.calls == 1

    db_session.expire_all()
    insight = db_session.get(Insight, body["id"])
    assert insight is not None
    assert insight.result_json["topics"] == ["libraries"]
    assert insight.summary == body["summary"]
    document = db_session.get(Document, doc_id)
    assert document.status == "ready"


def test_analyze_missing_document_returns_404(client):
    _override_provider(FakeProvider())
    try:
        response = client.post("/api/documents/999999/analyze")
    finally:
        _clear_provider_override()
    assert response.status_code == 404


def test_analyze_needs_ocr_returns_409(client):
    empty_pdf = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 3 3]/Parent 2 0 R>>endobj
xref
0 4
0000000000 65535 f 
0000000009 00000 n 
0000000052 00000 n 
0000000101 00000 n 
trailer<</Size 4/Root 1 0 R>>
startxref
178
%%EOF
"""
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("scan.pdf", empty_pdf, "application/pdf")},
    )
    doc_id = upload.json()["id"]
    assert upload.json()["status"] == "needs_ocr"

    provider = FakeProvider()
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()
    assert response.status_code == 409
    assert provider.calls == 0


def test_analyze_failed_document_returns_409(client):
    from app.services.extraction import ExtractionResult

    with patch(
        "app.services.ingestion.extract_document",
        return_value=ExtractionResult(
            text=None,
            word_count=None,
            page_count=None,
            outcome="failed",
            error_message="parse failed",
        ),
    ):
        upload = client.post(
            "/api/documents/upload",
            files={"file": ("bad.txt", b"content", "text/plain")},
        )
    doc_id = upload.json()["id"]
    provider = FakeProvider()
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()
    assert response.status_code == 409
    assert provider.calls == 0


def test_analyze_ready_without_text_returns_422(client, db_session, ready_document):
    doc_id, _ = ready_document
    db_session.expire_all()
    document = db_session.get(Document, doc_id)
    document.raw_text = "   "
    db_session.commit()

    provider = FakeProvider()
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()
    assert response.status_code == 422
    assert provider.calls == 0


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ProviderConfigurationError("OPENAI_API_KEY is not configured."), 503),
        (ProviderAuthenticationError("auth failed"), 502),
        (ProviderTimeoutError("timed out"), 504),
        (ProviderRequestError("upstream failed"), 502),
        (ProviderInvalidResponseError("bad schema"), 502),
        (ProviderIncompleteResponseError("truncated"), 502),
    ],
)
def test_provider_failures_persist_failed_insight(
    client, ready_document, db_session, error, status
):
    doc_id, _ = ready_document
    provider = FakeProvider(error=error)
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == status
    detail = response.json()["detail"]
    assert detail["analysis_status"] == "failed"
    insight_id = detail["insight_id"]

    db_session.expire_all()
    insight = db_session.get(Insight, insight_id)
    assert insight.analysis_status == "failed"
    assert insight.error_message
    assert insight.completed_at is not None
    assert insight.result_json is None


def test_analysis_limit_exceeded_returns_413(client, ready_document):
    from app.ai.services.analysis_service import DocumentAnalysisService
    from app.ai.services.exceptions import AnalysisLimitExceededError

    doc_id, _ = ready_document
    provider = FakeProvider()
    _override_provider(provider)
    try:
        with patch.object(
            DocumentAnalysisService,
            "analyze_document",
            side_effect=AnalysisLimitExceededError("too many chunks"),
        ):
            response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 413
    assert response.json()["detail"]["analysis_status"] == "failed"


def test_processing_record_committed_before_provider_call(
    client, ready_document, db_session
):
    doc_id, _ = ready_document
    engine = db_session.get_bind()
    seen = {}

    def on_analyze(_request):
        Session = sessionmaker(bind=engine)
        session = Session()
        try:
            rows = (
                session.query(Insight)
                .filter(Insight.document_id == doc_id)
                .all()
            )
            seen["count"] = len(rows)
            seen["status"] = rows[0].analysis_status if rows else None
        finally:
            session.close()

    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours"),
        on_analyze=on_analyze,
    )
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 201
    assert seen["count"] == 1
    assert seen["status"] == ANALYSIS_STATUS_PROCESSING


def test_reanalysis_creates_new_record_and_preserves_history(
    client, ready_document, db_session
):
    doc_id, _ = ready_document
    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)
    try:
        first = client.post(f"/api/documents/{doc_id}/analyze")
        second = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]

    history = client.get(f"/api/documents/{doc_id}/insights")
    assert history.status_code == 200
    items = history.json()["items"]
    assert len(items) == 2
    assert {items[0]["id"], items[1]["id"]} == {
        first.json()["id"],
        second.json()["id"],
    }
    # Newest generated_at first.
    assert items[0]["id"] == second.json()["id"]


def test_history_excludes_legacy_pipeline_insights(client, ready_document, db_session):
    doc_id, _ = ready_document
    db_session.add(
        Insight(
            document_id=doc_id,
            summary="legacy pipeline summary",
            sentiment_label="neutral",
            sentiment_score=0.1,
            model_name="pipeline",
            generated_at=datetime.now(),
        )
    )
    db_session.commit()

    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)
    try:
        created = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()
    assert created.status_code == 201

    history = client.get(f"/api/documents/{doc_id}/insights")
    assert history.status_code == 200
    items = history.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == created.json()["id"]
    assert "result_json" not in items[0]


def test_history_missing_document_404(client):
    assert client.get("/api/documents/999999/insights").status_code == 404


def test_latest_uses_completed_at_not_start_order(client, ready_document, db_session):
    doc_id, _ = ready_document
    earlier = datetime.now() - timedelta(hours=2)
    later = datetime.now() - timedelta(hours=1)

    # A started first but completed later; B started later but completed first.
    a = Insight(
        document_id=doc_id,
        summary="A completed later",
        model_name="fake-model",
        generated_at=earlier,
        analysis_status="completed",
        provider="fake",
        prompt_version="document-analysis-v1",
        input_hash="a" * 64,
        result_json={"executive_summary": "A completed later"},
        completed_at=later,
    )
    b = Insight(
        document_id=doc_id,
        summary="B completed first",
        model_name="fake-model",
        generated_at=earlier + timedelta(minutes=5),
        analysis_status="completed",
        provider="fake",
        prompt_version="document-analysis-v1",
        input_hash="b" * 64,
        result_json={"executive_summary": "B completed first"},
        completed_at=earlier + timedelta(minutes=30),
    )
    failed = Insight(
        document_id=doc_id,
        summary=None,
        model_name="fake-model",
        generated_at=datetime.now(),
        analysis_status="failed",
        provider="fake",
        prompt_version="document-analysis-v1",
        input_hash="c" * 64,
        error_message="boom",
        completed_at=datetime.now(),
    )
    db_session.add_all([a, b, failed])
    db_session.commit()

    latest = client.get(f"/api/documents/{doc_id}/insights/latest")
    assert latest.status_code == 200
    assert latest.json()["id"] == a.id
    assert latest.json()["summary"] == "A completed later"


def test_latest_none_returns_404(client, ready_document):
    doc_id, _ = ready_document
    response = client.get(f"/api/documents/{doc_id}/insights/latest")
    assert response.status_code == 404


def test_get_insight_detail_and_mismatched_document(
    client, ready_document, db_session
):
    doc_id, _ = ready_document
    other = client.post(
        "/api/documents/upload",
        files={"file": ("other.txt", b"other approved the library hours text", "text/plain")},
    ).json()["id"]

    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)
    try:
        created = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()
    insight_id = created.json()["id"]

    ok = client.get(f"/api/documents/{doc_id}/insights/{insight_id}")
    assert ok.status_code == 200
    assert ok.json()["result_json"]["topics"] == ["libraries"]

    mismatched = client.get(f"/api/documents/{other}/insights/{insight_id}")
    assert mismatched.status_code == 404

    missing = client.get(f"/api/documents/{doc_id}/insights/999999")
    assert missing.status_code == 404


def test_get_failed_and_processing_insights(client, ready_document, db_session):
    doc_id, _ = ready_document
    now = datetime.now()
    failed = Insight(
        document_id=doc_id,
        summary=None,
        model_name="fake-model",
        generated_at=now,
        analysis_status="failed",
        provider="fake",
        prompt_version="document-analysis-v1",
        input_hash="d" * 64,
        error_message="provider timeout",
        completed_at=now,
        result_json=None,
    )
    processing = Insight(
        document_id=doc_id,
        summary=None,
        model_name="fake-model",
        generated_at=now,
        analysis_status="processing",
        provider="fake",
        prompt_version="document-analysis-v1",
        input_hash="e" * 64,
        error_message=None,
        completed_at=None,
        result_json=None,
    )
    db_session.add_all([failed, processing])
    db_session.commit()

    failed_resp = client.get(f"/api/documents/{doc_id}/insights/{failed.id}")
    assert failed_resp.status_code == 200
    assert failed_resp.json()["analysis_status"] == "failed"
    assert failed_resp.json()["error_message"] == "provider timeout"
    assert failed_resp.json()["result_json"] is None

    processing_resp = client.get(f"/api/documents/{doc_id}/insights/{processing.id}")
    assert processing_resp.status_code == 200
    assert processing_resp.json()["analysis_status"] == "processing"
    assert processing_resp.json()["result_json"] is None


def test_concurrent_processing_rejected(client, ready_document, db_session):
    doc_id, _ = ready_document
    db_session.add(
        Insight(
            document_id=doc_id,
            summary=None,
            model_name="fake-model",
            generated_at=datetime.now(),
            analysis_status="processing",
            provider="fake",
            prompt_version="document-analysis-v1",
            input_hash="f" * 64,
        )
    )
    db_session.commit()

    provider = FakeProvider()
    _override_provider(provider)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 409
    assert response.json()["detail"]["insight_id"]
    assert provider.calls == 0


def test_partial_unique_index_blocks_two_processing_rows():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        now = datetime.now()
        doc = Document(
            filename="a.txt",
            source_url="upload",
            ingested_at=now,
            raw_text="text",
            word_count=1,
            page_count=1,
            status="ready",
            storage_key="k1",
            content_type="text/plain",
            byte_size=4,
            content_hash="hash1",
            error_message=None,
            updated_at=now,
        )
        session.add(doc)
        session.flush()
        session.add(
            Insight(
                document_id=doc.id,
                summary=None,
                model_name="m",
                generated_at=now,
                analysis_status="processing",
                provider="fake",
                prompt_version="document-analysis-v1",
                input_hash="1" * 64,
            )
        )
        session.commit()
        session.add(
            Insight(
                document_id=doc.id,
                summary=None,
                model_name="m",
                generated_at=now,
                analysis_status="processing",
                provider="fake",
                prompt_version="document-analysis-v1",
                input_hash="2" * 64,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_delete_blocked_only_while_analysis_is_running(
    client, ready_document, db_session, db_clock
):
    doc_id, _ = ready_document
    db_session.add(
        Insight(
            document_id=doc_id,
            generated_at=datetime.now(),
            analysis_status="processing",
            lease_expires_at=db_clock.now() + timedelta(seconds=60),
        )
    )
    db_session.commit()
    assert client.delete(f"/api/documents/{doc_id}").status_code == 409
    db_clock.advance(61)  # an abandoned analysis must not block deletion forever
    assert client.delete(f"/api/documents/{doc_id}").status_code == 204


def test_integrity_error_on_processing_insert_maps_to_409(
    client, ready_document, db_session, monkeypatch
):
    """Simulate unique-index race: commit raises IntegrityError → HTTP 409."""
    from app.services import document_analysis as persistence

    doc_id, _ = ready_document
    provider = FakeProvider()
    _override_provider(provider)

    from sqlalchemy.orm import Session

    call_state = {"commits": 0}
    real_commit = Session.commit

    def flaky_commit(self):
        call_state["commits"] += 1
        # First commit in analyze path is the processing insert.
        if call_state["commits"] == 1:
            raise IntegrityError("statement", {}, Exception("unique"))
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", flaky_commit)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 409
    assert provider.calls == 0


def test_final_persist_failure_marks_insight_failed(
    client, ready_document, db_session, monkeypatch
):
    from sqlalchemy.orm import Session

    doc_id, _ = ready_document
    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)

    real_commit = Session.commit
    state = {"n": 0}

    def selective_commit(self):
        state["n"] += 1
        # 1 = processing insert, 2 = lease renewal before the provider call
        # (Phase 1D.6), 3 = completed persist
        if state["n"] == 3:
            raise RuntimeError("disk full")
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", selective_commit)
    try:
        response = client.post(f"/api/documents/{doc_id}/analyze")
    finally:
        _clear_provider_override()

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert detail["analysis_status"] == "failed"
    insight_id = detail["insight_id"]

    # Use a clean session (unpatched) to inspect persisted state.
    monkeypatch.setattr(Session, "commit", real_commit)
    db_session.expire_all()
    # The flaky commit may have left the failed mark via a later commit.
    # Re-query through API history.
    history = client.get(f"/api/documents/{doc_id}/insights")
    assert history.status_code == 200
    items = history.json()["items"]
    assert any(item["id"] == insight_id and item["analysis_status"] == "failed" for item in items)


def test_two_documents_can_analyse_independently(client):
    first = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "a.txt",
                b"Doc A approved the library hours today.",
                "text/plain",
            )
        },
    ).json()["id"]
    second = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "b.txt",
                b"Doc B approved the library hours as well.",
                "text/plain",
            )
        },
    ).json()["id"]

    provider = FakeProvider(
        result=_analysis_result(evidence="approved the library hours")
    )
    _override_provider(provider)
    try:
        r1 = client.post(f"/api/documents/{first}/analyze")
        r2 = client.post(f"/api/documents/{second}/analyze")
    finally:
        _clear_provider_override()

    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["id"] != r2.json()["id"]
