"""Shared fixtures: in-memory Qdrant, fake embedder, chunk builder, API client."""

import json
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from qdrant_client import AsyncQdrantClient

from app.config import Settings, get_settings
from app.docs import DocStore
from app.embed import FakeEmbedder
from app.llm import ChatChain, Provider
from app.main import create_app
from app.models import Chunk
from app.services import make_services
from app.vectordb import VectorStore
from tests.api_helpers import Api, draft

DIMS = 64


@pytest.fixture(autouse=True)
def _no_real_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever is in a developer's .env.local (a login, keys) must not change a test's outcome.

    Environment variables beat the .env file, so blanking them here is enough.
    """
    for name in ("AUTH_EMAIL", "AUTH_PASSWORD", "GEMINI_API_KEY", "GROQ_API_KEY", "QDRANT_URL"):
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder(dimensions=DIMS)


@pytest.fixture
async def store() -> AsyncIterator[VectorStore]:
    client = AsyncQdrantClient(":memory:")
    vector_store = VectorStore(client, "test_doclens_fake_64", DIMS)
    await vector_store.ensure_collection()
    yield vector_store
    await client.close()


def make_chunk(
    chunk_id: str,
    text: str,
    *,
    doc_id: str = "d1",
    workspace_id: str = "w1",
    page: int = 1,
    expires_at: float | None = None,
) -> Chunk:
    # Qdrant needs UUID or integer ids; derive a stable UUID from a readable label.
    import uuid

    return Chunk(
        id=str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk_id)),
        doc_id=doc_id,
        workspace_id=workspace_id,
        doc_name=f"{doc_id}.pdf",
        page=page,
        char_start=0,
        char_end=len(text),
        text=text,
        expires_at=expires_at,
    )


@pytest.fixture
def new_workspace() -> Callable[[], str]:
    return lambda: uuid.uuid4().hex


@pytest.fixture
async def make_api(
    tmp_path: Path, store: VectorStore, embedder: FakeEmbedder
) -> AsyncIterator[Callable[..., Api]]:
    clients: list[httpx.AsyncClient] = []

    def build(**settings: Any) -> Api:
        cfg = Settings(_env_file=None, data_dir=tmp_path / "data", **settings)  # type: ignore[call-arg]
        api: Api

        def handler(request: httpx.Request) -> httpx.Response:
            api.llm_requests.append(json.loads(request.content))
            reply = api.llm_replies.pop(0) if api.llm_replies else draft()
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )

        chat_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        chain = ChatChain(
            [Provider("groq", "https://groq.test/v1", "k", "m")], chat_client, attempts=1
        )
        services = make_services(
            cfg,
            docs=DocStore(tmp_path / "data" / "docs"),
            store=store,
            embedder=embedder,
            chain=chain,
        )
        app = create_app(services)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        api = Api(client, services, tmp_path)
        return api

    yield build
    for client in clients:
        await client.aclose()
