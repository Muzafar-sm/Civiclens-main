"""Deterministic evidence quotation verification against prepared text.

Matching proves only that a supporting quotation exists in the document.
It does not prove that the model's interpretation is correct.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from app.ai.schemas.analysis import (
    AnalysisResult,
    DateOrFigure,
    EntityMention,
    KeyFinding,
)

_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class EvidenceMatch:
    """Result of locating a quotation in prepared document text."""

    quotation: str
    found: bool
    start_offset: int | None
    end_offset: int | None
    matched_via: Literal["exact", "normalized"] | None

    @property
    def verified(self) -> bool:
        return self.found and self.start_offset is not None and self.end_offset is not None


@dataclass(frozen=True)
class ValidatedAnalysis:
    """Analysis content after unsupported evidence was removed."""

    result: AnalysisResult
    dropped_findings: int
    dropped_dates_and_figures: int
    evidence_checks: tuple[EvidenceMatch, ...]


def normalize_for_match(text: str) -> str:
    """Safe normalization: line endings and repeated whitespace only."""
    return _WHITESPACE.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


# One analysis checks hundreds of quotations against the same long text.
@lru_cache(maxsize=2)
def _build_normalized_index(text: str) -> tuple[str, list[int]]:
    """Map normalized string positions back to original character indexes.

    Each normalized character maps to the original index of that character.
    Spaces inserted for whitespace runs map to the first whitespace index.
    """
    normalized_chars: list[str] = []
    index_map: list[int] = []
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch.isspace():
            ws_start = i
            while i < length and text[i].isspace():
                i += 1
            if normalized_chars and normalized_chars[-1] != " ":
                normalized_chars.append(" ")
                index_map.append(ws_start)
            continue
        normalized_chars.append(ch)
        index_map.append(i)
        i += 1
    # Trim leading/trailing spaces to match normalize_for_match().
    start = 0
    end = len(normalized_chars)
    while start < end and normalized_chars[start] == " ":
        start += 1
    while end > start and normalized_chars[end - 1] == " ":
        end -= 1
    return "".join(normalized_chars[start:end]), index_map[start:end]


def find_evidence(prepared_text: str, quotation: str) -> EvidenceMatch:
    """Locate ``quotation`` in prepared text.

    Matching policy:
    1. Exact substring search; on multiple hits, use the leftmost occurrence.
    2. If that fails, normalized whitespace search with the same leftmost policy.
    3. Never fuzzy or semantic matching.
    """
    quote = quotation or ""
    if not quote.strip():
        return EvidenceMatch(
            quotation=quote,
            found=False,
            start_offset=None,
            end_offset=None,
            matched_via=None,
        )

    exact_index = prepared_text.find(quote)
    if exact_index != -1:
        return EvidenceMatch(
            quotation=quote,
            found=True,
            start_offset=exact_index,
            end_offset=exact_index + len(quote),
            matched_via="exact",
        )

    # Also try stripped exact quote without changing internal whitespace.
    stripped = quote.strip()
    if stripped != quote:
        exact_index = prepared_text.find(stripped)
        if exact_index != -1:
            return EvidenceMatch(
                quotation=quote,
                found=True,
                start_offset=exact_index,
                end_offset=exact_index + len(stripped),
                matched_via="exact",
            )

    norm_doc, index_map = _build_normalized_index(prepared_text)
    norm_quote = normalize_for_match(quote)
    if not norm_quote:
        return EvidenceMatch(
            quotation=quote,
            found=False,
            start_offset=None,
            end_offset=None,
            matched_via=None,
        )

    norm_index = norm_doc.find(norm_quote)
    if norm_index == -1:
        return EvidenceMatch(
            quotation=quote,
            found=False,
            start_offset=None,
            end_offset=None,
            matched_via=None,
        )

    # Map normalized span back to original offsets (exclusive end).
    start_offset = index_map[norm_index]
    last_norm = norm_index + len(norm_quote) - 1
    end_offset = index_map[last_norm] + 1
    return EvidenceMatch(
        quotation=quote,
        found=True,
        start_offset=start_offset,
        end_offset=end_offset,
        matched_via="normalized",
    )


# Shorter quotations match by accident and support nothing.
MIN_QUOTE_CHARS = 12
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_MONTHS = (
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
)
_MONTH_NAME = re.compile(r"\b(" + "|".join(_MONTHS) + r")[a-z]*\b", re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    """Numbers without grouping commas or leading zeros: '1,25,000' -> '125000'."""
    ascii_digits = text.translate(_DEVANAGARI_DIGITS)
    found = (match.replace(",", "") for match in _NUMBER.findall(ascii_digits))
    return {number.lstrip("0") or "0" for number in found}


def _numbers_and_months(text: str) -> set[str]:
    """Numbers in ``text``. A month name counts as its number."""
    months = {str(_MONTHS.index(name.lower()) + 1) for name in _MONTH_NAME.findall(text)}
    return _numbers(text) | months


# Only for whole documents: short quotations would push them out of the cache.
_document_numbers = lru_cache(maxsize=2)(_numbers_and_months)


def numbers_supported(claim: str, document: str) -> bool:
    """Every number in ``claim`` is in the document."""
    return _numbers(claim) <= _document_numbers(document)


def filter_supported_entities(
    prepared_text: str, entities: list[EntityMention]
) -> list[EntityMention]:
    """Keep entities whose name occurs in the document."""
    document = normalize_for_match(prepared_text).casefold()
    return [e for e in entities if normalize_for_match(e.name).casefold() in document]


def add_source_locations(source_text: str, result: AnalysisResult) -> AnalysisResult:
    """Replace the model's claimed locations with the page or line of each quote.

    ``source_text`` is the stored extraction. PDF pages in it end with a form feed.
    """
    unit, separator = ("Page", "\f") if "\f" in source_text else ("Line", "\n")

    def locate(finding: KeyFinding) -> KeyFinding:
        start = find_evidence(source_text, finding.supporting_evidence).start_offset
        location = (
            None if start is None else f"{unit} {source_text.count(separator, 0, start) + 1}"
        )
        return finding.model_copy(update={"source_location": location})

    return result.model_copy(update={"key_findings": [locate(f) for f in result.key_findings]})


def filter_supported_findings(
    prepared_text: str,
    findings: list[KeyFinding],
) -> tuple[list[KeyFinding], list[EvidenceMatch], int]:
    """Keep findings with a verified quote whose numbers are in the document."""
    kept: list[KeyFinding] = []
    checks: list[EvidenceMatch] = []
    dropped = 0
    for finding in findings:
        match = find_evidence(prepared_text, finding.supporting_evidence)
        checks.append(match)
        if (
            match.verified
            and len(finding.supporting_evidence) >= MIN_QUOTE_CHARS
            and numbers_supported(f"{finding.title} {finding.description}", prepared_text)
        ):
            kept.append(finding)
        else:
            dropped += 1
    return kept, checks, dropped


def filter_supported_dates(
    prepared_text: str,
    items: list[DateOrFigure],
) -> tuple[list[DateOrFigure], list[EvidenceMatch], int]:
    """Keep dates/figures whose verified quote contains the value's numbers."""
    kept: list[DateOrFigure] = []
    checks: list[EvidenceMatch] = []
    dropped = 0
    for item in items:
        match = find_evidence(prepared_text, item.source_evidence)
        checks.append(match)
        if match.verified and _numbers(item.value) <= _numbers_and_months(item.source_evidence):
            kept.append(item)
        else:
            dropped += 1
    return kept, checks, dropped


def validate_analysis_evidence(
    prepared_text: str,
    result: AnalysisResult,
) -> ValidatedAnalysis:
    """Drop unsupported findings, dates and entities. Topics are not checked."""
    findings, finding_checks, dropped_findings = filter_supported_findings(
        prepared_text, list(result.key_findings)
    )
    dates, date_checks, dropped_dates = filter_supported_dates(
        prepared_text, list(result.important_dates_and_figures)
    )
    validated = result.model_copy(
        update={
            "key_findings": findings,
            "entities": filter_supported_entities(prepared_text, list(result.entities)),
            "important_dates_and_figures": dates,
        }
    )
    return ValidatedAnalysis(
        result=validated,
        dropped_findings=dropped_findings,
        dropped_dates_and_figures=dropped_dates,
        evidence_checks=tuple(finding_checks + date_checks),
    )
