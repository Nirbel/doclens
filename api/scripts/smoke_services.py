"""Check that the three external services answer, using the keys in `.env.local`.

Run from `api/`:  uv run python -m scripts.smoke_services

It spends almost nothing: two short texts for Gemini, a model list for Groq and a
throwaway collection (created, used, deleted) on Qdrant. It prints the facts the design
depends on (embedding dimension, whether Groq offers embeddings at all) so they are checked
rather than assumed.
"""

import asyncio
import sys
import tempfile
import uuid
from collections.abc import Callable

import httpx
from qdrant_client import AsyncQdrantClient

from app.config import Settings, get_settings
from app.embed import DIMENSIONS, FakeEmbedder, GeminiEmbedder, estimate_tokens
from app.llm import ChatChain, Reply, providers_from_settings
from app.models import Chunk, Scope
from app.vectordb import VectorStore

EXPECTED_DIMENSIONS = DIMENSIONS

SAMPLE_TEXTS = ["How often should the air filter be replaced?", "כל כמה זמן מחליפים את המסנן?"]


async def _embed_both(
    embedder: GeminiEmbedder,
) -> tuple[list[list[float]], list[list[float]]]:
    # One event loop for both calls: the client is tied to the loop that first used it.
    documents = await embedder.embed(SAMPLE_TEXTS)
    return documents, await embedder.embed(SAMPLE_TEXTS[:1], query=True)


def check_gemini(settings: Settings) -> str:
    """Embed the same question in English and Hebrew, as a document and as a query.

    Confirms the size, that both task types are accepted, and prints how close the two languages
    land: the design depends on a Hebrew question finding an English passage.
    """
    vectors, query = asyncio.run(_embed_both(GeminiEmbedder(settings)))
    sizes = {len(row) for row in vectors + query}
    if len(vectors) != len(SAMPLE_TEXTS) or sizes != {EXPECTED_DIMENSIONS}:
        raise RuntimeError(f"expected {len(SAMPLE_TEXTS)} x {EXPECTED_DIMENSIONS}, got {sizes}")
    english, hebrew = vectors  # unit length, so the dot product is the cosine
    similarity = sum(a * b for a, b in zip(english, hebrew, strict=True))
    tokens = estimate_tokens(SAMPLE_TEXTS)
    return (
        f"{len(vectors)} vectors x {EXPECTED_DIMENSIONS} dims, about {tokens} tokens spent; "
        f"same question in English and Hebrew: cosine {similarity:.2f}"
    )


def check_groq(settings: Settings) -> str:
    """List models (free) and report whether any of them is an embedding model."""
    response = httpx.get(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {settings.groq_api_key}"},
        timeout=30,
    )
    response.raise_for_status()
    ids = sorted(model["id"] for model in response.json()["data"])
    if settings.groq_model not in ids:
        raise RuntimeError(f"GROQ_MODEL {settings.groq_model!r} is not offered; available: {ids}")
    embedding_ids = [model_id for model_id in ids if "embed" in model_id.lower()]
    note = f"embedding models: {embedding_ids}" if embedding_ids else "no embedding models"
    reply = asyncio.run(_tiny_completion(settings))
    return (
        f"{len(ids)} models listed, {note}; {reply.provider}/{reply.model} "
        f"answered JSON in {reply.seconds:.2f}s"
    )


async def _tiny_completion(settings: Settings) -> Reply:
    chain = ChatChain(providers_from_settings(settings), attempts=1)
    return await chain.complete_json(
        [{"role": "user", "content": 'Reply with exactly this JSON: {"ok": true}'}], max_tokens=300
    )


def check_qdrant(settings: Settings) -> str:
    """Exercise the real VectorStore on a throwaway collection, then delete it.

    Local `:memory:` mode ignores payload indexes and may accept options a cluster rejects
    (RRF weights need a recent server), so the paths the tests only simulate run here.
    """
    if settings.vectordb_mode == "server":
        client = AsyncQdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)
        return "server: " + asyncio.run(qdrant_roundtrip(client, settings.collection_prefix))
    with (
        tempfile.TemporaryDirectory() as folder
    ):  # a scratch folder, so a running API keeps its lock
        client = AsyncQdrantClient(path=folder)
        return "embedded: " + asyncio.run(qdrant_roundtrip(client, settings.collection_prefix))


async def qdrant_roundtrip(client: AsyncQdrantClient, prefix: str) -> str:
    name = f"{prefix}doclens_smoke_{uuid.uuid4().hex[:8]}"
    store = VectorStore(client, name, EXPECTED_DIMENSIONS)
    embedder = FakeEmbedder(EXPECTED_DIMENSIONS)
    texts = [
        "air filter inspection every 500 hours",
        "warranty covers defects",
        "grease the bearings",
    ]
    chunks = [
        Chunk(
            id=str(uuid.uuid4()), doc_id=f"d{i}", workspace_id="smoke", doc_name="smoke.pdf",
            page=i + 1, char_start=0, char_end=len(text), text=text,
            expires_at=1.0 if i == 2 else None,
        )
        for i, text in enumerate(texts)
    ]  # fmt: skip
    try:
        await store.ensure_collection()
        await store.upsert(chunks, await embedder.embed(texts))
        question = "air filter hours"
        result = await store.search(
            (await embedder.embed([question]))[0], [question], Scope(workspace_id="smoke"),
            k=3, prefetch_limit=10, legs=("dense", "words", "grams"),
            weights={"dense": 2.0, "words": 1.0, "grams": 1.0},
        )  # fmt: skip
        if result.hits[0].chunk.id != chunks[0].id:
            raise RuntimeError("hybrid search did not rank the matching passage first")
        similar = await store.similar(chunks[0].id, Scope(workspace_id="smoke"), k=2)
        await store.delete_expired(now=100.0)
        left = sum([await store.count(f"d{i}") for i in range(3)])
        if left != 2:
            raise RuntimeError(f"expected 2 points after the expiry sweep, found {left}")
        info = await client.get_collection(name)
        indexed = sorted(info.payload_schema)
        return (
            f"hybrid RRF (weighted) + filter + recommend ({len(similar)} similar) + expiry delete "
            f"work; payload indexes: {indexed}"
        )
    finally:
        await client.delete_collection(name)
        await client.close()


def run_check(
    name: str, missing: tuple[str, ...], check: Callable[[Settings], str], settings: Settings
) -> bool:
    if missing:
        print(f"SKIP  {name}: set {', '.join(missing)} in .env.local")
        return False
    try:
        print(f"OK    {name}: {check(settings)}")
        return True
    except Exception as error:  # a smoke test reports every failure kind, then exits non-zero
        print(f"FAIL  {name}: {type(error).__name__}: {error}")
        return False


def main() -> int:
    settings = get_settings()
    results = [
        run_check("gemini", settings.missing_for_embeddings(), check_gemini, settings),
        run_check("groq", settings.missing_for_chat(), check_groq, settings),
        run_check("qdrant", (), check_qdrant, settings),
    ]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
