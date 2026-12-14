"""Dense embeddings: Gemini `gemini-embedding-001` in production, a deterministic fake in tests.

Gemini embeddings are multilingual (the reason it is used): a Hebrew question must land near an
English passage. The model is asked to embed documents and questions differently, which is what
`query` is for. It returns 3072 numbers; the first 768 are kept (Matryoshka truncation), which
Google documents as losing little, and re-normalized because only the full size comes unit-length.
"""

import asyncio
import logging
import math
import random
import zlib
from collections.abc import Sequence
from itertools import batched
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.text import normalize, words

log = logging.getLogger("doclens")

MODEL_ID = "gemini-embedding-001"
DIMENSIONS = 768  # one of the sizes Google recommends (768, 1536, 3072)
BATCH_SIZE = 32  # well under the per-request limit, and small enough to retry cheaply
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_ID}:batchEmbedContents"
MAX_WAIT_SECONDS = 60.0  # the longest pause between retries, whatever the server asks for

CHARS_PER_TOKEN = 3.0  # Hebrew is nearer 3 chars per token than 4, so this over-estimates cost


class EmbeddingError(RuntimeError):
    """Embeddings could not be produced. The message is safe to show."""


class Embedder(Protocol):
    model_id: str
    dimensions: int

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]: ...


def estimate_tokens(texts: Sequence[str]) -> int:
    return math.ceil(sum(len(text) for text in texts) / CHARS_PER_TOKEN)


class GeminiEmbedder:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        *,
        retries: int = 4,
        backoff: float = 1.0,
    ) -> None:
        if settings.missing_for_embeddings():
            raise EmbeddingError("Gemini is not configured.")
        self.model_id = MODEL_ID
        self.dimensions = DIMENSIONS
        # The key goes in a header, never the URL, so it cannot end up in a log line or an error.
        self._headers = {"x-goog-api-key": settings.gemini_api_key}
        self._client = client or httpx.AsyncClient(timeout=60)
        self._retries = retries
        self._backoff = backoff

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        task = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
        vectors: list[list[float]] = []
        for batch in batched(texts, BATCH_SIZE):
            vectors.extend(await self._embed_batch(list(batch), task))
        return vectors

    async def _embed_batch(self, batch: list[str], task: str) -> list[list[float]]:
        body = {
            "requests": [
                {
                    "model": f"models/{MODEL_ID}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": task,
                    "outputDimensionality": self.dimensions,
                }
                for text in batch
            ]
        }
        data = (await self._post_with_retry(body)).json().get("embeddings")
        if not isinstance(data, list) or len(data) != len(batch):
            # A silent drop would shift every later vector onto the wrong chunk.
            raise EmbeddingError("Gemini returned a different number of embeddings than texts")
        vectors = []
        for row in data:
            values = row.get("values") if isinstance(row, dict) else None
            if not isinstance(values, list) or len(values) != self.dimensions:
                raise EmbeddingError(f"expected {self.dimensions}-dimensional embeddings")
            vectors.append(_unit([float(value) for value in values]))
        return vectors

    async def _post_with_retry(self, body: dict[str, Any]) -> httpx.Response:
        for attempt in range(self._retries):
            wait = self._backoff * 2**attempt + random.uniform(0, self._backoff)  # noqa: S311
            reason = "network error"
            try:
                response = await self._client.post(URL, headers=self._headers, json=body)
            except httpx.HTTPError as error:
                if attempt + 1 == self._retries:
                    raise EmbeddingError(f"Gemini unreachable: {type(error).__name__}") from error
            else:
                if response.status_code < 400:
                    return response
                retryable = response.status_code == 429 or response.status_code >= 500
                if not retryable or attempt + 1 == self._retries:
                    raise EmbeddingError(_status_message(response))
                wait = max(wait, _server_delay(response))
                reason = f"HTTP {response.status_code}"
            wait = min(wait, MAX_WAIT_SECONDS)
            # Without this line a rate-limited upload just looks stuck.
            log.warning("Gemini embeddings: %s, retrying in %.0fs", reason, wait)
            await asyncio.sleep(wait)
        raise EmbeddingError("Gemini did not answer")  # unreachable, keeps mypy honest


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def _api_error(response: httpx.Response) -> dict[str, Any]:
    try:
        error = response.json().get("error")
    except ValueError:
        return {}
    return error if isinstance(error, dict) else {}


def _server_delay(response: httpx.Response) -> float:
    """How long the server asks us to wait: a Retry-After header, or Google's RetryInfo detail."""
    header = response.headers.get("retry-after", "")
    if header.isdigit():
        return float(header)
    for detail in _api_error(response).get("details") or []:
        delay = str(detail.get("retryDelay", "")) if isinstance(detail, dict) else ""
        if delay.endswith("s") and delay[:-1].replace(".", "", 1).isdigit():
            return float(delay[:-1])
    return 0.0


def _status_message(response: httpx.Response) -> str:
    hints = {
        400: "the request was refused, or the API key is not valid",
        403: "the API key is not allowed to use the Gemini API",
        404: "model not found",
        429: "rate limited, or the free quota for today is spent",
    }
    status = response.status_code
    # Google says which field it disliked, which is the fastest way to fix a request shape.
    detail = str(_api_error(response).get("message", ""))[:200]
    hint = hints.get(status, "unexpected response")
    return f"Gemini returned HTTP {status}: {hint}" + (f" ({detail})" if detail else "")


class FakeEmbedder:
    """Deterministic bag-of-words vectors: texts that share words end up close together.

    Good enough to test plumbing and ranking. Its similarity numbers say nothing about how
    well Gemini retrieves, so never report them as evaluation results.
    """

    model_id = "fake"

    def __init__(self, dimensions: int = 64) -> None:
        self.dimensions = dimensions
        self.calls = 0

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.calls += 1
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in words(normalize(text)):
            digest = zlib.crc32(word.encode("utf-8"))
            vector[digest % self.dimensions] += 1.0 if digest & 1 << 20 else -1.0
        return _unit(vector)
