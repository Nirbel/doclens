"""The Gemini client batches, retries, and refuses answers that would misalign vectors."""

import json
import math

import httpx
import pytest

from app.config import Settings
from app.embed import (
    BATCH_SIZE,
    DIMENSIONS,
    EmbeddingError,
    FakeEmbedder,
    GeminiEmbedder,
    estimate_tokens,
)


def _settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key="the-key")  # type: ignore[call-arg]


def _embedder(handler: httpx.MockTransport, retries: int = 3) -> GeminiEmbedder:
    client = httpx.AsyncClient(transport=handler)
    return GeminiEmbedder(_settings(), client, retries=retries, backoff=0.0)


def _ok(count: int, dims: int = DIMENSIONS) -> httpx.Response:
    return httpx.Response(200, json={"embeddings": [{"values": [0.5] * dims}] * count})


def _sent(request: httpx.Request) -> list[dict[str, object]]:
    return json.loads(request.content)["requests"]  # type: ignore[no-any-return]


async def test_texts_are_sent_in_batches_and_order_is_kept() -> None:
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sizes.append(len(_sent(request)))
        return _ok(len(_sent(request)))

    vectors = await _embedder(httpx.MockTransport(handler)).embed(["t"] * 70)
    assert len(vectors) == 70
    assert sizes == [BATCH_SIZE, BATCH_SIZE, 6]


async def test_request_shape_task_type_and_key_placement() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _ok(len(_sent(request)))

    embedder = _embedder(httpx.MockTransport(handler))
    await embedder.embed(["a passage", "another"])
    await embedder.embed(["a question"], query=True)
    documents, question = (_sent(r) for r in seen)
    assert [r["taskType"] for r in documents] == ["RETRIEVAL_DOCUMENT"] * 2
    assert question[0]["taskType"] == "RETRIEVAL_QUERY"
    assert question[0]["outputDimensionality"] == DIMENSIONS
    assert question[0]["model"] == "models/gemini-embedding-001"
    assert question[0]["content"] == {"parts": [{"text": "a question"}]}
    assert seen[0].headers["x-goog-api-key"] == "the-key"
    assert "the-key" not in str(seen[0].url)  # a key in the URL would leak into logs


async def test_vectors_come_back_unit_length() -> None:
    transport = httpx.MockTransport(lambda r: _ok(1))
    [vector] = await _embedder(transport).embed(["x"])
    assert math.sqrt(sum(v * v for v in vector)) == pytest.approx(1.0)


async def test_rate_limit_is_retried_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429) if calls["n"] < 3 else _ok(1)

    assert len(await _embedder(httpx.MockTransport(handler)).embed(["x"])) == 1
    assert calls["n"] == 3


async def test_bad_key_fails_fast_and_repeats_what_google_said() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"error": {"message": "API key not valid."}})

    with pytest.raises(EmbeddingError, match=r"API key is not valid.*API key not valid\."):
        await _embedder(httpx.MockTransport(handler)).embed(["x"])
    assert calls["n"] == 1


async def test_wrong_count_or_dimension_is_an_error_not_a_silent_shift() -> None:
    short = httpx.MockTransport(lambda r: _ok(1))
    with pytest.raises(EmbeddingError, match="different number"):
        await _embedder(short).embed(["a", "b"])
    narrow = httpx.MockTransport(lambda r: _ok(1, dims=8))
    with pytest.raises(EmbeddingError, match="768-dimensional"):
        await _embedder(narrow).embed(["a"])


async def test_retries_stop_after_the_limit() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(503))
    with pytest.raises(EmbeddingError, match="503"):
        await _embedder(transport, retries=2).embed(["x"])


async def test_the_wait_follows_what_the_server_asks(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="doclens")
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.embed.asyncio.sleep", fake_sleep)
    limited = httpx.Response(
        429,
        json={"error": {"details": [{"retryDelay": "28s"}]}},
    )
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return limited if calls["n"] == 1 else _ok(1)

    await _embedder(httpx.MockTransport(handler)).embed(["x"])
    assert waits == [28.0]
    assert "HTTP 429, retrying in 28s" in caplog.text  # a rate-limited upload is not silent


def test_missing_credentials_are_refused_at_construction() -> None:
    with pytest.raises(EmbeddingError):
        GeminiEmbedder(Settings(_env_file=None))  # type: ignore[call-arg]


async def test_fake_embedder_is_deterministic_and_word_overlap_means_closeness() -> None:
    fake = FakeEmbedder(dimensions=64)
    a, b, c = await fake.embed(["air filter pressure", "air filter inspection", "tea ceremony"])
    again = (await fake.embed(["air filter pressure"]))[0]
    assert a == again

    def dot(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    assert dot(a, b) > dot(a, c)


def test_token_estimate_rounds_up_from_characters() -> None:
    assert estimate_tokens(["x" * 3000]) == 1000
    assert estimate_tokens(["x" * 3001]) == 1001
