"""Measure question answering on a labelled set.

    python -m evaluation.answers                  # retrieval only: free, no AI
    python -m evaluation.answers --spend-money    # also answers with the real model

Starts a throwaway PostgreSQL cluster, so it never opens the CivicLens database.
Exit code 0 only if every threshold is met and a person reviewed the questions.
See docs/EVALUATION.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))

from pg_cluster import temporary_cluster  # noqa: E402

from app.ai.providers.base import AnalysisProvider  # noqa: E402
from evaluation.analysis import _found  # noqa: E402

THRESHOLDS = {
    "sources_retrieved": 0.85,
    "facts_found": 0.85,
    "cited_right_document": 0.95,
    "refused_when_unanswerable": 0.90,
}


def load(session, documents: dict[str, str]) -> tuple[int, dict[int, str]]:
    """Store and index the documents for one user."""
    from app.auth.users import create_user
    from app.models import Document
    from app.services.indexing import index_document

    owner = create_user(session, email="eval@example.test", password="x" * 16, actor="eval").id
    names = {}
    for name, text in documents.items():
        now = datetime.now()
        document = Document(filename=name, source_url="upload", ingested_at=now, raw_text=text,
                            status="ready", storage_key=name, byte_size=1, content_hash=name,
                            updated_at=now, owner_id=owner)
        session.add(document)
        session.flush()
        index_document(session, document)
        names[document.id] = name
    session.commit()
    return owner, names


def evaluate(
    session, dataset: dict, documents: dict[str, str],
    make_provider: Callable[[], AnalysisProvider] | None,
) -> dict:
    from app.core.config import get_settings
    from app.services.questions import answer_next, ask_question
    from app.services.search import passages_for_question

    owner, names = load(session, documents)
    rows, tokens = [], [0, 0]
    wanted = retrieved = facts = found = citations = right = 0
    refused = unanswerable = 0
    for case in dataset["cases"]:
        passages = passages_for_question(
            session, case["question"], owner_id=owner, limit=get_settings().question_max_passages
        )
        sources = {names[p.document_id] for p in passages}
        wanted += len(case["sources"])
        retrieved += len(sources & set(case["sources"]))
        row = {"question": case["question"],
               "missed_sources": sorted(set(case["sources"]) - sources)}
        rows.append(row)
        if make_provider is None:
            continue
        provider = make_provider()
        question = ask_question(session, case["question"], owner_id=owner)
        answer_next(session, provider)
        session.refresh(question)
        tokens[0] += provider.input_tokens
        tokens[1] += provider.output_tokens
        statements = (question.answer or {}).get("statements", [])
        text = "\n".join(s["text"] for s in statements)
        row |= {"status": question.status, "error": question.error_message,
                "answer": question.answer}
        facts += len(case["expected"])
        found += sum(any(_found(o, text) for o in options) for options in case["expected"])
        if case["sources"]:
            cited = [c["filename"] for s in statements for c in s["citations"]]
            citations += len(cited)
            right += sum(name in case["sources"] for name in cited)
        else:
            unanswerable += 1
            refused += question.status == "insufficient"

    def share(part: int, whole: int) -> float | None:
        return round(part / whole, 3) if whole else None

    metrics = {"sources_retrieved": share(retrieved, wanted)}
    if make_provider is not None:
        metrics |= {
            "facts_found": share(found, facts),
            "cited_right_document": share(right, citations),
            "refused_when_unanswerable": share(refused, unanswerable),
        }
    failures = [
        f"{name} is {value}, needs {THRESHOLDS[name]}"
        for name, value in metrics.items()
        if value is None or value < THRESHOLDS[name]
    ]
    if make_provider is None:
        failures.append("answers were not measured")
    if not dataset["ground_truth_reviewed_by"]:
        failures.append("the questions have not been reviewed by a person")
    return {"passed": not failures, "failures": failures, "metrics": metrics,
            "input_tokens": tokens[0], "output_tokens": tokens[1], "cases": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spend-money", action="store_true", help="confirm paid provider calls")
    parser.add_argument("--output", type=Path, help="write the full report as JSON")
    parser.add_argument("--pg-bin", type=Path, default=r"C:\Program Files\PostgreSQL\17\bin")
    args = parser.parse_args()
    folder = Path(__file__).parent
    dataset = json.loads((folder / "answer_cases.json").read_text(encoding="utf-8"))
    documents = json.loads((folder / "search_cases.json").read_text(encoding="utf-8"))["documents"]

    with temporary_cluster(args.pg_bin, 55434) as url:
        os.environ["DATABASE_URL"] = url  # before any setting is read
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from app.ai.providers.openai_provider import OpenAIAnalysisProvider
        from app.core.logging import configure_logging

        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "alembic"))
        command.upgrade(config, "head")
        configure_logging("WARNING")
        engine = create_engine(url)
        with Session(engine) as session:
            report = evaluate(
                session, dataset, documents, OpenAIAnalysisProvider if args.spend_money else None
            )
        engine.dispose()
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    for row in report["cases"]:
        print(f"{row.get('status', '-'):13}{row['question']}"
              + (f"  [not retrieved: {', '.join(row['missed_sources'])}]" if row["missed_sources"] else ""))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
