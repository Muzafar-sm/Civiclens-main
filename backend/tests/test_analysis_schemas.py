"""Structured analysis schema validation. No network or database."""

import pytest
from pydantic import ValidationError

from app.ai.schemas.analysis import AnalysisResult


def _valid_payload(**overrides):
    payload = {
        "executive_summary": "The council approved extended library hours.",
        "key_findings": [
            {
                "title": "Library hours",
                "description": "Hours were extended on weekdays.",
                "supporting_evidence": "The council approved longer library hours on Tuesday.",
                "source_location": None,
                "confidence": 0.9,
            }
        ],
        "entities": [
            {
                "name": "City Council",
                "entity_type": "organization",
                "description": None,
            }
        ],
        "important_dates_and_figures": [
            {
                "value": "Tuesday",
                "label": "Decision date",
                "context": "When the vote occurred",
                "source_evidence": "approved longer library hours on Tuesday",
            }
        ],
        "topics": ["libraries", "local government"],
    }
    payload.update(overrides)
    return payload


def test_valid_analysis_payload():
    result = AnalysisResult.model_validate(_valid_payload())
    assert result.executive_summary.startswith("The council")
    assert len(result.key_findings) == 1
    assert result.key_findings[0].source_location is None
    assert result.topics == ["libraries", "local government"]


def test_empty_optional_collections_default():
    result = AnalysisResult.model_validate(
        {
            "executive_summary": "Brief summary of the ordinance.",
            "key_findings": [
                {
                    "title": "Finding",
                    "description": "Details",
                    "supporting_evidence": "Quoted text from document.",
                }
            ],
        }
    )
    assert result.entities == []
    assert result.important_dates_and_figures == []
    assert result.topics == []


def test_missing_executive_summary_fails():
    payload = _valid_payload()
    del payload["executive_summary"]
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(payload)


def test_missing_key_findings_fails():
    payload = _valid_payload()
    del payload["key_findings"]
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(payload)


def test_invalid_confidence_fails():
    payload = _valid_payload()
    payload["key_findings"][0]["confidence"] = 1.5
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(payload)


def test_malformed_finding_fails():
    payload = _valid_payload()
    payload["key_findings"] = [{"title": "Only title"}]
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(payload)


def test_empty_topic_string_fails():
    payload = _valid_payload(topics=["libraries", "  "])
    with pytest.raises(ValidationError):
        AnalysisResult.model_validate(payload)


def test_nullable_source_location_accepted():
    result = AnalysisResult.model_validate(_valid_payload())
    assert result.key_findings[0].source_location is None
