"""The scorer itself. A fake provider stands in, so these are not quality results."""

import json

import pytest

from app.ai.providers.base import AnalysisProvider, ProviderTimeoutError
from app.ai.schemas.analysis import AnalysisResult
from app.ai.services.chunking import chunk_document
from evaluation import analysis
from evaluation.analysis import DATASET, _found, document_text, evaluate

DATA = json.loads(DATASET.read_text(encoding="utf-8"))
CASE = {
    "id": "c", "category": "t", "paragraphs": ["The council approved $500 for trees."],
    "expected": {"summary": [["trees"]], "findings": [["approved $500"]], "figures": [["500"]],
                 "entities": [["council"], ["Mayor"]], "topics": [["park", "tree"]]},
    "forbidden": ["resigned"],
}


class Scripted(AnalysisProvider):
    provider_name = "scripted"
    model_name = "scripted"

    def __init__(self, summary="Trees funded.", error=None):
        self.summary, self.error = summary, error

    def analyze(self, request):
        if self.error:
            raise self.error
        finding = {"title": "Funds", "description": "Money for trees.",
                   "supporting_evidence": "council approved $500"}
        return AnalysisResult.model_validate({
            "executive_summary": self.summary,
            "key_findings": [finding, finding | {"supporting_evidence": "an invented quotation"}],
            "entities": [{"name": "council", "entity_type": "org"}],
            "important_dates_and_figures": [], "topics": ["trees"],
        })


def run(reviewer="A Person", **provider):
    data = {"ground_truth_reviewed_by": reviewer, "cases": [CASE]}
    return evaluate(data, lambda: Scripted(**provider))


def test_scores_are_shares_of_expected_items():
    metrics = run()["metrics"]
    assert metrics["summary_recall"] == metrics["finding_recall"] == metrics["topic_recall"] == 1
    assert metrics["entity_recall"] == 0.5
    assert metrics["figure_recall"] == 0
    assert metrics["quote_accuracy"] == 0.5  # scored before the engine drops the bad quote


def test_forbidden_claim_and_provider_failure_are_reported():
    assert run(summary="The mayor resigned.")["metrics"]["forbidden_claims"] == 1
    failed = run(error=ProviderTimeoutError("slow"))
    assert failed["metrics"]["completed"] == 0 and failed["metrics"]["finding_recall"] == 0
    assert failed["passed"] is False


def test_unreviewed_dataset_never_passes():
    assert "the dataset has not been reviewed by a person" in run(reviewer=None)["failures"]


@pytest.mark.parametrize(
    ("option", "text", "found"),
    [("14", "14 branches", True), ("14", "in 2014", False), ("14", "1,400 or 14.5", False),
     ("21", "Rs. 21,50,000", False), ("21", "aged 21.", True), ("tree", "Trees", True)],
)
def test_numbers_match_whole_numbers_only(option, text, found):
    assert _found(option, text) is found


def test_plan_spends_nothing_and_the_run_never_touches_the_database(monkeypatch, capsys, caplog):
    def forbidden(*_a, **_k):
        raise AssertionError("must not be used")

    monkeypatch.setattr("app.database.get_engine", forbidden)
    monkeypatch.setattr("app.storage.local.LocalStorage.__init__", forbidden)
    monkeypatch.setattr(
        "app.ai.providers.openai_provider.OpenAIAnalysisProvider._get_client", forbidden
    )
    monkeypatch.setattr("sys.argv", ["evaluation"])
    monkeypatch.setattr(analysis, "configure_logging", lambda _level: None)  # keep caplog
    assert analysis.main() == 0
    assert "Nothing was sent" in capsys.readouterr().out

    caplog.set_level("DEBUG")
    run()
    failed = run(error=RuntimeError("quoted document text"))
    assert "quoted document text" not in str(failed)
    assert "council approved" not in caplog.text and "$500" not in caplog.text


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["id"])
def test_expected_values_are_in_the_bundled_documents(case):
    text = " ".join(document_text(case).split()).casefold()
    for field in ("findings", "figures", "entities"):
        for options in case["expected"][field]:
            assert any(" ".join(o.split()).casefold() in text for o in options), options


def test_long_report_needs_several_chunks():
    case = next(c for c in DATA["cases"] if c["id"] == "long-report")
    chunks = chunk_document(document_text(case), chunk_size=4000, chunk_overlap=400, max_chunks=40)
    assert len(chunks) >= 3
