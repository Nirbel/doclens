"""Measure retrieval and answers against a JSON file of questions.

Input  (cases file):  {"name": "...", "mode": "retrieval" | "full", "cases": [
                        {"id": "q1", "question": "...", "language": "en" | "he",
                         "expect": {"answerable": true, "doc": "manual.pdf", "pages": [3, 4]}}]}
Output (report file): the same cases with their results, plus metrics per language.

`run_eval` is shared by the CLI (`scripts/run_eval.py`) and `POST /eval/run`. It yields
progress events and finishes with the report.

Retrieval mode never calls the chat model. Besides hit@k and MRR it reports the dense scores
of answerable and unanswerable questions, which is the data needed to pick the abstain
floor. Abstain precision and recall are only reported once a floor is configured; until then
they are null, not zero.
"""

import statistics
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.answer import AnswerEngine
from app.config import Settings
from app.models import ChatRequest, Scope
from app.retrieve import Retriever

ABLATION = {
    "dense": ("dense",),
    "dense+words": ("dense", "words"),
    "dense+grams": ("dense", "grams"),
    "all": ("dense", "words", "grams"),
}


class Expect(BaseModel):
    answerable: bool
    doc: str | None = None  # file name as uploaded
    pages: list[int] = Field(default_factory=list)


class Case(BaseModel):
    id: str
    question: str
    language: Literal["en", "he"]
    expect: Expect


class CasesFile(BaseModel):
    name: str
    mode: Literal["retrieval", "full"] = "retrieval"
    cases: list[Case] = Field(min_length=1, max_length=200)


class CaseResult(BaseModel):
    id: str
    language: str
    answerable: bool
    rank: int | None = None  # retrieval: where the first expected page ranked
    dense_top: float | None = None
    abstained: bool | None = None  # full: did the system decline to answer
    cited_correctly: bool | None = None  # full: some verified claim is on an expected page
    errored: bool = False  # full: a provider failed, so this case says nothing about the system


def _is_expected(case: Case, doc_name: str, page: int) -> bool:
    return doc_name == case.expect.doc and (not case.expect.pages or page in case.expect.pages)


async def _retrieval_case(
    case: Case, retriever: Retriever, workspace_id: str, legs: tuple[str, ...]
) -> CaseResult:
    scope = Scope(workspace_id=workspace_id)  # the whole library: finding the right doc is the test
    retrieval = await retriever.search([case.question], scope, legs=legs)
    rank = next(
        (
            i
            for i, hit in enumerate(retrieval.result.hits, start=1)
            if _is_expected(case, hit.chunk.doc_name, hit.chunk.page)
        ),
        None,
    )
    gate = retrieval.gate.status
    return CaseResult(
        id=case.id,
        language=case.language,
        answerable=case.expect.answerable,
        rank=rank if case.expect.answerable else None,
        dense_top=retrieval.gate.score,
        abstained=None if gate == "off" else gate in ("below_floor", "no_results"),
    )


async def _full_case(case: Case, engine: AnswerEngine, workspace_id: str) -> CaseResult:
    request = ChatRequest(message_id=f"eval-{case.id}-00", question=case.question)
    events = [event async for event in engine.run(request, Scope(workspace_id=workspace_id))]
    claims = [data for name, data in events if name == "claim"]
    if any(name == "error" for name, _ in events):
        # A rate-limited provider is not the system declining to answer; keep it out of the metrics.
        return CaseResult(
            id=case.id, language=case.language, answerable=case.expect.answerable, errored=True
        )
    return CaseResult(
        id=case.id,
        language=case.language,
        answerable=case.expect.answerable,
        abstained=not claims,
        cited_correctly=any(_is_expected(case, c["doc_name"], c["page"]) for c in claims)
        if case.expect.answerable
        else None,
    )


def _rate(values: list[bool]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def summarize(results: list[CaseResult], top_k: int, mode: str) -> dict[str, Any]:
    errors = sum(r.errored for r in results)
    results = [r for r in results if not r.errored]
    answerable = [r for r in results if r.answerable]
    unanswerable = [r for r in results if not r.answerable]
    metrics: dict[str, Any] = {
        "errors": errors,
        "cases": len(results),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
    }
    if mode == "retrieval":
        metrics[f"hit@{top_k}"] = _rate([r.rank is not None for r in answerable])
        ranks = [1 / r.rank if r.rank else 0.0 for r in answerable]
        metrics["mrr"] = round(statistics.mean(ranks), 3) if ranks else None
        # What an abstain floor would have to separate. Data for choosing one, never a threshold.
        scores = [r.dense_top for r in answerable if r.dense_top is not None]
        metrics["dense_top_answerable_min"] = min(scores, default=None)
        scores = [r.dense_top for r in unanswerable if r.dense_top is not None]
        metrics["dense_top_unanswerable_max"] = max(scores, default=None)
    else:
        cited = [bool(r.cited_correctly) for r in answerable]
        metrics["citation_correct"] = _rate(cited)
    # abstained is None while the gate is off, so these stay null until a floor is configured.
    judged = [r for r in results if r.abstained is not None]
    metrics["abstain_recall"] = _rate([bool(r.abstained) for r in judged if not r.answerable])
    metrics["abstain_precision"] = _rate([not r.answerable for r in judged if r.abstained])
    return metrics


async def run_eval(
    spec: CasesFile,
    retriever: Retriever,
    engine: AnswerEngine,
    settings: Settings,
    workspace_id: str,
) -> AsyncIterator[dict[str, Any]]:
    results: list[CaseResult] = []
    for number, case in enumerate(spec.cases, start=1):
        if spec.mode == "retrieval":
            result = await _retrieval_case(case, retriever, workspace_id, settings.hybrid_legs)
        else:
            result = await _full_case(case, engine, workspace_id)
        results.append(result)
        yield {
            "type": "case",
            "done": number,
            "total": len(spec.cases),
            "result": result.model_dump(),
        }

    report: dict[str, Any] = {
        "name": spec.name,
        "mode": spec.mode,
        "metrics": summarize(results, settings.top_k, spec.mode),
        "by_language": {
            lang: summarize([r for r in results if r.language == lang], settings.top_k, spec.mode)
            for lang in sorted({r.language for r in results})
        },
        "cases": [r.model_dump() for r in results],
    }
    if spec.mode == "retrieval":
        report["ablation"] = await _ablation(spec, retriever, workspace_id, settings)
    yield {"type": "report", "report": report}


async def _ablation(
    spec: CasesFile, retriever: Retriever, workspace_id: str, settings: Settings
) -> dict[str, dict[str, Any]]:
    """The same questions with each combination of legs: shows what each leg adds, per language."""
    table: dict[str, dict[str, Any]] = {}
    for label, legs in ABLATION.items():
        results = [await _retrieval_case(c, retriever, workspace_id, legs) for c in spec.cases]
        table[label] = {
            lang: summarize([r for r in results if r.language == lang], settings.top_k, "retrieval")
            for lang in sorted({r.language for r in results})
        }
    return table
