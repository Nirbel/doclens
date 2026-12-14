"""Qdrant behaviour on an in-memory instance: filters, hybrid legs, idempotency and expiry."""

import pytest

from app.embed import FakeEmbedder
from app.models import Chunk, Scope
from app.vectordb import VectorStore, collection_name
from tests.conftest import make_chunk

WEIGHTS = {"dense": 2.0, "words": 1.0, "grams": 1.0}


async def _index(store: VectorStore, embedder: FakeEmbedder, chunks: list[Chunk]) -> None:
    await store.upsert(chunks, await embedder.embed([c.text for c in chunks]))


async def _search(
    store: VectorStore,
    embedder: FakeEmbedder,
    question: str,
    scope: Scope,
    legs: tuple[str, ...] = ("dense", "words", "grams"),
    texts: list[str] | None = None,
):  # noqa: ANN202
    dense = (await embedder.embed([question]))[0]
    return await store.search(
        dense, texts or [question], scope, k=5, prefetch_limit=10, legs=legs, weights=WEIGHTS
    )


def test_collection_name_carries_model_and_size() -> None:
    assert collection_name("dev_", "bge-m3", 1024) == "dev_doclens_bge-m3_1024"


async def test_ensure_collection_is_idempotent(store: VectorStore) -> None:
    await store.ensure_collection()
    await store.ensure_collection()


async def test_hybrid_search_ranks_the_matching_passage_first(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    chunks = [
        make_chunk("a", "Inspect the compressed air filter every 500 hours."),
        make_chunk("b", "The warranty covers manufacturing defects for two years."),
        make_chunk("c", "Lubricate the bearings with grease monthly."),
    ]
    await _index(store, embedder, chunks)
    result = await _search(store, embedder, "air filter inspection", Scope(workspace_id="w1"))
    assert result.hits[0].chunk.id == chunks[0].id
    assert set(result.hits[0].legs) == {"dense", "words", "grams"}
    assert result.dense_top is not None and result.dense_top > 0


async def test_a_rare_word_outweighs_a_common_one(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    """The IDF modifier is doing its job: 'zorblax' appears once, 'filter' everywhere."""
    chunks = [
        make_chunk(f"c{i}", f"The filter is part number {i} of the filter set.") for i in range(6)
    ]
    chunks.append(make_chunk("rare", "Order the zorblax adapter separately."))
    await _index(store, embedder, chunks)
    result = await _search(
        store, embedder, "zorblax filter", Scope(workspace_id="w1"), legs=("words",)
    )
    assert result.hits[0].chunk.text.startswith("Order the zorblax")


async def test_grams_find_a_hebrew_word_with_a_prefix(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    """Searching 'בית' must find 'בבית' (in the house). Words alone cannot, grams can."""
    target = make_chunk("he", "החלפנו את המסנן בבית המכונות אתמול בבוקר")
    other = make_chunk("other", "המחירון מתעדכן פעם בשנה לפי הוראות היצרן")
    await _index(store, embedder, [target, other])
    scope = Scope(workspace_id="w1")
    by_words = await _search(store, embedder, "בית", scope, legs=("words",))
    by_grams = await _search(store, embedder, "בית", scope, legs=("grams",))
    assert target.id not in {h.chunk.id for h in by_words.hits}
    assert by_grams.hits[0].chunk.id == target.id


async def test_a_question_in_another_language_adds_nothing_but_does_no_harm(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    chunk = make_chunk("en", "Inspect the compressed air filter every 500 hours.")
    await _index(store, embedder, [chunk])
    result = await _search(
        store, embedder, "המסנן", Scope(workspace_id="w1"), legs=("dense", "words"), texts=["המסנן"]
    )
    assert result.hits  # the dense leg still returns the nearest passage
    assert "words" not in result.hits[0].legs  # no shared word, so the lexical leg stays silent


async def test_workspaces_are_isolated_but_public_documents_are_shared(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    mine = make_chunk("mine", "filter maintenance schedule", workspace_id="w1")
    theirs = make_chunk("theirs", "filter maintenance schedule", workspace_id="w2", doc_id="d2")
    sample = make_chunk("sample", "filter maintenance schedule", workspace_id="public", doc_id="d3")
    await _index(store, embedder, [mine, theirs, sample])
    result = await _search(store, embedder, "filter maintenance", Scope(workspace_id="w1"))
    ids = {h.chunk.id for h in result.hits}
    assert ids == {mine.id, sample.id}


async def test_doc_and_page_filters_narrow_the_search(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    chunks = [
        make_chunk("p1", "filter maintenance schedule", page=1),
        make_chunk("p5", "filter maintenance schedule", page=5),
        make_chunk("other", "filter maintenance schedule", doc_id="d2", page=5),
    ]
    await _index(store, embedder, chunks)
    scope = Scope(workspace_id="w1", doc_ids=["d1"], page_min=2, page_max=9)
    result = await _search(store, embedder, "filter maintenance", scope)
    assert [h.chunk.id for h in result.hits] == [chunks[1].id]
    assert "must" in result.trace["filter"]  # type: ignore[operator]


async def test_upserting_the_same_chunks_twice_does_not_duplicate(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    chunks = [make_chunk("a", "one passage"), make_chunk("b", "another passage")]
    await _index(store, embedder, chunks)
    await _index(store, embedder, chunks)
    assert await store.count("d1") == 2


async def test_delete_doc_and_delete_expired(store: VectorStore, embedder: FakeEmbedder) -> None:
    keep = make_chunk("keep", "stays here", doc_id="d1", expires_at=None)
    gone = make_chunk("gone", "removed with doc", doc_id="d2")
    old = make_chunk("old", "past its time", doc_id="d3", expires_at=100.0)
    fresh = make_chunk("fresh", "still valid", doc_id="d4", expires_at=10_000.0)
    await _index(store, embedder, [keep, gone, old, fresh])
    await store.delete_doc("d2")
    await store.delete_expired(now=500.0)
    assert [await store.count(d) for d in ("d1", "d2", "d3", "d4")] == [1, 0, 0, 1]


async def test_similar_returns_other_passages_and_never_the_source(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    chunks = [
        make_chunk("a", "air filter pressure drop limit"),
        make_chunk("b", "air filter replacement interval", doc_id="d2"),
        make_chunk("c", "completely unrelated warranty text"),
    ]
    await _index(store, embedder, chunks)
    similar = await store.similar(chunks[0].id, Scope(workspace_id="w1"), k=2)
    assert chunks[0].id not in {c.id for c in similar}
    assert similar[0].id == chunks[1].id


@pytest.mark.parametrize("legs", [("dense",), ("words", "grams")])
async def test_legs_are_configurable_for_the_ablation(
    store: VectorStore, embedder: FakeEmbedder, legs: tuple[str, ...]
) -> None:
    chunk = make_chunk("a", "Inspect the compressed air filter every 500 hours.")
    await _index(store, embedder, [chunk])
    result = await _search(store, embedder, "air filter", Scope(workspace_id="w1"), legs=legs)
    assert set(result.hits[0].legs) == set(legs)


async def test_page_chunks_returns_whole_pages_in_the_order_asked_and_reading_order(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    def piece(label: str, page: int, start: int, doc: str = "d1") -> Chunk:
        chunk = make_chunk(f"{doc}-{label}", f"text {label}", doc_id=doc, page=page)
        return chunk.model_copy(update={"char_start": start, "char_end": start + 10})

    chunks = [piece("p2b", 2, 500), piece("p2a", 2, 0), piece("p5", 5, 0), piece("p3", 3, 0)]
    await _index(store, embedder, chunks)
    found = await store.page_chunks(Scope(workspace_id="w1"), [("d1", 5), ("d1", 2)])
    assert [c.text for c in found] == ["text p5", "text p2a", "text p2b"]  # page 3 not asked for
    assert await store.page_chunks(Scope(workspace_id="w1"), []) == []


async def test_page_chunks_never_crosses_workspaces_or_scope_limits(
    store: VectorStore, embedder: FakeEmbedder
) -> None:
    mine = make_chunk("mine", "mine", doc_id="d1", workspace_id="w1", page=4)
    theirs = make_chunk("theirs", "theirs", doc_id="d2", workspace_id="w2", page=4)
    await _index(store, embedder, [mine, theirs])
    places = [("d1", 4), ("d2", 4)]
    assert [c.text for c in await store.page_chunks(Scope(workspace_id="w1"), places)] == ["mine"]
    limited = Scope(workspace_id="w1", page_max=3)  # the user restricted the question to pages 1-3
    assert await store.page_chunks(limited, places) == []
