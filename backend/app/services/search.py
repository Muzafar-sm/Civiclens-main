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
    # NUL cannot be sent to PostgreSQL.
    query = query.replace("\x00", " ")[:MAX_QUERY_CHARS]
    english, hindi = session.execute(_PARSE, {"query": query}).one()
    if not english and not hindi:
        return SearchResult(
            "none", ["Enter at least one specific word. Very common words are ignored."], []
        )

    def run(english_query: str, hindi_query: str) -> list[Passage]:
        rows = session.execute(
            _SEARCH,
            {"english": english_query, "hindi": hindi_query, "owner_id": owner_id,
             "document_id": document_id, "limit": min(max(limit, 1), MAX_RESULTS)},
        )
        return [Passage(*row) for row in rows]

    notices = _notices(session, query, owner_id)
    passages = run(english, hindi)
    match = "all"
    # A question rarely has all its words in one passage. Exclusions and OR keep
    # their exact meaning, so those queries are not loosened.
    if not passages and not set("!|") & set(english + hindi):
        passages = run(english.replace(" & ", " | "), hindi.replace(" & ", " | "))
        match = "any"
        if passages:
            notices.insert(0, "No passage contains all your terms. These contain some of them.")
    if not passages:
        return SearchResult("none", ["No matching passage was found.", *notices], [])
    return SearchResult(match, notices, passages)
