"""Chunking unit tests. No network or database."""

import pytest

from app.ai.services.chunking import chunk_document
from app.ai.services.exceptions import (
    AnalysisConfigurationError,
    AnalysisLimitExceededError,
    InvalidPreparedTextError,
)


def _coverage_ok(text: str, chunks) -> bool:
    covered = [False] * len(text)
    for chunk in chunks:
        assert chunk.text == text[chunk.start_offset : chunk.end_offset]
        for i in range(chunk.start_offset, chunk.end_offset):
            covered[i] = True
    return all(covered)


def test_short_document_is_single_chunk():
    text = "Short civic notice about library hours."
    chunks = chunk_document(
        text, chunk_size=4000, chunk_overlap=400, max_chunks=40
    )
    assert len(chunks) == 1
    assert chunks[0].chunk_index == 0
    assert chunks[0].start_offset == 0
    assert chunks[0].end_offset == len(text)
    assert chunks[0].text == text


def test_multi_chunk_overlap_and_ordering():
    paragraphs = [f"Paragraph {i} with enough content to fill space." for i in range(20)]
    text = "\n\n".join(paragraphs)
    chunks = chunk_document(text, chunk_size=120, chunk_overlap=30, max_chunks=40)
    assert len(chunks) > 1
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert _coverage_ok(text, chunks)
    # Overlap: each subsequent chunk should start before the previous end.
    for previous, current in zip(chunks, chunks[1:]):
        assert current.start_offset < previous.end_offset
        assert current.start_offset > previous.start_offset


def test_large_paragraph_is_split_safely():
    text = "A" * 250
    chunks = chunk_document(text, chunk_size=100, chunk_overlap=20, max_chunks=10)
    assert len(chunks) >= 3
    assert _coverage_ok(text, chunks)
    assert chunks[0].start_offset == 0
    assert chunks[-1].end_offset == len(text)
    assert all(chunk.text == "A" * len(chunk.text) for chunk in chunks)


def test_exact_boundary_size():
    text = "x" * 100
    chunks = chunk_document(text, chunk_size=100, chunk_overlap=10, max_chunks=5)
    assert len(chunks) == 1
    assert chunks[0].end_offset == 100


def test_no_lost_text_on_paragraph_boundaries():
    text = "\n\n".join([f"Section {i}: " + ("word " * 15) for i in range(8)])
    chunks = chunk_document(text, chunk_size=150, chunk_overlap=40, max_chunks=20)
    assert _coverage_ok(text, chunks)


def test_empty_document_rejected():
    with pytest.raises(InvalidPreparedTextError):
        chunk_document("", chunk_size=100, chunk_overlap=10, max_chunks=5)


def test_max_chunks_enforced():
    text = "word " * 5000
    with pytest.raises(AnalysisLimitExceededError, match="more than 2 chunks"):
        chunk_document(text, chunk_size=50, chunk_overlap=5, max_chunks=2)


def test_invalid_overlap_rejected():
    with pytest.raises(AnalysisConfigurationError):
        chunk_document("hello", chunk_size=10, chunk_overlap=10, max_chunks=5)


def test_offsets_refer_to_prepared_text():
    text = "Intro\n\nBODY SECTION\n\n" + ("detail line\n" * 40)
    chunks = chunk_document(text, chunk_size=80, chunk_overlap=20, max_chunks=20)
    for chunk in chunks:
        assert text[chunk.start_offset : chunk.end_offset] == chunk.text


def test_early_line_break_does_not_multiply_chunks():
    """Each chunk is a paid call. This text once gave 44 chunks instead of 4."""
    text = "A heading of forty characters or so here\n" + "The committee approved the works. " * 400
    chunks = chunk_document(text, chunk_size=4000, chunk_overlap=400, max_chunks=40)
    assert len(chunks) == 4
    assert all(len(chunk.text) > 1000 for chunk in chunks)
