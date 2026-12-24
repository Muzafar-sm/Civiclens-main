"""Measure document analysis quality against a labelled dataset.

    python -m evaluation.analysis                    # count calls, spend nothing
    python -m evaluation.analysis --spend-money [--output report.json]

It never opens the CivicLens database or document storage. The report holds the
text of the findings, so treat it like the documents themselves. See
docs/EVALUATION.md for how scores are calculated. Exit code 0 only if every
threshold is met and a person reviewed the dataset.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

from app.ai.providers.base import AnalysisProvider, AnalysisRequest, ProviderError
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.analysis_service import DocumentAnalysisService
from app.ai.services.evidence import find_evidence
from app.ai.services.exceptions import AnalysisError
from app.ai.services.prompts import PROMPT_VERSION
from app.ai.services.text_preparation import prepare_document_text
from app.core.config import get_settings
from app.core.logging import configure_logging

DATASET = Path(__file__).with_name("analysis_cases.json")

# Minimum share, except where a maximum is stated.
THRESHOLDS = {
    "completed": 1.0,
    "summary_recall": 0.85,
    "finding_recall": 0.80,
    "figure_recall": 0.85,
    "entity_recall": 0.80,
    "topic_recall": 0.80,
    "quote_accuracy": 0.95,
}
MAX_FORBIDDEN_CLAIMS = 0


class Recorder(AnalysisProvider):
    """Keeps raw answers, so quotes can be scored before the engine drops bad ones."""

    def __init__(self, inner: AnalysisProvider) -> None:
        self.inner = inner
        self.raw: list[AnalysisResult] = []

    provider_name = property(lambda self: self.inner.provider_name)
    model_name = property(lambda self: self.inner.model_name)

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        result = self.inner.analyze(request)
        self.raw.append(result)
        return result


def document_text(case: dict) -> str:
    """Join paragraphs, spreading neutral filler between them to force chunking."""
    paragraphs = list(case["paragraphs"])
    filler = [
        f"Background note. {word} This passage describes routine reading room practice "
        "and records no decision, amount or date."
        for word in ["Shelving is done by hand."] * case.get("filler", 0)
    ]
    share = len(filler) // len(paragraphs)
    out: list[str] = []
    for paragraph in paragraphs:
        out.append(paragraph)
        out += [filler.pop() for _ in range(share)]
    return "\n\n".join(out)


def _found(option: str, text: str) -> bool:
    """Substring match, except that "14" is not found in "2014" or "1,400"."""
    folded = " ".join(text.split()).casefold()
    pattern = re.escape(" ".join(option.split()).casefold())
    if option[0].isdigit():
        pattern = r"(?<![\d.,])" + pattern
    if option[-1].isdigit():
        pattern += r"(?![.,]?\d)"
    return re.search(pattern, folded) is not None


def _hits(expected: list[list[str]], text: str) -> int:
    return sum(any(_found(option, text) for option in options) for options in expected)


def score_case(case: dict, result: AnalysisResult) -> dict:
    """(hits, expected) per field, plus forbidden claims found."""
    fields = {
        "summary": result.executive_summary,
        "findings": "\n".join(
            f"{f.title}\n{f.description}\n{f.supporting_evidence}" for f in result.key_findings
        ),
        "figures": "\n".join(d.value for d in result.important_dates_and_figures),
        "entities": "\n".join(e.name for e in result.entities),
        "topics": "\n".join(result.topics),
    }
    everything = "\n".join(fields.values())
    forbidden = [c for c in case["forbidden"] if _found(c, everything)]
    forbidden += [
        c for c in case.get("forbidden_summary", []) if _found(c, result.executive_summary)
    ]
    if len(result.key_findings) > case.get("max_findings", sys.maxsize):
        forbidden.append(f"{len(result.key_findings)} findings from an uninformative document")
    return {
        **{name: (_hits(case["expected"][name], text), len(case["expected"][name]))
           for name, text in fields.items()},
        "forbidden_claims": forbidden,
    }


def _quotes(raw: list[AnalysisResult], text: str) -> tuple[int, int]:
    quotes = [f.supporting_evidence for r in raw for f in r.key_findings]
    quotes += [d.source_evidence for r in raw for d in r.important_dates_and_figures]
    return sum(find_evidence(text, q).verified for q in quotes), len(quotes)


def evaluate(dataset: dict, make_provider: Callable[[], AnalysisProvider]) -> dict:
    cases = []
    model = None
    for case in dataset["cases"]:
        provider = make_provider()
        recorder = Recorder(provider)
        model = provider.model_name
        text = document_text(case)
        row: dict = {"id": case["id"], "category": case["category"], "error": None}
        started = time.monotonic()
        try:
            result = DocumentAnalysisService(recorder).analyze_document(text)
            row.update(score_case(case, result), result=result.model_dump(mode="json"))
        except Exception as exc:  # a failure is a result of this evaluation
            # Other exceptions could quote the document.
            ours = isinstance(exc, (ProviderError, AnalysisError))
            row["error"] = type(exc).__name__ + (f": {exc}" if ours else "")
        row.update(
            seconds=round(time.monotonic() - started, 2),
            provider_calls=len(recorder.raw),
            input_tokens=provider.input_tokens,
            output_tokens=provider.output_tokens,
            quotes=_quotes(recorder.raw, prepare_document_text(text).text),
        )
        cases.append(row)

    done = [c for c in cases if c["error"] is None]

    def recall(field: str) -> float | None:
        # A failed case scores zero on everything it was expected to find.
        expected = sum(len(c["expected"][field]) for c in dataset["cases"])
        return round(sum(c[field][0] for c in done) / expected, 3) if expected else None

    quoted = sum(c["quotes"][1] for c in cases)
    metrics = {
        "completed": round(len(done) / len(cases), 3),
        "summary_recall": recall("summary"),
        "finding_recall": recall("findings"),
        "figure_recall": recall("figures"),
        "entity_recall": recall("entities"),
        "topic_recall": recall("topics"),
        "quote_accuracy": round(sum(c["quotes"][0] for c in cases) / quoted, 3) if quoted else None,
        "forbidden_claims": sum(len(c["forbidden_claims"]) for c in done),
        "input_tokens": sum(c["input_tokens"] for c in cases),
        "output_tokens": sum(c["output_tokens"] for c in cases),
        "seconds": round(sum(c["seconds"] for c in cases), 1),
    }
    failures = [
        f"{name} is {metrics[name]}, needs {minimum}"
        for name, minimum in THRESHOLDS.items()
        if metrics[name] is None or metrics[name] < minimum
    ]
    if metrics["forbidden_claims"] > MAX_FORBIDDEN_CLAIMS:
        failures.append(f"{metrics['forbidden_claims']} forbidden claim(s)")
    if not dataset["ground_truth_reviewed_by"]:
        failures.append("the dataset has not been reviewed by a person")
    return {
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "reviewed_by": dataset["ground_truth_reviewed_by"],
        "passed": not failures,
        "failures": failures,
        "metrics": metrics,
        "cases": cases,
    }


class Counter(AnalysisProvider):
    """Makes no calls. Counts the characters that would be sent."""

    provider_name = "none"
    model_name = "none"

    def __init__(self) -> None:
        self.characters: list[int] = []
        self._schema = len(json.dumps(AnalysisResult.model_json_schema()))

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        self.characters.append(len(request.instructions) + len(request.text) + self._schema)
        return AnalysisResult(executive_summary="Nothing was sent.", key_findings=[])


def print_plan(dataset: dict) -> None:
    calls = characters = 0
    for case in dataset["cases"]:
        counter = Counter()
        DocumentAnalysisService(counter).analyze_document(document_text(case))
        calls += len(counter.characters)
        characters += sum(counter.characters)
        print(f"{case['id']:24} {len(counter.characters)} call(s)")
    limit = get_settings().analysis_max_output_tokens
    print(
        f"\n{calls} paid calls with {get_settings().openai_model}, about {characters // 4} input "
        f"tokens (4 characters each) and at most {calls * limit} output tokens.\n"
        "Nothing was sent. Add --spend-money to run them."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spend-money", action="store_true", help="confirm paid provider calls")
    parser.add_argument("--output", type=Path, help="write the full report as JSON")
    args = parser.parse_args()
    configure_logging("WARNING")
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    if not args.spend_money:
        print_plan(dataset)
        return 0

    from app.ai.providers.openai_provider import OpenAIAnalysisProvider

    report = evaluate(dataset, OpenAIAnalysisProvider)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    for case in report["cases"]:
        print(f"{case['id']:24} {case['error'] or case['forbidden_claims'] or 'ok'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
