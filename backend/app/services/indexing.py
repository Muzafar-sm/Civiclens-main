"""Split a document into traceable passages and store them for keyword search."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import delete, exists, insert, select
from sqlalchemy.orm import Session

from app.ai.services.chunking import chunk_document
from app.models import Document, DocumentChunk

logger = logging.getLogger(__name__)

# Raise when chunking or language rules change, then run ``documents index``.
INDEX_VERSION = 1
CHUNK_CHARS = 1500
OVERLAP_CHARS = 200

_DEVANAGARI = re.compile(r"[\u0900-\u097F]+")
# Frequent words that exist in one of the two languages only.
_HINDI_WORDS = frozenset("है हैं और के की का में से को ने था थे यह लिए".split())
_MARATHI_WORDS = frozenset("आहे आहेत आणि या व होते होता केले केली करण्यात येईल नाही ही हे".split())
_HEADING = re.compile(
    r"(?i:chapter|part|section|schedule|annex(?:ure)?|article|appendix)\s+(?:[\dIVXLC]+|[A-Z])\b"
    r"|\d+(?:\.\d+)*[.)]?\s+[A-Z]"
)


@dataclass(frozen=True)
class Passage:
    char_start: int
    char_end: int
    page: int | None
    heading: str | None


def detect_search_config(text: str) -> str:
    """The PostgreSQL text search configuration for a document.

    ``hindi`` stems Hindi and also the English words in the same text. Everything
    else uses ``english``, which matches other scripts by exact word. That
    includes Marathi: PostgreSQL has no rules for it, and Hindi rules would cut
    its words in the wrong places.
    """
    words = _DEVANAGARI.findall(text)
    hindi = sum(word in _HINDI_WORDS for word in words)
    marathi = sum(word in _MARATHI_WORDS for word in words)
    return "hindi" if hindi > marathi else "english"


def _is_heading(line: str) -> bool:
    if not 3 <= len(line) <= 100 or line.endswith((".", ",", ";", ":")):
        return False
    letters = [c for c in line if c.isalpha()]
    return bool(_HEADING.match(line)) or (len(letters) >= 4 and line == line.upper() != line.lower())


def _headings(text: str) -> list[tuple[int, str]]:
    """(offset, line) of lines that look like headings, in order. Best effort."""
    found = []
    for match in re.finditer(r"[^\n\f]+", text):
        line = match.group().strip()
        if _is_heading(line):
            found.append((match.start(), line))
    return found


def split_passages(text: str) -> list[Passage]:
    """Overlapping passages that never cross a PDF page. Offsets refer to ``text``."""
    paged = "\f" in text
    headings = _headings(text)
    passages: list[Passage] = []
    current: str | None = None
    next_heading = 0
    offset = 0
    for number, page in enumerate(text.split("\f"), 1):
        if page.strip():
            for chunk in chunk_document(
                page, chunk_size=CHUNK_CHARS, chunk_overlap=OVERLAP_CHARS, max_chunks=len(page)
            ):
                start, end = offset + chunk.start_offset, offset + chunk.end_offset
                # The latest heading at or before the first text of this passage.
                first_text = start + len(chunk.text) - len(chunk.text.lstrip())
                while next_heading < len(headings) and headings[next_heading][0] <= first_text:
                    current = headings[next_heading][1]
                    next_heading += 1
                if chunk.text.strip():
                    passages.append(Passage(start, end, number if paged else None, current))
        offset += len(page) + 1
    return passages


def index_document(session: Session, document: Document) -> int:
    """Replace the document's passages. The caller owns the transaction.

    Call it with the document row locked or newly inserted: readers then see
    either the old passages or the new ones, and two runs cannot interleave.
    Documents without an owner or without text are not searchable.
    """
    session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    text = document.raw_text
    if document.owner_id is None or document.status != "ready" or not text:
        return 0
    config = detect_search_config(text)
    rows = [
        {
            "document_id": document.id,
            "owner_id": document.owner_id,
            "index_version": INDEX_VERSION,
            "ordinal": ordinal,
            "char_start": passage.char_start,
            "char_end": passage.char_end,
            "page": passage.page,
            "heading": passage.heading,
            "body": text[passage.char_start : passage.char_end],
            "search_config": config,
        }
        for ordinal, passage in enumerate(split_passages(text))
    ]
    if rows:
        session.execute(insert(DocumentChunk), rows)
    return len(rows)


def needs_index():
    """Owned, readable documents without passages of the current version."""
    current = exists().where(
        DocumentChunk.document_id == Document.id, DocumentChunk.index_version == INDEX_VERSION
    )
    return (Document.owner_id.is_not(None), Document.status == "ready", ~current)


def index_pending(session: Session, *, rebuild_all: bool = False) -> int:
    """Index each outdated document in its own transaction. Safe to repeat or stop."""
    conditions = needs_index()[:2] if rebuild_all else needs_index()
    ids = session.execute(select(Document.id).where(*conditions).order_by(Document.id)).scalars().all()
    session.rollback()
    done = 0
    for document_id in ids:
        # Locked, so a delete or a second run waits; gone or changed rows are skipped.
        document = session.execute(
            select(Document).where(Document.id == document_id, *conditions).with_for_update()
        ).scalar_one_or_none()
        if document is not None:
            index_document(session, document)
            done += 1
        session.commit()
        session.expunge_all()
    logger.info("Indexed %s documents for search", done)
    return done
