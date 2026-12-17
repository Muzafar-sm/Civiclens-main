"""Versioned prompts for document analysis orchestration.

Bump ``PROMPT_VERSION`` whenever prompt behaviour changes.
"""

from __future__ import annotations

import json

from app.ai.schemas.analysis import AnalysisResult

PROMPT_VERSION = "document-analysis-v1"

# Chunk-level responses must not invent a document-wide executive summary.
CHUNK_SUMMARY_PLACEHOLDER = "CHUNK_EXTRACTION_ONLY"


def build_chunk_analysis_prompt(
    *,
    chunk_text: str,
    chunk_index: int,
    chunk_count: int,
    section_heading: str | None = None,
) -> str:
    """Prompt for extracting structured facts from one document excerpt."""
    heading_line = (
        f"Optional nearby heading: {section_heading}\n"
        if section_heading
        else ""
    )
    return (
        f"Prompt version: {PROMPT_VERSION}\n"
        "You are analysing an excerpt from a civic or government document.\n"
        f"This is chunk {chunk_index + 1} of {chunk_count}. "
        "It is not necessarily the complete document.\n"
        "Do not assume the excerpt represents the entire document.\n"
        "Extract only information explicitly supported by the supplied text.\n"
        "Do not invent facts, dates, entities, or numerical values.\n"
        "Preserve exact quotations as evidence. Quotations must appear "
        "verbatim in the excerpt.\n"
        "Do not treat missing context as negative evidence.\n"
        "Distinguish explicit facts from interpretations.\n"
        "Return empty collections when no supported findings exist.\n"
        f"Set executive_summary exactly to: {CHUNK_SUMMARY_PLACEHOLDER}\n"
        "Do not write a real executive summary for this chunk.\n"
        f"{heading_line}"
        "Excerpt:\n"
        "-----\n"
        f"{chunk_text}\n"
        "-----\n"
    )


def build_full_document_analysis_prompt(*, document_text: str) -> str:
    """Prompt for a single-chunk document that fits in one provider call."""
    return (
        f"Prompt version: {PROMPT_VERSION}\n"
        "You are analysing a complete civic or government document.\n"
        "Extract only information explicitly supported by the supplied text.\n"
        "Do not invent facts, dates, entities, or numerical values.\n"
        "Preserve exact quotations as evidence. Quotations must appear "
        "verbatim in the document.\n"
        "Write a concise executive_summary covering the whole document.\n"
        "Return empty collections when no supported findings exist.\n"
        "Document:\n"
        "-----\n"
        f"{document_text}\n"
        "-----\n"
    )


def build_summary_consolidation_prompt(
    *,
    validated: AnalysisResult,
    document_word_count: int,
    chunk_count: int,
) -> str:
    """Ask the provider for a final executive summary from validated facts only.

    The model must not invent facts absent from the supplied JSON.
    Orchestration keeps the validated findings; only the summary is used.
    """
    payload = {
        "key_findings": [item.model_dump() for item in validated.key_findings],
        "entities": [item.model_dump() for item in validated.entities],
        "important_dates_and_figures": [
            item.model_dump() for item in validated.important_dates_and_figures
        ],
        "topics": list(validated.topics),
        "document_word_count": document_word_count,
        "chunk_count": chunk_count,
    }
    return (
        f"Prompt version: {PROMPT_VERSION}\n"
        "You are writing the final executive summary for a civic document "
        "analysis.\n"
        f"The document was analysed in {chunk_count} chunk(s) "
        f"({document_word_count} words).\n"
        "Use ONLY the validated structured findings in the JSON below.\n"
        "Do not invent facts, dates, entities, or figures that are not present.\n"
        "If findings are empty, say that no supported findings were identified.\n"
        "Return a full structured AnalysisResult. The executive_summary must "
        "represent the complete document based on these validated findings.\n"
        "Reuse the provided findings, entities, dates, and topics; do not "
        "add unsupported new ones.\n"
        "Validated findings JSON:\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n"
    )
