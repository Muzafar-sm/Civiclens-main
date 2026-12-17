"""Conservative consolidation of chunk-level analysis results."""

from __future__ import annotations

from app.ai.schemas.analysis import (
    AnalysisResult,
    DateOrFigure,
    EntityMention,
    KeyFinding,
)
from app.ai.services.prompts import CHUNK_SUMMARY_PLACEHOLDER


def _norm_key(*parts: str) -> str:
    return " | ".join(" ".join(part.split()).casefold() for part in parts)


def consolidate_chunk_results(results: list[AnalysisResult]) -> AnalysisResult:
    """Merge chunk results without inventing new conclusions.

    Deduplication is exact after whitespace/case normalization of identity
    fields. Near-paraphrases are preserved as distinct findings.
    """
    findings: list[KeyFinding] = []
    seen_findings: set[str] = set()
    entities: list[EntityMention] = []
    seen_entities: set[str] = set()
    dates: list[DateOrFigure] = []
    seen_dates: set[str] = set()
    topics: list[str] = []
    seen_topics: set[str] = set()

    for result in results:
        for finding in result.key_findings:
            key = _norm_key(
                finding.title,
                finding.description,
                finding.supporting_evidence,
            )
            if key in seen_findings:
                continue
            seen_findings.add(key)
            findings.append(finding)

        for entity in result.entities:
            key = _norm_key(entity.name, entity.entity_type)
            if key in seen_entities:
                continue
            seen_entities.add(key)
            entities.append(entity)

        for item in result.important_dates_and_figures:
            key = _norm_key(item.value, item.label, item.source_evidence)
            if key in seen_dates:
                continue
            seen_dates.add(key)
            dates.append(item)

        for topic in result.topics:
            key = topic.casefold()
            if key in seen_topics:
                continue
            seen_topics.add(key)
            topics.append(topic)

    return AnalysisResult(
        executive_summary=CHUNK_SUMMARY_PLACEHOLDER,
        key_findings=findings,
        entities=entities,
        important_dates_and_figures=dates,
        topics=topics,
    )
