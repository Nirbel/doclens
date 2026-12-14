"""The real API with fake services, to try the HTTP layer (and later the UI) without any keys.

Run from `api/`:  uv run uvicorn scripts.fake_server:app --port 8001

Embeddings are a word-overlap fake, vectors live in memory, and the "chat model" is a stub
that quotes the first sentence of the top passage. Set FAKE_LLM_DELAY=5 to make it slow, which
is how a client disconnect in the middle of an answer is tested.

Sign-in uses a throwaway local account (below). Set FAKE_AUTH_PASSWORD= (empty) to turn it off.
Guest mode is on, so the sign-in page also offers the example manual.
"""

import asyncio
import json
import os
import re
import tempfile
from pathlib import Path

import httpx
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from app.docs import DocStore
from app.embed import FakeEmbedder
from app.llm import ChatChain, Provider
from app.main import create_app
from app.services import make_services
from app.vectordb import VectorStore

DELAY = float(os.environ.get("FAKE_LLM_DELAY", "0"))
SOURCE = re.compile(r'<source id="1"[^>]*>\n(.*?)\n</source>', re.DOTALL)


async def fake_chat(request: httpx.Request) -> httpx.Response:
    try:
        await asyncio.sleep(DELAY)
    except asyncio.CancelledError:
        print("fake-llm: request cancelled", flush=True)  # the server noticed the client left
        raise
    user = json.loads(request.content)["messages"][-1]["content"]
    match = SOURCE.search(user)
    reply: dict[str, object]
    if not match:  # a rewrite call, or no sources
        reply = {"question": "stub"}
    else:
        sentences = re.split(r"(?<=[.!?])\s", match.group(1).strip())
        quote = next((s for s in sentences if len(s) >= 30), sentences[0])  # not a heading's "1."
        claim = {"text": "From the top passage.", "source": 1, "quote": quote}
        reply = {"answerable": True, "claims": [claim]}
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})


_data = Path(tempfile.mkdtemp(prefix="doclens-fake-"))
_settings = Settings(
    _env_file=None,
    data_dir=_data,
    doc_ttl_minutes=60,
    guest_mode=True,
    auth_email=os.environ.get("FAKE_AUTH_EMAIL", "dev@doclens.test"),
    auth_password=os.environ.get("FAKE_AUTH_PASSWORD", "dev-only-password"),
)
_chain = ChatChain(
    [Provider("fake", "http://fake.test/v1", "k", "stub")],
    httpx.AsyncClient(transport=httpx.MockTransport(fake_chat)),
    attempts=1,
)
app = create_app(
    make_services(
        _settings,
        docs=DocStore(_data / "docs"),
        store=VectorStore(AsyncQdrantClient(":memory:"), "fake", 64),
        embedder=FakeEmbedder(64),
        chain=_chain,
    )
)
