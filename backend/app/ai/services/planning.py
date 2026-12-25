"""Decide before the first paid call whether an analysis fits its limits."""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.ai.providers.base import AnalysisRequest
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.chunking import TextChunk, chunk_document
from app.ai.services.exceptions import AnalysisLimitExceededError
from app.ai.services.prompts import (
    build_chunk_analysis_prompt,
    build_full_document_analysis_prompt,
)
from app.ai.services.text_preparation import PreparedText, prepare_document_text
from app.core.config import Settings

# Room for message framing and the provider's own rendering of the schema.
_FRAMING_TOKENS = 1000


@dataclass(frozen=True)
class AnalysisPlan:
    prepared: PreparedText
    chunks: list[TextChunk]
    provider_calls: int
    max_cost_usd: float


def chunk_request(
    chunks: list[TextChunk], index: int, settings: Settings
) -> AnalysisRequest:
    max_items = settings.analysis_max_items_per_chunk
    if len(chunks) == 1:
        return build_full_document_analysis_prompt(
            document_text=chunks[0].text, max_items=max_items
        )
    return build_chunk_analysis_prompt(
        chunk_text=chunks[index].text,
        chunk_index=index,
        chunk_count=len(chunks),
        max_items=max_items,
    )


def _max_input_tokens(request: AnalysisRequest) -> int:
    # A token covers at least one byte, so the byte count is never too low.
    schema = json.dumps(AnalysisResult.model_json_schema())
    return len((request.instructions + request.text + schema).encode()) + _FRAMING_TOKENS


def _max_cost(requests: list[AnalysisRequest], settings: Settings) -> float:
    """Upper estimate in USD for one job, including restarts after a crash.

    Every call is priced at its full output limit. The final summary call is
    assumed to receive everything the other calls could have written. Each extra
    attempt repeats at most the one call that was running, because finished parts
    are saved. Calls answered with 429 or 5xx are assumed to be free.
    """
    output = settings.analysis_max_output_tokens
    calls = [(_max_input_tokens(request), output) for request in requests]
    if len(calls) > 1:
        calls.append((len(calls) * output + _FRAMING_TOKENS, output))
    prices = [
        (i * settings.openai_input_price + o * settings.openai_output_price) / 1_000_000
        for i, o in calls
    ]
    return sum(prices) + (settings.analysis_max_attempts - 1) * max(prices)


def plan_analysis(text: str | None, settings: Settings) -> AnalysisPlan:
    """Prepare and chunk ``text``. Raises ``AnalysisLimitExceededError`` over a limit."""
    prepared = prepare_document_text(text, chars_per_token=settings.analysis_chars_per_token)
    chunks = chunk_document(
        prepared.text,
        chunk_size=settings.analysis_chunk_size,
        chunk_overlap=settings.analysis_chunk_overlap,
        max_chunks=settings.analysis_max_chunks,
    )
    # One chunk: one call. Several: one call each, then one for the summary.
    calls = 1 if len(chunks) == 1 else len(chunks) + 1
    if calls > settings.analysis_max_provider_calls:
        raise AnalysisLimitExceededError(
            f"Analysis would require {calls} provider calls but "
            f"ANALYSIS_MAX_PROVIDER_CALLS is {settings.analysis_max_provider_calls}."
        )
    cost = _max_cost([chunk_request(chunks, i, settings) for i in range(len(chunks))], settings)
    if cost > settings.analysis_max_cost_usd:
        raise AnalysisLimitExceededError(
            f"Analysis could cost up to ${cost:.2f} but ANALYSIS_MAX_COST_USD is "
            f"${settings.analysis_max_cost_usd:.2f}."
        )
    return AnalysisPlan(prepared, chunks, calls, cost)
