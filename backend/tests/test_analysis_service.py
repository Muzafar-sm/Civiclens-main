"""Document analysis service tests with a fake provider. No network."""

from __future__ import annotations

import json

import pytest

from app.ai.providers.base import (
    AnalysisProvider,
    AnalysisRequest,
    ProviderRequestError,
    ProviderTimeoutError,
)
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.analysis_service import DocumentAnalysisService, analyze_document
from app.ai.services.exceptions import (
    AnalysisLimitExceededError,
    EmptyDocumentError,
    EvidencePolicyError,
)
from app.ai.services.prompts import CHUNK_SUMMARY_PLACEHOLDER, PROMPT_VERSION
from app.core.config import Settings


def _settings(**overrides) -> Settings:
    values = {
        "analysis_chunk_size": 120,
        "analysis_chunk_overlap": 20,
        "analysis_max_chunks": 40,
        "analysis_max_provider_calls": 45,
        "analysis_max_output_tokens": 1024,
        "analysis_chars_per_token": 4.0,
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def _result(
    *,
    summary: str = "Summary",
    findings: list | None = None,
    entities: list | None = None,
    dates: list | None = None,
    topics: list | None = None,
) -> AnalysisResult:
    return AnalysisResult.model_validate(
        {
            "executive_summary": summary,
            "key_findings": findings
            if findings is not None
            else [
                {
                    "title": "Finding",
                    "description": "Description",
                    "supporting_evidence": "exact evidence quote",
                }
            ],
            "entities": entities if entities is not None else [],
            "important_dates_and_figures": dates if dates is not None else [],
            "topics": topics if topics is not None else ["policy"],
        }
    )


class FakeProvider(AnalysisProvider):
    def __init__(
        self,
        responses: list[AnalysisResult] | None = None,
        error=None,
        default_response: AnalysisResult | None = None,
        summary_response: AnalysisResult | None = None,
    ):
        self.responses = list(responses or [])
        self.error = error
        self.default_response = default_response
        self.summary_response = summary_response
        self.calls: list[str] = []
        self.instructions: list[str] = []

    @property
    def provider_name(self) -> str:
        return "fake"

    @property
    def model_name(self) -> str:
        return "fake-model"

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        self.calls.append(request.text)
        self.instructions.append(request.instructions)
        if self.error is not None:
            raise self.error
        if "final executive summary" in request.instructions and self.summary_response is not None:
            return self.summary_response.model_copy(deep=True)
        if self.responses:
            return self.responses.pop(0)
        if self.default_response is not None:
            return self.default_response.model_copy(deep=True)
        raise AssertionError("FakeProvider has no remaining responses")


def test_prompt_version_constant():
    assert PROMPT_VERSION == "document-analysis-v3"


def test_empty_document_rejected():
    provider = FakeProvider(responses=[_result()])
    with pytest.raises(EmptyDocumentError):
        analyze_document("   ", provider=provider, settings=_settings())
    assert provider.calls == []


def test_single_chunk_analysis_one_provider_call():
    text = "The council approved exact evidence quote for the library."
    provider = FakeProvider(
        responses=[
            _result(
                summary='Council action on the library.',
                findings=[
                    {
                        "title": "Approval",
                        "description": "Council approved the item.",
                        "supporting_evidence": "exact evidence quote",
                    }
                ],
            )
        ]
    )
    result = analyze_document(text, provider=provider, settings=_settings(analysis_chunk_size=4000))
    assert len(provider.calls) == 1
    assert provider.calls == [text]
    assert "complete civic" in provider.instructions[0]
    assert result.key_findings[0].supporting_evidence == "exact evidence quote"
    assert result.executive_summary.startswith("Council")


def test_multi_chunk_analysis_uses_chunk_plus_summary_calls():
    # Force multiple chunks with a small chunk size.
    parts = [
        f"Paragraph {i}: The city noted exact evidence quote {i} in the record."
        for i in range(6)
    ]
    text = "\n\n".join(parts)
    settings = _settings(analysis_chunk_size=80, analysis_chunk_overlap=15)

    chunk_default = _result(
        summary=CHUNK_SUMMARY_PLACEHOLDER,
        findings=[
            {
                "title": "Finding 0",
                "description": "Detail 0",
                "supporting_evidence": "exact evidence quote 0",
            }
        ],
        topics=["records"],
    )
    summary = _result(
        summary="The city recorded several paragraph notes across the document.",
        findings=[],
        topics=["records"],
    )
    provider = FakeProvider(default_response=chunk_default, summary_response=summary)

    result = analyze_document(text, provider=provider, settings=settings)
    # N chunk calls + 1 summary
    assert len(provider.calls) >= 3
    assert all("chunk" in item for item in provider.instructions[:-1])
    assert "final executive summary" in provider.instructions[-1]
    assert result.executive_summary.startswith("The city recorded")
    assert result.key_findings
    for finding in result.key_findings:
        assert finding.supporting_evidence in text


def test_provider_failure_propagates():
    provider = FakeProvider(error=ProviderTimeoutError("timed out"))
    with pytest.raises(ProviderTimeoutError):
        analyze_document(
            "The council approved exact evidence quote today.",
            provider=provider,
            settings=_settings(analysis_chunk_size=4000),
        )


def test_provider_request_error_propagates():
    provider = FakeProvider(error=ProviderRequestError("boom"))
    with pytest.raises(ProviderRequestError):
        analyze_document(
            "Document with exact evidence quote inside.",
            provider=provider,
            settings=_settings(analysis_chunk_size=4000),
        )


def test_unsupported_evidence_dropped_from_single_chunk():
    text = "Only this sentence is real in the civic notice."
    provider = FakeProvider(
        responses=[
            _result(
                summary="Notice summary.",
                findings=[
                    {
                        "title": "Bad",
                        "description": "Invented",
                        "supporting_evidence": "this quote does not exist",
                    },
                    {
                        "title": "Good",
                        "description": "Real",
                        "supporting_evidence": "Only this sentence is real",
                    },
                ],
            )
        ]
    )
    result = analyze_document(
        text, provider=provider, settings=_settings(analysis_chunk_size=4000)
    )
    assert len(result.key_findings) == 1
    assert result.key_findings[0].title == "Good"


def test_duplicate_findings_consolidated_in_multi_chunk():
    text = (
        "Alpha section discusses the bridge project exact shared quote here.\n\n"
        + ("padding text for length " * 8)
        + "\n\nBeta section also mentions exact shared quote here once more."
    )
    settings = _settings(analysis_chunk_size=90, analysis_chunk_overlap=20)
    shared_finding = {
        "title": "Bridge",
        "description": "Mentions the bridge project.",
        "supporting_evidence": "exact shared quote here",
    }
    provider = FakeProvider(
        default_response=_result(
            summary=CHUNK_SUMMARY_PLACEHOLDER,
            findings=[shared_finding],
            topics=["infra"],
        ),
        summary_response=_result(
            summary="Bridge project appears in multiple sections.",
            findings=[shared_finding],
            topics=["infra"],
        ),
    )
    result = analyze_document(text, provider=provider, settings=settings)
    bridge = [f for f in result.key_findings if f.title == "Bridge"]
    assert len(bridge) == 1


def test_empty_findings_allowed():
    text = "A brief civic acknowledgement without actionable decisions."
    provider = FakeProvider(
        responses=[
            _result(
                summary="No supported findings were identified.",
                findings=[],
                topics=[],
            )
        ]
    )
    result = analyze_document(
        text, provider=provider, settings=_settings(analysis_chunk_size=4000)
    )
    assert result.key_findings == []
    assert result.executive_summary.startswith("No supported")


def test_document_exceeding_max_chunks():
    text = "word " * 5000
    provider = FakeProvider(responses=[_result()])
    with pytest.raises(AnalysisLimitExceededError):
        analyze_document(
            text,
            provider=provider,
            settings=_settings(
                analysis_chunk_size=40,
                analysis_chunk_overlap=5,
                analysis_max_chunks=2,
            ),
        )
    assert provider.calls == []


def test_document_exceeding_provider_call_budget():
    text = "\n\n".join([f"Block {i} " + ("content " * 20) for i in range(10)])
    provider = FakeProvider(responses=[_result()])
    with pytest.raises(AnalysisLimitExceededError, match="provider calls"):
        analyze_document(
            text,
            provider=provider,
            settings=_settings(
                analysis_chunk_size=60,
                analysis_chunk_overlap=10,
                analysis_max_chunks=40,
                analysis_max_provider_calls=2,
            ),
        )
    assert provider.calls == []


def test_summary_with_unverified_quotation_rejected():
    text = "The board deferred the zoning request until April."
    provider = FakeProvider(
        responses=[
            _result(
                summary='The board said "completely fabricated quotation".',
                findings=[
                    {
                        "title": "Deferral",
                        "description": "Zoning deferred.",
                        "supporting_evidence": "deferred the zoning request",
                    }
                ],
            )
        ]
    )
    with pytest.raises(EvidencePolicyError, match="quotation"):
        analyze_document(
            text, provider=provider, settings=_settings(analysis_chunk_size=4000)
        )


def test_provider_injection_via_service_class():
    text = "Minutes include exact evidence quote for the vote."
    provider = FakeProvider(
        responses=[
            _result(
                findings=[
                    {
                        "title": "Vote",
                        "description": "Recorded.",
                        "supporting_evidence": "exact evidence quote",
                    }
                ]
            )
        ]
    )
    service = DocumentAnalysisService(provider=provider, settings=_settings(analysis_chunk_size=4000))
    result = service.analyze_document(text)
    assert service.provider is provider
    assert service.prompt_version == PROMPT_VERSION
    assert result.key_findings[0].title == "Vote"


def test_final_result_contains_no_unsupported_claims_as_findings():
    text = "Official notice: park renovation begins in May 2026."
    provider = FakeProvider(
        responses=[
            _result(
                summary="Park renovation begins in May 2026.",
                findings=[
                    {
                        "title": "Renovation",
                        "description": "Begins in May 2026.",
                        "supporting_evidence": "park renovation begins in May 2026",
                    },
                    {
                        "title": "Fake",
                        "description": "Not in doc.",
                        "supporting_evidence": "stadium demolition tomorrow",
                    },
                ],
                dates=[
                    {
                        "value": "May 2026",
                        "label": "Start",
                        "context": "Renovation",
                        "source_evidence": "begins in May 2026",
                    }
                ],
            )
        ]
    )
    result = analyze_document(
        text, provider=provider, settings=_settings(analysis_chunk_size=4000)
    )
    assert all(f.supporting_evidence in text for f in result.key_findings)
    assert all(d.source_evidence in text for d in result.important_dates_and_figures)
    assert "Fake" not in [f.title for f in result.key_findings]


def test_summary_prompt_includes_only_validated_json_not_full_document():
    text = "\n\n".join(
        [
            "One: alpha exact evidence quote first appears here.",
            "Two: " + ("padding " * 30),
            "Three: beta still refers to exact evidence quote later on.",
        ]
    )
    settings = _settings(analysis_chunk_size=70, analysis_chunk_overlap=10)
    finding = {
        "title": "Alpha",
        "description": "Evidence present.",
        "supporting_evidence": "exact evidence quote",
    }
    provider = FakeProvider(
        default_response=_result(
            summary=CHUNK_SUMMARY_PLACEHOLDER, findings=[finding]
        ),
        summary_response=_result(
            summary="Validated summary of the civic record.", findings=[finding]
        ),
    )
    analyze_document(text, provider=provider, settings=settings)
    summary_prompt = provider.calls[-1]
    # Full raw document should not be dumped into the summary call.
    assert "padding padding padding" not in summary_prompt
    payload = json.loads(summary_prompt)
    assert payload["key_findings"] == [
        {"title": "Alpha", "description": "Evidence present."}
    ]  # facts without their quotations
