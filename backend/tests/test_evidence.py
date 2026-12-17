"""Evidence verification unit tests. No network or database."""

from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.evidence import (
    find_evidence,
    normalize_for_match,
    validate_analysis_evidence,
)


def test_exact_quotation():
    text = "The council approved the budget on Tuesday."
    match = find_evidence(text, "approved the budget")
    assert match.verified
    assert match.matched_via == "exact"
    assert match.start_offset == text.find("approved the budget")
    assert text[match.start_offset : match.end_offset] == "approved the budget"


def test_normalized_whitespace_quotation():
    text = "The council\napproved   the budget\non Tuesday."
    match = find_evidence(text, "council approved the budget")
    assert match.verified
    assert match.matched_via == "normalized"
    assert match.start_offset is not None
    assert match.end_offset is not None
    snippet = text[match.start_offset : match.end_offset]
    assert normalize_for_match(snippet) == "council approved the budget"


def test_missing_quotation():
    text = "The council approved the budget on Tuesday."
    match = find_evidence(text, "rejected the proposal entirely")
    assert not match.verified
    assert match.matched_via is None


def test_repeated_quotation_uses_leftmost():
    text = "alpha beta alpha beta"
    match = find_evidence(text, "alpha beta")
    assert match.verified
    assert match.start_offset == 0
    assert match.end_offset == len("alpha beta")


def test_unicode_quotation():
    text = "Funding for the café district reached €50,000."
    match = find_evidence(text, "café district reached €50,000")
    assert match.verified
    assert match.matched_via == "exact"


def test_line_spanning_evidence():
    text = "Phase one begins\nin January 2025 after review."
    match = find_evidence(text, "begins in January 2025")
    assert match.verified
    assert match.matched_via == "normalized"


def test_invalid_empty_quotation():
    match = find_evidence("some document text", "   ")
    assert not match.verified


def test_validate_analysis_drops_unsupported():
    text = "The library will open on Saturday at 09:00."
    result = AnalysisResult.model_validate(
        {
            "executive_summary": "Library hours change.",
            "key_findings": [
                {
                    "title": "Supported",
                    "description": "Opens Saturday.",
                    "supporting_evidence": "open on Saturday",
                },
                {
                    "title": "Unsupported",
                    "description": "Invented.",
                    "supporting_evidence": "closed forever on Mondays",
                },
            ],
            "entities": [],
            "important_dates_and_figures": [
                {
                    "value": "09:00",
                    "label": "Opening time",
                    "context": "Saturday opening",
                    "source_evidence": "Saturday at 09:00",
                },
                {
                    "value": "midnight",
                    "label": "Invented",
                    "context": "No",
                    "source_evidence": "closes at midnight always",
                },
            ],
            "topics": ["libraries"],
        }
    )
    validated = validate_analysis_evidence(text, result)
    assert validated.dropped_findings == 1
    assert validated.dropped_dates_and_figures == 1
    assert len(validated.result.key_findings) == 1
    assert validated.result.key_findings[0].title == "Supported"
    assert len(validated.result.important_dates_and_figures) == 1
    assert validated.result.topics == ["libraries"]
