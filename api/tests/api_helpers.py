"""Shared helpers for the HTTP tests: an `Api` wrapper around the client, SSE parsing."""

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.services import Services
from tests.pdfs import ENGLISH_PAGE, make_pdf

QUOTE = "must be inspected every 500 operating hours"


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def draft(quote: str = QUOTE) -> dict[str, Any]:
    claim = {"text": "Inspect every 500 hours.", "source": 1, "quote": quote}
    return {"answerable": True, "claims": [claim]}


@dataclass
class Api:
    client: httpx.AsyncClient
    services: Services
    tmp: Path
    llm_requests: list[dict[str, Any]] = field(default_factory=list)
    llm_replies: list[dict[str, Any] | httpx.Response] = field(default_factory=list)

    def pdf(self, pages: int = 1, name: str = "manual.pdf") -> tuple[str, bytes, str]:
        path = make_pdf(self.tmp / f"{uuid.uuid4().hex}.pdf", [ENGLISH_PAGE] * pages)
        return ("files", path.read_bytes(), name)  # type: ignore[return-value]

    async def upload(self, ws: str, *parts: tuple[str, bytes, str]) -> httpx.Response:
        files = [("files", (name, data, "application/pdf")) for _, data, name in parts]
        return await self.client.post("/documents", files=files, headers={"X-Workspace": ws})

    async def ready(self, ws: str, doc_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/documents/{doc_id}/events", headers={"X-Workspace": ws})
        return parse_sse(response.text)[-1][1]

    async def upload_ready(self, ws: str, pages: int = 1) -> dict[str, Any]:
        [meta] = (await self.upload(ws, self.pdf(pages))).json()
        return await self.ready(ws, meta["doc_id"])

    async def chat(
        self, ws: str, question: str = "how often is the air filter inspected", **extra: Any
    ):  # noqa: ANN201
        body = {"message_id": uuid.uuid4().hex, "question": question, **extra}
        response = await self.client.post("/chat", json=body, headers={"X-Workspace": ws})
        return response, parse_sse(response.text) if response.status_code == 200 else []
