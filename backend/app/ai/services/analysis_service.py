"""Document analysis orchestration.

Receives extracted text and returns a validated ``AnalysisResult``.
Does not access FastAPI, SQLAlchemy, disk storage, or the database.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence

from app.ai.providers.base import (
    AnalysisProvider,
    AnalysisRequest,
    ProviderError,
    ProviderTransientError,
)
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.consolidation import consolidate_chunk_results
from app.ai.services.evidence import (
    add_source_locations,
    find_evidence,
    numbers_supported,
    validate_analysis_evidence,
)
from app.ai.services.exceptions import (
    AnalysisConfigurationError,
    AnalysisError,
    AnalysisLimitExceededError,
    EmptyDocumentError,
    EvidencePolicyError,
    InvalidPreparedTextError,
)
from app.ai.services.planning import AnalysisPlan, chunk_request, plan_analysis
from app.ai.services.prompts import PROMPT_VERSION, build_summary_consolidation_prompt
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Quoted spans inside a summary that should exist in the document or evidence.
# Waits before repeating one call the provider rejected with 429 or 5xx.
_TRANSIENT_RETRY_DELAYS = (5, 20)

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
        self._chunk_results: list[AnalysisResult] = []
        self._calls_total = 0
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

    def analyze_document(
        self,
        text: str,
        *,
        before_provider_call=None,
        finished_chunks: Sequence[AnalysisResult] = (),
    ) -> AnalysisResult:
        """Run the full analysis pipeline and return a validated result.

        ``before_provider_call(done, total, results)`` runs before every paid
        provider call; if it raises, analysis stops and no further call is made
        (lease renewal, progress, cancellation). ``results`` holds the validated
        chunk results so far. Passing them back as ``finished_chunks``, with the
        same text and settings, continues from there without repeating calls.
        """
        self._before_provider_call = before_provider_call
        try:
            plan = plan_analysis(text, self._settings)
            self._chunk_results = list(finished_chunks)[: len(plan.chunks)]
            self._calls_total = plan.provider_calls
            if len(plan.chunks) == 1:
                result = self._analyze_single_chunk(plan)
            else:
                result = self._analyze_multi_chunk(plan)
            return add_source_locations(text, result)
        finally:
            self._before_provider_call = None

    def _call_provider(self, request: AnalysisRequest) -> AnalysisResult:
        for delay in (*_TRANSIENT_RETRY_DELAYS, None):
            # Outside the try: its errors (e.g. lease lost) must propagate unchanged.
            if self._before_provider_call is not None:
                self._before_provider_call(
                    len(self._chunk_results), self._calls_total, self._chunk_results
                )
            try:
                result = self._call_once(request)
            except ProviderTransientError as exc:
                if delay is None:
                    raise
                logger.warning("%s Retrying this call in %ss.", exc, delay)
                time.sleep(delay)
            else:
                return result
        raise AssertionError("unreachable")

    def _call_once(self, request: AnalysisRequest) -> AnalysisResult:
        try:
            return self._provider.analyze(request)
        except ProviderError:
            raise
        except AnalysisError:
            raise
        except Exception as exc:
            logger.exception("Unexpected provider failure during analysis")
            raise AnalysisError("Analysis provider failed unexpectedly.") from exc

    def _analyze_single_chunk(self, plan: AnalysisPlan) -> AnalysisResult:
        raw = self._call_provider(chunk_request(plan.chunks, 0, self._settings))
        result = validate_analysis_evidence(plan.prepared.text, raw).result
        self._validate_summary(plan.prepared.text, result)
        return result

    def _analyze_multi_chunk(self, plan: AnalysisPlan) -> AnalysisResult:
        prepared = plan.prepared
        for index in range(len(self._chunk_results), len(plan.chunks)):
            raw = self._call_provider(chunk_request(plan.chunks, index, self._settings))
            self._chunk_results.append(validate_analysis_evidence(prepared.text, raw).result)

        consolidated = consolidate_chunk_results(self._chunk_results)
        # Evidence already filtered per chunk against full prepared text;
        # re-validate the merged result for safety.
        validated = validate_analysis_evidence(prepared.text, consolidated)
        merged = validated.result

        summary_prompt = build_summary_consolidation_prompt(
            validated=merged,
            document_word_count=prepared.word_count,
            chunk_count=len(plan.chunks),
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
        self._validate_summary(prepared.text, final)
        # Final pass: findings must still be evidence-backed.
        final_validated = validate_analysis_evidence(prepared.text, final)
        if final_validated.dropped_findings or final_validated.dropped_dates_and_figures:
            raise EvidencePolicyError(
                "Final analysis contained unsupported evidence after consolidation."
            )
        return final_validated.result

    def _validate_summary(
        self, prepared_text: str, result: AnalysisResult
    ) -> None:
        """Reject summaries with a quotation or number the document lacks.

        Other claims are not verified: these checks only confirm that cited
        text and figures exist somewhere in the document.
        """
        if not numbers_supported(result.executive_summary, prepared_text):
            raise EvidencePolicyError(
                "Executive summary contains a number that is not present in the "
                "document text."
            )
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
