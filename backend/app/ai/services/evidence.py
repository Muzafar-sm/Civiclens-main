"""Deterministic evidence quotation verification against prepared text.

Matching proves only that a supporting quotation exists in the document.
It does not prove that the model's interpretation is correct.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.ai.schemas.analysis import AnalysisResult, DateOrFigure, KeyFinding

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


def filter_supported_findings(
    prepared_text: str,
    findings: list[KeyFinding],
) -> tuple[list[KeyFinding], list[EvidenceMatch], int]:
    """Keep findings whose supporting_evidence is verified; drop the rest."""
    kept: list[KeyFinding] = []
    checks: list[EvidenceMatch] = []
    dropped = 0
    for finding in findings:
        match = find_evidence(prepared_text, finding.supporting_evidence)
        checks.append(match)
        if match.verified:
            kept.append(finding)
        else:
            dropped += 1
    return kept, checks, dropped


def filter_supported_dates(
    prepared_text: str,
    items: list[DateOrFigure],
) -> tuple[list[DateOrFigure], list[EvidenceMatch], int]:
    """Keep dates/figures whose source_evidence is verified; drop the rest."""
    kept: list[DateOrFigure] = []
    checks: list[EvidenceMatch] = []
    dropped = 0
    for item in items:
        match = find_evidence(prepared_text, item.source_evidence)
        checks.append(match)
        if match.verified:
            kept.append(item)
        else:
            dropped += 1
    return kept, checks, dropped


def validate_analysis_evidence(
    prepared_text: str,
    result: AnalysisResult,
) -> ValidatedAnalysis:
    """Drop unsupported findings/dates; preserve entities and topics."""
    findings, finding_checks, dropped_findings = filter_supported_findings(
        prepared_text, list(result.key_findings)
    )
    dates, date_checks, dropped_dates = filter_supported_dates(
        prepared_text, list(result.important_dates_and_figures)
    )
    validated = result.model_copy(
        update={
            "key_findings": findings,
            "important_dates_and_figures": dates,
        }
    )
    return ValidatedAnalysis(
        result=validated,
        dropped_findings=dropped_findings,
        dropped_dates_and_figures=dropped_dates,
        evidence_checks=tuple(finding_checks + date_checks),
    )
