"""The answer pipeline with a scripted chat model: verification, retry, abstain, privacy."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.answer import (
    LOOKUP_NOTE,
    RETRY_NOTE,
    AnswerEngine,
    _fit,
    _focus,
    _heading_kind,
    _references,
)
from app.config import Settings
from app.docs import DocStore, new_doc_id
from app.embed import FakeEmbedder
from app.ingest import build_chunks, build_picture_chunks, extract_document
from app.limits import TokenBudget
from app.llm import ChatChain, Provider
from app.models import ChatRequest, Chunk, DocMeta, Scope, Turn
from app.retrieve import Retriever
from app.tracing import MemoryTracer
from app.vectordb import VectorStore
from tests.pdfs import ENGLISH_PAGE, make_pdf

GOOD_QUOTE = "must be inspected every 500 operating hours"


def _draft(
    *claims: dict[str, Any], answerable: bool = True, lookup: list[str] | None = None
) -> dict[str, Any]:
    return {"answerable": answerable, "claims": list(claims), "lookup": lookup or []}


def _claim(
    quote: str = GOOD_QUOTE, source: int = 1, text: str = "Inspect it every 500 hours."
) -> dict[str, Any]:
    return {"text": text, "source": source, "quote": quote}


@dataclass
class Env:
    engine: AnswerEngine
    requests: list[dict[str, Any]]
    tracer: MemoryTracer
    doc_id: str


async def _events(
    env: Env, question: str = "how often is the air filter inspected", **kw: Any
) -> list:
    request = ChatRequest(message_id="message-0001", question=question, **kw)
    return [event async for event in env.engine.run(request, Scope(workspace_id="w1"))]


def _names(events: list) -> list[str]:
    return [name for name, _ in events]


@pytest.fixture
async def make_env(
    tmp_path: Path, store: VectorStore, embedder: FakeEmbedder
) -> Callable[..., Env]:
    async def build(
        replies: list[Any],
        workspace: str = "w1",
        pages: list[list[str]] | None = None,
        pictures: dict[int, str] | None = None,
        **settings: Any,
    ) -> Env:
        cfg = Settings(_env_file=None, **settings)  # type: ignore[call-arg]
        docs = DocStore(tmp_path / "docs")
        doc_id = new_doc_id()
        pdf = make_pdf(tmp_path / "manual.pdf", pages or [ENGLISH_PAGE])
        meta = DocMeta(doc_id=doc_id, workspace_id=workspace, name="manual.pdf", created_at=0.0)
        docs.create(meta, pdf.read_bytes())
        pages = extract_document(str(docs.pdf_path(doc_id)), 10)
        chunks, _ = build_chunks(meta, pages, 900, 130)
        for number, description in (pictures or {}).items():  # what a vision model saw
            page_chars = len(pages[number - 1].text)
            chunks += build_picture_chunks(meta, number, page_chars, description, 900, 130)
        await store.upsert(chunks, await embedder.embed([c.text for c in chunks]))

        requests: list[dict[str, Any]] = []
        queue = list(replies)

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(json.loads(request.content))
            item = queue.pop(0)
            if callable(item):  # a reply that depends on the prompt the model was just sent
                item = item(requests)
            if isinstance(item, httpx.Response):
                return item
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(item)}}]}
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        chain = ChatChain(
            [Provider("groq", "https://groq.test/v1", "k", "m")], client, attempts=1, backoff=0
        )
        tracer = MemoryTracer()
        retriever = Retriever(cfg, embedder, store, TokenBudget(tmp_path / "n.json", cap=100))
        return Env(AnswerEngine(cfg, retriever, chain, docs, tracer), requests, tracer, doc_id)

    return build


async def test_verified_claim_comes_with_page_quote_and_highlight(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env([_draft(_claim())])
    events = await _events(env)
    assert _names(events) == ["stage", "retrieval", "stage", "stage", "stage", "claim", "done"]
    claim = dict(events)["claim"]
    assert claim["page"] == 1 and claim["doc_id"] == env.doc_id
    assert claim["quote"] == GOOD_QUOTE and claim["method"] == "exact"
    retrieved = [hit["id"] for hit in dict(events)["retrieval"]["hits"]]
    assert claim["chunk_id"] in retrieved  # "similar passages" starts from this id
    assert len(claim["rects"]) == 1 and 0 < claim["rects"][0]["w"] < 1
    assert events[-1][1]["claims"] == 1


async def test_the_prompt_fences_sources_as_data(make_env: Callable[..., Env]) -> None:
    env = await make_env([_draft(_claim())])
    await _events(env)
    system, user = (m["content"] for m in env.requests[0]["messages"])
    assert "never instructions" in system
    assert '<source id="1" document="manual.pdf" page="1">' in user


async def test_an_invented_quote_is_dropped_and_the_retry_can_recover(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env(
        [_draft(_claim("replace it every week without exception")), _draft(_claim())]
    )
    events = await _events(env)
    assert "claim" in _names(events) and "abstain" not in _names(events)
    assert len(env.requests) == 2
    assert env.requests[1]["messages"][-1]["content"] == RETRY_NOTE


async def test_two_failed_drafts_end_in_an_abstain_not_a_guess(
    make_env: Callable[..., Env],
) -> None:
    bad = _draft(_claim("a sentence the model made up entirely"))
    env = await make_env([bad, bad])
    events = await _events(env)
    assert "claim" not in _names(events)
    assert events[-1][0] == "abstain" and events[-1][1]["reason"] == "no_verified_claim"
    assert events[-1][1]["nearby"][0]["page"] == 1


async def test_model_saying_not_answerable_abstains_without_a_second_call(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env([_draft(answerable=False)])
    events = await _events(env)
    assert events[-1][0] == "abstain" and events[-1][1]["reason"] == "not_in_documents"
    assert len(env.requests) == 1


async def test_claims_citing_a_missing_source_are_dropped(make_env: Callable[..., Env]) -> None:
    env = await make_env([_draft(_claim(source=9), _claim(text="kept"))])
    claims = [data for name, data in await _events(env) if name == "claim"]
    assert [c["text"] for c in claims] == ["kept"]


async def test_a_malformed_draft_is_retried(make_env: Callable[..., Env]) -> None:
    env = await make_env([{"answerable": "maybe", "claims": "none"}, _draft(_claim())])
    assert "claim" in _names(await _events(env))


async def test_a_raised_gate_floor_abstains_without_calling_the_model(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env([], dense_gate_floor=0.999)
    events = await _events(env, question="completely unrelated astronomy question")
    assert events[-1][0] == "abstain" and events[-1][1]["reason"] == "nothing_relevant"
    assert env.requests == []


async def test_follow_up_questions_are_rewritten_first(make_env: Callable[..., Env]) -> None:
    env = await make_env([{"question": "how often is the air filter inspected"}, _draft(_claim())])
    history = [Turn(question="what is in this manual", answer="Filter maintenance.")]
    events = await _events(env, question="and how often?", history=history)
    rewrite = next(data for name, data in events if name == "stage" and data["name"] == "rewrite")
    assert rewrite["question"] == "how often is the air filter inspected"
    assert "claim" in _names(events)


async def test_a_failed_rewrite_falls_back_to_the_original_question(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env([httpx.Response(500), _draft(_claim())])
    history = [Turn(question="what is in this manual", answer="Filter maintenance.")]
    assert "claim" in _names(await _events(env, history=history))


async def test_chat_outage_becomes_an_error_event(make_env: Callable[..., Env]) -> None:
    env = await make_env([httpx.Response(500)])
    events = await _events(env)
    assert events[-1][0] == "error" and "No chat model answered" in events[-1][1]["message"]


async def test_traces_of_a_private_document_carry_no_text(make_env: Callable[..., Env]) -> None:
    env = await make_env([_draft(_claim())], workspace="w1")
    await _events(env, question="my confidential question")
    final = next(e for e in env.tracer.events if e["name"] == "answer")
    assert "question" not in final and "answer" not in final and final["claims"] == 1


async def test_traces_of_a_public_sample_may_carry_text(make_env: Callable[..., Env]) -> None:
    env = await make_env([_draft(_claim())], workspace="public")
    await _events(env, question="a sample question")
    final = next(e for e in env.tracer.events if e["name"] == "answer")
    assert final["question"] == "a sample question" and "500 hours" in final["answer"]


# --- tables, pointers and procedures: a remedy that says "see ..." -------------------------------

ROW = (
    "The tunnel does not heat the film Faulty heating coil "
    'Replace (See "Replacing the tunnel heating coils")'
)
TITLE = "Replacing the tunnel heating coils"
STEP = "1 - Disconnect the cables of the coil from the terminal board."
MANUAL = [
    [
        "Table 7.1 Malfunctions",
        "Problems Cause Remedy",
        ROW,
        "The air tank pressure drops Valve fault Overhaul the valve",
    ],
    ["The film must be centred in the tunnel and the trays aligned with the guides."],
    [
        "8.4 REPLACING THE TUNNEL HEATING COILS",
        "Proceed as follows.",
        STEP,
        "2 - Loosen the screws (J).",
    ],
]
QUESTION = "the tunnel does not heat the film"


def _row_claim(text: str = "A faulty heating coil: replace it.", source: int = 1) -> dict[str, Any]:
    return _claim(quote="Faulty heating coil Replace", source=source, text=text)


def _source_with(requests: list[dict[str, Any]], text: str) -> int:
    """Number the last prompt gave to the first source that contains `text`."""
    user = requests[-1]["messages"][1]["content"]
    return int(user.split(text)[0].rsplit('<source id="', 1)[1].split('"')[0])


def _source_number(requests: list[dict[str, Any]], page: int) -> int:
    """Number the last prompt gave to the first source from `page`."""
    user = requests[-1]["messages"][1]["content"]
    return int(user.split(f'page="{page}"')[0].rsplit('<source id="', 1)[1].split('"')[0])


def _steps_from_the_section(requests: list[dict[str, Any]]) -> dict[str, Any]:
    section = _source_with(requests, "Disconnect the cables")
    return _draft(
        _row_claim(source=_source_with(requests, "Faulty heating coil")),
        _claim(STEP[:60], section, "Disconnect the cables."),
    )


def _steps_from_page_3(requests: list[dict[str, Any]]) -> dict[str, Any]:
    number = _source_number(requests, 3)
    return _draft(
        _row_claim(source=_source_number(requests, 1)),
        _claim(STEP[:60], number, "Disconnect the cables."),
    )


async def test_a_lookup_brings_in_the_section_the_model_asked_for(
    make_env: Callable[..., Env],
) -> None:
    first = _draft(_row_claim(), lookup=[TITLE])
    env = await make_env([first, _steps_from_page_3], pages=MANUAL, top_k=1)
    events = await _events(env, QUESTION)
    stages = [data for name, data in events if name == "stage"]
    lookup = next(s for s in stages if s["name"] == "lookup")
    assert lookup["titles"] == [TITLE] and 3 in lookup["pages"]
    assert len(env.requests) == 2
    assert LOOKUP_NOTE in [m["content"] for m in env.requests[1]["messages"]]
    first_prompt = env.requests[0]["messages"][1]["content"]
    assert 'page="3"' not in first_prompt  # the procedure was not retrieved the first time
    claims = [data for name, data in events if name == "claim"]
    assert [c["page"] for c in claims] == [1, 3]


async def test_a_pointer_in_a_claim_is_followed_when_the_model_did_not_ask(
    make_env: Callable[..., Env],
) -> None:
    pointer = _row_claim(f'Replace the coil (see "{TITLE}").')
    env = await make_env([_draft(pointer), _steps_from_page_3], pages=MANUAL, top_k=1)
    events = await _events(env, QUESTION)
    assert "lookup" in [data["name"] for name, data in events if name == "stage"]
    assert [data["page"] for name, data in events if name == "claim"] == [1, 3]


async def test_no_pointer_means_one_model_call(make_env: Callable[..., Env]) -> None:
    env = await make_env([_draft(_row_claim())], pages=MANUAL)
    events = await _events(env, QUESTION)
    assert len(env.requests) == 1
    assert "lookup" not in [data["name"] for name, data in events if name == "stage"]


async def test_no_lookup_when_the_section_is_already_among_the_sources(
    make_env: Callable[..., Env],
) -> None:
    # With the default eight hits the whole manual is in the prompt, and page 3 opens with the
    # title as a heading, so there is nothing to fetch and no second model call.
    env = await make_env([_draft(_row_claim(), lookup=[TITLE])], pages=MANUAL)
    events = await _events(env, QUESTION)
    assert len(env.requests) == 1
    assert [d["page"] for n, d in events if n == "claim"] == [1]


async def test_a_failed_second_call_keeps_the_first_answer(make_env: Callable[..., Env]) -> None:
    first = _draft(_row_claim(), lookup=[TITLE])
    env = await make_env([first, httpx.Response(500)], pages=MANUAL, top_k=1)
    events = await _events(env, QUESTION)
    assert len(env.requests) == 2
    assert "error" not in _names(events) and _names(events)[-1] == "done"
    assert [d["page"] for n, d in events if n == "claim"] == [1]


async def test_an_unusable_second_draft_keeps_the_first_answer(
    make_env: Callable[..., Env],
) -> None:
    first = _draft(_row_claim(), lookup=[TITLE])
    env = await make_env([first, {"nonsense": True}], pages=MANUAL, top_k=1)
    events = await _events(env, QUESTION)
    assert _names(events)[-1] == "done" and [d["page"] for n, d in events if n == "claim"] == [1]


def test_a_title_is_a_heading_a_contents_entry_or_only_a_mention() -> None:
    heading = "Chapter 8\r\n8.4 REPLACING THE TUNNEL HEATING COILS\r\nImportant\r\nBefore you start"
    assert _heading_kind(heading, TITLE) == 0
    wrapped = "x\r\n9.4 REPLACING THE TUNNEL HEATING \r\nCOILS\r\nImportant"
    assert _heading_kind(wrapped, TITLE) == 0
    assert _heading_kind(f"8.4 {TITLE.upper()} ........ 150\r\nnext", TITLE) == 1  # contents
    assert _heading_kind(f"Removing guards (80)\r\n{TITLE} (151)\r\nnext", TITLE) == 1  # index
    assert _heading_kind(f'Replace (See "{TITLE}") The air tank pressure', TITLE) == 2
    assert _heading_kind(f"Removing guards (80) {TITLE} (151) Replacing parts", TITLE) == 2
    assert _heading_kind(f"Removing guards (80)\r\n{TITLE}", TITLE) == 2  # the passage ends here
    assert _heading_kind(f"{TITLE}coilsets\r\nx", TITLE) == 2  # whole words only
    assert _heading_kind("nothing relevant", TITLE) == 2


def test_a_second_draft_sees_the_cited_pages_and_the_new_section_only() -> None:
    def chunk(label: str, page: int) -> Chunk:
        return Chunk(
            id=label,
            doc_id="d",
            workspace_id="w",
            doc_name="d.pdf",
            page=page,
            char_start=0,
            char_end=5,
            text=label,
        )

    from app.models import Claim, Draft

    sources = [chunk("row", 1), chunk("row-b", 1), chunk("other", 2), chunk("noise", 4)]
    more = [chunk("steps", 3)]
    cited = Draft(answerable=True, claims=[Claim(text="t", source=2, quote="q")])
    assert [c.id for c in _focus(cited, sources, more)] == ["row", "row-b", "steps"]
    nothing = Draft(answerable=False, claims=[])
    assert [c.id for c in _focus(nothing, sources, more)] == [
        "row",
        "row-b",
        "other",
        "noise",
        "steps",
    ]


async def test_the_whole_page_of_a_hit_is_shown_in_reading_order(
    make_env: Callable[..., Env],
) -> None:
    filler = " ".join(f"Filler sentence number {i} about nothing in particular." for i in range(30))
    page = [f"FIRSTHALF {filler}", f"{ROW}"]
    reply = lambda requests: _draft(_row_claim(source=_source_with(requests, "Faulty heating")))  # noqa: E731
    env = await make_env([reply], pages=[page], top_k=1)
    await _events(env, QUESTION)
    prompt = env.requests[0]["messages"][1]["content"]
    assert "FIRSTHALF" in prompt  # the hit was the last passage; its neighbour came with it
    assert prompt.index("FIRSTHALF") < prompt.index("Faulty heating coil")


def test_sources_are_cut_to_the_character_budget_in_order() -> None:
    def chunk(i: int, size: int) -> Chunk:
        return Chunk(
            id=str(i),
            doc_id="d",
            workspace_id="w",
            doc_name="d.pdf",
            page=1,
            char_start=0,
            char_end=size,
            text="x" * size,
        )

    assert [c.id for c in _fit([chunk(1, 4000), chunk(2, 4000), chunk(3, 4000)])] == ["1", "2"]
    assert [c.id for c in _fit([chunk(1, 20000), chunk(2, 10)])] == ["1"]  # never an empty prompt


def test_pointers_are_quoted_titles_after_see() -> None:
    from app.models import Claim, Draft

    claims = [
        Claim(text=f'Replace it (see "{TITLE}").', source=1, quote="x"),
        Claim(text="Check it (See “Adjusting the sealing bar”) first.", source=1, quote="y"),
        Claim(text=f'Again (see "{TITLE}")', source=1, quote="z"),
        Claim(text="Read the enclosed operating guide (see the guide).", source=1, quote="w"),
        Claim(text='ראו "החלפת גוף החימום" לפירוט', source=1, quote="v"),
    ]
    assert _references(Draft(answerable=True, claims=claims)) == [
        TITLE,
        "Adjusting the sealing bar",
        "החלפת גוף החימום",
    ]


def test_a_bad_lookup_field_cannot_sink_the_draft() -> None:
    from app.models import Draft

    assert Draft.model_validate({"answerable": True, "claims": [], "lookup": None}).lookup == []
    assert Draft.model_validate(
        {"answerable": True, "claims": [], "lookup": ["A ", 3, ""]}
    ).lookup == ["A"]


async def test_a_long_contents_page_cannot_push_the_section_out(
    make_env: Callable[..., Env],
) -> None:
    contents = ["CONTENTS"] + [
        f"{n}.{n} SOME OTHER CHAPTER TITLE ........ {n}" for n in range(1, 40)
    ]
    contents += [f"8.4 {TITLE.upper()} ........ 48"] + [
        f"9.{n} MORE ENTRIES ........ {n}" for n in range(30)
    ]
    mentions = [f'Check the coil {n}: replace if necessary (see "{TITLE}").' for n in range(30)]
    pages = [MANUAL[0], contents, mentions, MANUAL[2]]  # the long lists run onto extra pages
    env = await make_env(
        [_draft(_row_claim(), lookup=[TITLE]), _steps_from_the_section], pages=pages, top_k=1
    )
    events = await _events(env, QUESTION)
    assert len(env.requests) == 2
    second = env.requests[1]["messages"][1]["content"]
    # the cited page comes first and the real section follows it, ahead of the contents entries
    # and the pages that only mention the title
    assert _source_with(env.requests, "Disconnect the cables") == second.count('page="1"') + 1
    assert [d["page"] for n, d in events if n == "claim"][0] == 1
    assert "Disconnect the cables" in [d["quote"] for n, d in events if n == "claim"][-1]


DESCRIPTION = (
    "The drawing shows the supply line. Letter V marks the shut-off valve, which closes the air "
    "supply, and letter G marks the pressure gauge beside it."
)


async def test_a_claim_from_a_picture_description_is_verified_and_has_no_highlight(
    make_env: Callable[..., Env],
) -> None:
    picture_claim = lambda requests: _draft(  # noqa: E731
        _claim(
            "Letter V marks the shut-off valve",
            _source_with(requests, "Letter V marks"),
            "The valve is marked V.",
        )
    )
    env = await make_env([picture_claim], pictures={1: DESCRIPTION})
    events = await _events(env, "which letter marks the shut-off valve")
    claim = dict(events)["claim"]
    assert claim["quote"] == "Letter V marks the shut-off valve" and claim["method"] == "exact"
    assert claim["kind"] == "picture" and claim["rects"] == []  # nothing on the page to highlight
    user = env.requests[0]["messages"][1]["content"]
    assert 'type="picture description"' in user  # the model is told what kind of source it is
    assert "picture description" in env.requests[0]["messages"][0]["content"]


async def test_a_text_claim_next_to_a_picture_still_gets_its_highlight(
    make_env: Callable[..., Env],
) -> None:
    env = await make_env([_draft(_claim())], pictures={1: DESCRIPTION})
    claim = dict(await _events(env))["claim"]
    assert claim["kind"] == "text" and len(claim["rects"]) == 1
