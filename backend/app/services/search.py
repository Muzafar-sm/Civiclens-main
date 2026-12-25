"""Keyword search over a user's own passages. PostgreSQL only.

Every query filters by owner in the same WHERE clause as the text match, so no
other user's row is ever ranked or returned. This returns source passages. It
does not generate answers.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from app.models import Document
from app.services.access import get_owned_document, require_owner_id
from app.services.indexing import needs_index

MAX_QUERY_CHARS = 500
MAX_RESULTS = 50

# The add_document_chunks migration applies the same rule to the stored text:
# Devanagari digits to ASCII, "1,25,000" to "125000", "14/2025" to "14 2025",
# "Rs.500" to "Rs. 500". Change both together.
NORMALIZE = r"""regexp_replace(regexp_replace(regexp_replace(
    translate({}, '०१२३४५६७८९', '0123456789'),
    '(\d),(?=(?:\d{{2,3}},)*\d{{3}}(?!\d))', '\1', 'g'),
    '(\w)[-/–](?=\d)', '\1 ', 'g'),
    '(\D)\.(?=\d)', '\1. ', 'g')"""

# Two rules, because each passage is matched under the language it was indexed in.
_PARSE = text(
    rf"""SELECT websearch_to_tsquery('english', q)::text, websearch_to_tsquery('hindi', q)::text
    FROM (SELECT {NORMALIZE.format("CAST(:query AS text)")} AS q) AS normalized"""
)
_SEARCH = text(
    """
    SELECT c.id, c.document_id, d.filename, c.page, c.heading, c.char_start, c.char_end,
           c.body,
           ts_rank_cd(c.tsv, CASE WHEN c.search_config = 'hindi'::regconfig
                      THEN CAST(:hindi AS tsquery) ELSE CAST(:english AS tsquery) END, 1) AS score
    FROM document_chunks AS c
    JOIN documents AS d ON d.id = c.document_id AND d.owner_id = c.owner_id
    WHERE c.owner_id = :owner_id
      AND (CAST(:document_id AS integer) IS NULL OR c.document_id = :document_id)
      AND ((c.search_config = 'english'::regconfig AND c.tsv @@ CAST(:english AS tsquery))
        OR (c.search_config = 'hindi'::regconfig AND c.tsv @@ CAST(:hindi AS tsquery)))
    ORDER BY score DESC, c.document_id DESC, c.ordinal
    LIMIT :limit
    """
)

_OPENING = text(
    """
    SELECT c.id, c.document_id, d.filename, c.page, c.heading, c.char_start, c.char_end,
           c.body, 0.0 AS score
    FROM document_chunks AS c
    JOIN documents AS d ON d.id = c.document_id AND d.owner_id = c.owner_id
    WHERE c.owner_id = :owner_id AND c.document_id = :document_id
    ORDER BY c.ordinal
    LIMIT :limit
    """
)


class SearchDocumentNotFoundError(Exception):
    """The document to search in is missing or not the caller's."""


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    document_id: int
    filename: str
    page: int | None
    heading: str | None
    char_start: int
    char_end: int
    text: str
    score: float


@dataclass(frozen=True)
class SearchResult:
    # "all": every term matched. "any": nothing did, so some terms did. "none".
    match: str
    notices: list[str]
    passages: list[Passage]


def _notices(session: Session, query: str, owner_id: int) -> list[str]:
    notices = []
    if any(c.isalpha() and ord(c) > 0x24F for c in query):
        notices.append(
            "Word forms are recognised only for English and Hindi. In Marathi and other "
            "languages, use the exact word from the document."
        )
    pending = select(
        exists().where(Document.owner_id == owner_id, *needs_index())
    )
    if session.execute(pending).scalar():
        notices.append("Some of your documents are not searchable yet.")
    return notices


def _parse(session: Session, query: str) -> tuple[str, str]:
    """The query as (English, Hindi) tsqueries. Both empty if no word is left."""
    # NUL cannot be sent to PostgreSQL.
    query = query.replace("\x00", " ")[:MAX_QUERY_CHARS]
    return tuple(session.execute(_PARSE, {"query": query}).one())


def _run(
    session: Session, parsed: tuple[str, str], owner_id: int, document_id: int | None, limit: int
) -> list[Passage]:
    rows = session.execute(
        _SEARCH,
        {"english": parsed[0], "hindi": parsed[1], "owner_id": owner_id,
         "document_id": document_id, "limit": min(max(limit, 1), MAX_RESULTS)},
    )
    return [Passage(*row) for row in rows]


def _any_term(parsed: tuple[str, str]) -> tuple[str, str] | None:
    """The same terms, any of which may match. Exclusions and OR are not loosened."""
    if set("!|") & set("".join(parsed)):
        return None
    return parsed[0].replace(" & ", " | "), parsed[1].replace(" & ", " | ")


def passages_for_question(
    session: Session,
    question: str,
    *,
    owner_id: int,
    limit: int,
    document_id: int | None = None,
) -> list[Passage]:
    """Passages with all terms of the question first, then passages with some.

    For one document, its opening fills what is left: "What is this about?" has
    no word to search for.
    """
    owner_id = require_owner_id(owner_id)
    found: dict[int, Passage] = {}
    parsed = _parse(session, question)
    if any(parsed):
        for query in filter(None, (parsed, _any_term(parsed))):
            if len(found) < limit:
                for passage in _run(session, query, owner_id, document_id, limit):
                    found.setdefault(passage.chunk_id, passage)
    if document_id is not None and len(found) < limit:
        for row in session.execute(
            _OPENING, {"owner_id": owner_id, "document_id": document_id, "limit": limit}
        ):
            found.setdefault(row.id, Passage(*row))
    return list(found.values())[:limit]


def search_passages(
    session: Session,
    query: str,
    *,
    owner_id: int,
    document_id: int | None = None,
    limit: int = 10,
) -> SearchResult:
    owner_id = require_owner_id(owner_id)
    if document_id is not None and get_owned_document(session, document_id, owner_id) is None:
        raise SearchDocumentNotFoundError(document_id)
    parsed = _parse(session, query)
    if not any(parsed):
        return SearchResult(
            "none", ["Enter at least one specific word. Very common words are ignored."], []
        )

    notices = _notices(session, query, owner_id)
    passages = _run(session, parsed, owner_id, document_id, limit)
    match = "all"
    # A question rarely has all its words in one passage.
    loose = _any_term(parsed)
    if not passages and loose:
        passages = _run(session, loose, owner_id, document_id, limit)
        match = "any"
        if passages:
            notices.insert(0, "No passage contains all your terms. These contain some of them.")
    if not passages:
        return SearchResult("none", ["No matching passage was found.", *notices], [])
    return SearchResult(match, notices, passages)
