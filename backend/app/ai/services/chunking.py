"""Deterministic, structure-aware chunking of prepared document text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ai.services.exceptions import (
    AnalysisConfigurationError,
    AnalysisLimitExceededError,
    EmptyDocumentError,
    InvalidPreparedTextError,
)

_PARAGRAPH_SPLIT = re.compile(r"\n\n+")
_HEADING_LINE = re.compile(
    r"^(?:"
    r"[A-Z0-9][A-Z0-9 \-/&()]{2,80}"  # short ALL-CAPS line
    r"|"
    r"[A-Z][A-Za-z0-9 ,\-/&()]{2,80}"  # Title-ish line without terminal period
    r")$"
)


@dataclass(frozen=True)
class TextChunk:
    """One ordered slice of prepared document text."""

    chunk_index: int
    text: str
    start_offset: int
    end_offset: int
    section_heading: str | None = None


def _looks_like_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 80:
        return False
    if stripped.endswith("."):
        return False
    if "\n" in stripped:
        return False
    return bool(_HEADING_LINE.match(stripped))


def _heading_before(text: str, start: int) -> str | None:
    """Best-effort heading from the nearest prior short line."""
    prefix = text[:start]
    if not prefix:
        return None
    lines = [line.strip() for line in prefix.split("\n") if line.strip()]
    if not lines:
        return None
    candidate = lines[-1]
    if _looks_like_heading(candidate):
        return candidate
    return None


def _find_break(text: str, window_start: int, window_end: int, min_start: int) -> int:
    """Prefer paragraph, then line, then whitespace breaks inside the window."""
    region = text[window_start:window_end]
    # Prefer the latest paragraph break that still leaves progress past min_start.
    for pattern in ("\n\n", "\n", " "):
        idx = region.rfind(pattern)
        while idx != -1:
            absolute = window_start + idx + len(pattern)
            if absolute > min_start and absolute <= window_end:
                return absolute
            idx = region.rfind(pattern, 0, idx)
    return window_end


def _next_start_with_overlap(
    text: str, previous_end: int, overlap: int, previous_start: int
) -> int:
    """Compute the next chunk start, preferring a paragraph boundary in overlap."""
    if overlap <= 0:
        return previous_end
    raw = max(previous_start + 1, previous_end - overlap)
    # Prefer starting at a paragraph boundary inside the overlap window.
    window = text[raw:previous_end]
    para = window.find("\n\n")
    if para != -1:
        candidate = raw + para + 2
        if candidate < previous_end and candidate > previous_start:
            return candidate
    line = window.find("\n")
    if line != -1:
        candidate = raw + line + 1
        if candidate < previous_end and candidate > previous_start:
            return candidate
    return raw


def chunk_document(
    text: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
    max_chunks: int,
) -> list[TextChunk]:
    """Split prepared text into ordered overlapping chunks.

    Offsets refer to ``text`` (prepared document text). ``end_offset`` is exclusive.
    Every character of ``text`` is covered by the union of chunk ranges.
    """
    if chunk_size <= 0:
        raise AnalysisConfigurationError("ANALYSIS_CHUNK_SIZE must be greater than 0")
    if chunk_overlap < 0:
        raise AnalysisConfigurationError(
            "ANALYSIS_CHUNK_OVERLAP must be greater than or equal to 0"
        )
    if chunk_overlap >= chunk_size:
        raise AnalysisConfigurationError(
            "ANALYSIS_CHUNK_OVERLAP must be smaller than ANALYSIS_CHUNK_SIZE"
        )
    if max_chunks <= 0:
        raise AnalysisConfigurationError("ANALYSIS_MAX_CHUNKS must be greater than 0")

    if text is None:
        raise EmptyDocumentError("Document text is missing.")
    if not text:
        raise InvalidPreparedTextError("Cannot chunk empty prepared text.")

    length = len(text)
    if length <= chunk_size:
        return [
            TextChunk(
                chunk_index=0,
                text=text,
                start_offset=0,
                end_offset=length,
                section_heading=_heading_before(text, 0),
            )
        ]

    chunks: list[TextChunk] = []
    start = 0
    previous_start = -1

    while start < length:
        if len(chunks) >= max_chunks:
            raise AnalysisLimitExceededError(
                f"Document requires more than {max_chunks} chunks; "
                "refusing to analyse only a prefix."
            )

        ideal_end = min(start + chunk_size, length)
        if ideal_end < length:
            end = _find_break(text, start, ideal_end, min_start=start + 1)
            # Hard-split oversized units that have no internal break.
            if end <= start:
                end = ideal_end
        else:
            end = length

        if end <= start:
            # Safety: always advance at least one character.
            end = min(start + 1, length)

        chunk_text = text[start:end]
        chunks.append(
            TextChunk(
                chunk_index=len(chunks),
                text=chunk_text,
                start_offset=start,
                end_offset=end,
                section_heading=_heading_before(text, start),
            )
        )

        if end >= length:
            break

        next_start = _next_start_with_overlap(text, end, chunk_overlap, start)
        if next_start <= start:
            next_start = start + 1
        if next_start >= length:
            # Remaining tail already included via overlap; stop.
            break
        if next_start == previous_start:
            raise AnalysisConfigurationError(
                "Chunking failed to advance; check overlap settings."
            )
        previous_start = start
        start = next_start

    _assert_full_coverage(text, chunks)
    return chunks


def _assert_full_coverage(text: str, chunks: list[TextChunk]) -> None:
    """Raise if any prepared character is missing from the chunk union."""
    if not chunks:
        raise InvalidPreparedTextError("Chunking produced no chunks.")
    covered = [False] * len(text)
    for chunk in chunks:
        if chunk.text != text[chunk.start_offset : chunk.end_offset]:
            raise InvalidPreparedTextError(
                "Chunk text does not match prepared offsets."
            )
        for index in range(chunk.start_offset, chunk.end_offset):
            covered[index] = True
    if not all(covered):
        missing = covered.count(False)
        raise InvalidPreparedTextError(
            f"Chunking lost {missing} character(s) of prepared text."
        )
    for expected, chunk in enumerate(chunks):
        if chunk.chunk_index != expected:
            raise InvalidPreparedTextError("Chunk indexes are not sequential.")
