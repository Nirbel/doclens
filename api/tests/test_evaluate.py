"""Eval metrics are computed as documented, and unmeasured numbers stay null."""

import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from app.evaluate import CaseResult, CasesFile, summarize
from app.ingest import extract_document
from app.routes import MAX_EVAL_CASES, OWNER_WORKSPACE
from app.vision import find_picture_pages
from scripts.run_eval import parse_args
from tests.api_helpers import Api, draft, parse_sse

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "eval" / "cases.example.json"
SAMPLE = ROOT / "web" / "public" / "samples" / "dc20-compressor-manual.pdf"


def _result(id: str, answerable: bool = True, **kw: object) -> CaseResult:
    return CaseResult(id=id, language="en", answerable=answerable, **kw)  # type: ignore[arg-type]


def test_the_shipped_example_questions_match_the_sample_pdf() -> None:
    spec = CasesFile.model_validate_json(EXAMPLE.read_text(encoding="utf-8"))
    assert {c.language for c in spec.cases} == {"en", "he"}
    assert len(spec.cases) <= MAX_EVAL_CASES  # so the /eval page can run it
    assert any(not c.expect.answerable for c in spec.cases)
    pages = {page.page for page in extract_document(str(SAMPLE), 50) if page.text.strip()}
    for case in spec.cases:
        if case.expect.answerable:
            assert case.expect.doc == SAMPLE.name, case.id
            assert case.expect.pages and set(case.expect.pages) <= pages, case.id
    assert find_picture_pages(str(SAMPLE)) == [4, 9]  # some answers are only in a drawing


def test_retrieval_metrics_from_known_ranks() -> None:
    results = [_result("a", rank=1), _result("b", rank=3), _result("c", rank=None)]
    metrics = summarize(results, top_k=8, mode="retrieval")
    assert metrics["hit@8"] == pytest.approx(0.667, abs=0.001)
    assert metrics["mrr"] == pytest.approx((1 + 1 / 3 + 0) / 3, abs=0.001)


def test_abstain_metrics_stay_null_while_the_gate_is_off() -> None:
    results = [_result("a", rank=1, dense_top=0.8), _result("b", False, dense_top=0.3)]
    metrics = summarize(results, top_k=8, mode="retrieval")
    assert metrics["abstain_recall"] is None and metrics["abstain_precision"] is None
    # What a floor would have to separate is reported as data instead.
    assert metrics["dense_top_answerable_min"] == 0.8
    assert metrics["dense_top_unanswerable_max"] == 0.3


def test_abstain_precision_and_recall_once_decisions_exist() -> None:
    results = [
        _result("ok", abstained=False),
        _result("wrongly-declined", abstained=True),
        _result("correctly-declined", False, abstained=True),
        _result("wrongly-answered", False, abstained=False),
    ]
    metrics = summarize(results, top_k=8, mode="retrieval")
    assert metrics["abstain_recall"] == 0.5  # 1 of 2 unanswerable questions was declined
    assert metrics["abstain_precision"] == 0.5  # 1 of 2 declines was right


async def test_full_mode_scores_citations_and_abstains(
    make_api: Callable[..., Api],
) -> None:
    api, ws = make_api(), uuid.uuid4().hex
    await api.upload_ready(ws)
    api.llm_replies = [draft(), {"answerable": False, "claims": []}]
    cases = {
        "name": "full",
        "mode": "full",
        "cases": [
            {"id": "a", "question": "how often is the air filter inspected", "language": "en",
             "expect": {"answerable": True, "doc": "manual.pdf", "pages": [1]}},
            {"id": "b", "question": "zebra migration", "language": "en",
             "expect": {"answerable": False}},
        ],
    }  # fmt: skip
    response = await api.client.post("/eval/run", json=cases, headers={"X-Workspace": ws})
    metrics = parse_sse(response.text)[-1][1]["report"]["metrics"]
    assert metrics["citation_correct"] == 1.0
    assert metrics["abstain_recall"] == 1.0 and metrics["abstain_precision"] == 1.0
    assert "hit@8" not in metrics  # retrieval ranks are not measured in full mode


async def test_provider_failures_are_counted_apart_and_never_as_abstains(
    make_api: Callable[..., Api],
) -> None:
    api, ws = make_api(), uuid.uuid4().hex
    await api.upload_ready(ws)
    api.llm_replies = [draft(), httpx.Response(500)]
    question = "how often is the air filter inspected"
    expect = {"answerable": False}
    cases = {
        "name": "outage",
        "mode": "full",
        "cases": [
            {"id": "a", "question": question, "language": "en",
             "expect": {"answerable": True, "doc": "manual.pdf", "pages": [1]}},
            {"id": "b", "question": "zebra migration", "language": "en", "expect": expect},
        ],
    }  # fmt: skip
    response = await api.client.post("/eval/run", json=cases, headers={"X-Workspace": ws})
    report = parse_sse(response.text)[-1][1]["report"]
    assert report["metrics"]["errors"] == 1 and report["metrics"]["cases"] == 1
    assert report["metrics"]["abstain_recall"] is None  # the failed case did not count as a decline
    assert [c["errored"] for c in report["cases"]] == [False, True]


def test_the_command_line_eval_searches_the_library_the_web_app_uploads_to() -> None:
    assert parse_args(["cases.json"]).workspace == OWNER_WORKSPACE
