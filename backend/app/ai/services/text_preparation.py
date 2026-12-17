"""Prepare extracted document text for analysis.

Does not truncate. Does not call providers. Does not touch the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ai.services.exceptions import EmptyDocumentError, InvalidPreparedTextError

# Form-feed and other common PDF extraction control characters.
_CONTROL_ARTIFACTS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Collapse 3+ consecutive newlines to a paragraph break (two newlines).
_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class PreparedText:
    """Normalized document text plus lightweight metrics."""

    text: str
    original_char_count: int
    prepared_char_count: int
    word_count: int
    estimated_token_count: int


def estimate_token_count(text: str, *, chars_per_token: float = 4.0) -> int:
    """Conservative character-based token estimate. No tokenizer dependency."""
    if chars_per_token <= 0:
        raise ValueError("chars_per_token must be greater than 0")
    if not text:
        return 0
    return max(1, int(round(len(text) / chars_per_token)))


def prepare_document_text(
    text: str | None,
    *,
    chars_per_token: float = 4.0,
) -> PreparedText:
    """Normalize extracted text while preserving structure and meaning.

    Rejects missing or whitespace-only input. Never truncates.
    """
    if text is None:
        raise EmptyDocumentError("Document text is missing.")

    original_char_count = len(text)
    if not text.strip():
        raise EmptyDocumentError("Document text is empty or whitespace-only.")

    prepared = text.replace("\r\n", "\n").replace("\r", "\n")
    prepared = _CONTROL_ARTIFACTS.sub("", prepared)
    prepared = _EXCESS_BLANK_LINES.sub("\n\n", prepared)
    prepared = prepared.strip()

    if not prepared:
        raise InvalidPreparedTextError(
            "Document text became empty after preparation."
        )

    words = prepared.split()
    return PreparedText(
        text=prepared,
        original_char_count=original_char_count,
        prepared_char_count=len(prepared),
        word_count=len(words),
        estimated_token_count=estimate_token_count(
            prepared, chars_per_token=chars_per_token
        ),
    )
