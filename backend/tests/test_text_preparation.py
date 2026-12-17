"""Text preparation unit tests. No network or database."""

import pytest

from app.ai.services.exceptions import EmptyDocumentError, InvalidPreparedTextError
from app.ai.services.text_preparation import estimate_token_count, prepare_document_text


def test_rejects_none():
    with pytest.raises(EmptyDocumentError):
        prepare_document_text(None)


def test_rejects_empty_and_whitespace():
    with pytest.raises(EmptyDocumentError):
        prepare_document_text("")
    with pytest.raises(EmptyDocumentError):
        prepare_document_text("   \n\t  ")


def test_newline_normalization():
    prepared = prepare_document_text("Line A\r\nLine B\rLine C")
    assert prepared.text == "Line A\nLine B\nLine C"
    assert "\r" not in prepared.text


def test_preserves_unicode_dates_and_numbers():
    source = "Budget rose to €1,250,000 on 15 March 2024 — café district."
    prepared = prepare_document_text(source)
    assert "€1,250,000" in prepared.text
    assert "15 March 2024" in prepared.text
    assert "café" in prepared.text


def test_preserves_paragraph_boundaries():
    source = "First paragraph.\n\nSecond paragraph.\n\nThird."
    prepared = prepare_document_text(source)
    assert prepared.text == source
    assert prepared.text.count("\n\n") == 2


def test_collapses_excess_blank_lines_only():
    source = "Alpha\n\n\n\nBeta"
    prepared = prepare_document_text(source)
    assert prepared.text == "Alpha\n\nBeta"


def test_removes_control_artifacts_without_truncation():
    source = "Hello\x00world\x0cNext"
    prepared = prepare_document_text(source)
    assert prepared.text == "HelloworldNext"
    assert prepared.prepared_char_count == len(prepared.text)
    assert prepared.original_char_count == len(source)


def test_metrics_and_token_estimate():
    source = "one two three four"
    prepared = prepare_document_text(source, chars_per_token=4.0)
    assert prepared.word_count == 4
    assert prepared.prepared_char_count == len(source)
    assert prepared.estimated_token_count == estimate_token_count(source)
    assert prepared.estimated_token_count == 4


def test_control_only_becomes_invalid():
    with pytest.raises((EmptyDocumentError, InvalidPreparedTextError)):
        prepare_document_text("\x00\x0c")
