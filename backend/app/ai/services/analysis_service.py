"""Document analysis orchestration.

Receives extracted text and returns a validated ``AnalysisResult``.
Does not access FastAPI, SQLAlchemy, disk storage, or the database.
"""

from __future__ import annotations

import logging
import re

from app.ai.providers.base import AnalysisProvider, AnalysisRequest, ProviderError
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.chunking import TextChunk, chunk_document
from app.ai.services.consolidation import consolidate_chunk_results
from app.ai.services.evidence import find_evidence, validate_analysis_evidence
from app.ai.services.exceptions import (
    AnalysisConfigurationError,
    AnalysisError,
    AnalysisLimitExceededError,
    EmptyDocumentError,
    EvidencePolicyError,
    InvalidPreparedTextError,
)
from app.ai.services.prompts import (
    PROMPT_VERSION,
    build_chunk_analysis_prompt,
    build_full_document_analysis_prompt,
    build_summary_consolidation_prompt,
)
from app.ai.services.text_preparation import PreparedText, prepare_document_text
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Quoted spans inside a summary that should exist in the document or evidence.
_SUMMARY_QUOTES = re.compile(r'"([^"\n]{3,})"')


class DocumentAnalysisService:
    """Coordinates preparation, chunking, provider calls, and evidence checks."""

    def __init__(
        self,
        provider: AnalysisProvider,
        settings: Settings | None = None,
    ) -> None:
        if provider is None:
            raise AnalysisConfigurationError("An AnalysisProvider is required.")
        self._provider = provider
        self._settings = settings or get_settings()
        self._before_provider_call = None
        self._validate_settings()

    @property
    def prompt_version(self) -> str:
        return PROMPT_VERSION

    @property
    def provider(self) -> AnalysisProvider:
        return self._provider

    def _validate_settings(self) -> None:
        settings = self._settings
        if settings.analysis_chunk_size <= 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_CHUNK_SIZE must be greater than 0"
            )
        if settings.analysis_chunk_overlap < 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_CHUNK_OVERLAP must be greater than or equal to 0"
            )
        if settings.analysis_chunk_overlap >= settings.analysis_chunk_size:
            raise AnalysisConfigurationError(
                "ANALYSIS_CHUNK_OVERLAP must be smaller than ANALYSIS_CHUNK_SIZE"
            )
        if settings.analysis_max_chunks <= 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_MAX_CHUNKS must be greater than 0"
            )
        if settings.analysis_max_provider_calls <= 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_MAX_PROVIDER_CALLS must be greater than 0"
            )
        if settings.analysis_max_output_tokens <= 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_MAX_OUTPUT_TOKENS must be greater than 0"
            )
        if settings.analysis_chars_per_token <= 0:
            raise AnalysisConfigurationError(
                "ANALYSIS_CHARS_PER_TOKEN must be greater than 0"
            )

    def analyze_document(self, text: str, *, before_provider_call=None) -> AnalysisResult:
        """Run the full analysis pipeline and return a validated result.

        ``before_provider_call`` runs before every paid provider call; if it
        raises, analysis stops and no further call is made (lease renewal).
        """
        self._before_provider_call = before_provider_call
        try:
            return self._analyze(text)
        finally:
            self._before_provider_call = None

    def _analyze(self, text: str) -> AnalysisResult:
        prepared = prepare_document_text(
            text,
            chars_per_token=self._settings.analysis_chars_per_token,
        )
        chunks = chunk_document(
            prepared.text,
            chunk_size=self._settings.analysis_chunk_size,
            chunk_overlap=self._settings.analysis_chunk_overlap,
            max_chunks=self._settings.analysis_max_chunks,
        )
        self._enforce_provider_budget(len(chunks))

        if len(chunks) == 1:
            return self._analyze_single_chunk(prepared, chunks[0])
        return self._analyze_multi_chunk(prepared, chunks)

    def _enforce_provider_budget(self, chunk_count: int) -> None:
        # Single-chunk path: 1 call. Multi-chunk: N chunk calls + 1 summary.
        required = 1 if chunk_count == 1 else chunk_count + 1
        limit = self._settings.analysis_max_provider_calls
        if required > limit:
            raise AnalysisLimitExceededError(
                f"Analysis would require {required} provider calls but "
                f"ANALYSIS_MAX_PROVIDER_CALLS is {limit}."
            )

    def _call_provider(self, prompt: str) -> AnalysisResult:
        # Outside the try: its errors (e.g. lease lost) must propagate unchanged.
        if self._before_provider_call is not None:
            self._before_provider_call()
        try:
            return self._provider.analyze(AnalysisRequest(text=prompt))
        except ProviderError:
            raise
        except AnalysisError:
            raise
        except Exception as exc:
            logger.exception("Unexpected provider failure during analysis")
            raise AnalysisError("Analysis provider failed unexpectedly.") from exc

    def _analyze_single_chunk(
        self, prepared: PreparedText, chunk: TextChunk
    ) -> AnalysisResult:
        prompt = build_full_document_analysis_prompt(document_text=chunk.text)
        raw = self._call_provider(prompt)
        validated = validate_analysis_evidence(prepared.text, raw)
        result = validated.result
        self._validate_summary_quotes(prepared.text, result)
        return result

    def _analyze_multi_chunk(
        self, prepared: PreparedText, chunks: list[TextChunk]
    ) -> AnalysisResult:
        chunk_results: list[AnalysisResult] = []
        for chunk in chunks:
            prompt = build_chunk_analysis_prompt(
                chunk_text=chunk.text,
                chunk_index=chunk.chunk_index,
                chunk_count=len(chunks),
                section_heading=chunk.section_heading,
            )
            raw = self._call_provider(prompt)
            validated_chunk = validate_analysis_evidence(prepared.text, raw)
            chunk_results.append(validated_chunk.result)

        consolidated = consolidate_chunk_results(chunk_results)
        # Evidence already filtered per chunk against full prepared text;
        # re-validate the merged result for safety.
        validated = validate_analysis_evidence(prepared.text, consolidated)
        merged = validated.result

        summary_prompt = build_summary_consolidation_prompt(
            validated=merged,
            document_word_count=prepared.word_count,
            chunk_count=len(chunks),
        )
        summary_raw = self._call_provider(summary_prompt)
        executive_summary = summary_raw.executive_summary.strip()
        if not executive_summary:
            raise EvidencePolicyError(
                "Provider returned an empty executive summary during consolidation."
            )

        final = AnalysisResult(
            executive_summary=executive_summary,
            key_findings=list(merged.key_findings),
            entities=list(merged.entities),
            important_dates_and_figures=list(merged.important_dates_and_figures),
            topics=list(merged.topics),
        )
        self._validate_summary_quotes(prepared.text, final)
        # Final pass: findings must still be evidence-backed.
        final_validated = validate_analysis_evidence(prepared.text, final)
        if final_validated.dropped_findings or final_validated.dropped_dates_and_figures:
            raise EvidencePolicyError(
                "Final analysis contained unsupported evidence after consolidation."
            )
        return final_validated.result

    def _validate_summary_quotes(
        self, prepared_text: str, result: AnalysisResult
    ) -> None:
        """Reject summaries that include unverifiable quoted spans.

        Unquoted claims are not semantically verified; quote checks only
        confirm that cited text exists in the document.
        """
        for quote in _SUMMARY_QUOTES.findall(result.executive_summary):
            match = find_evidence(prepared_text, quote)
            if not match.verified:
                raise EvidencePolicyError(
                    "Executive summary contains a quotation that is not "
                    "present in the document text."
                )


def analyze_document(
    text: str,
    *,
    provider: AnalysisProvider,
    settings: Settings | None = None,
) -> AnalysisResult:
    """Analyse extracted document text with an injected provider."""
    service = DocumentAnalysisService(provider=provider, settings=settings)
    return service.analyze_document(text)


__all__ = [
    "DocumentAnalysisService",
    "analyze_document",
    "EmptyDocumentError",
    "InvalidPreparedTextError",
    "AnalysisLimitExceededError",
    "AnalysisConfigurationError",
    "EvidencePolicyError",
    "AnalysisError",
]
