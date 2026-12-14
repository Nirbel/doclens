"""HTTP routes. Each one checks who is asking, then hands the work to a service.

Who is asking: `main.py` puts `require_user` (the session cookie, see `auth.py`) in front of
every route here. The library then belongs to the workspace in `X-Workspace`, a random id the
browser keeps; `?w=` is accepted as well, for places a browser cannot set headers. With no id
given, the caller is the one owner (with a login set or not). The id is a bearer token for a
private library, not authentication: anyone holding it can read that library.

A guest (guest mode, see `auth.py`) gets no say in this: always the guest library.
"""

import asyncio
import json
import math
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.chats import CHAT_ID, MAX_BYTES, ChatBody, ChatSummary
from app.docs import new_doc_id
from app.evaluate import CasesFile, run_eval
from app.ingest import IngestError, validate_pdf_header
from app.isolated import IsolatedCrash, IsolatedTimeout
from app.locate import locate_spans_async
from app.models import (
    GUEST_WORKSPACE,
    OWNER_WORKSPACE,
    PUBLIC_WORKSPACE,
    ChatRequest,
    DocMeta,
    Rect,
    Scope,
)
from app.services import Services, ingest_document

router = APIRouter()

WORKSPACE_ID = re.compile(r"^[0-9a-f-]{32,36}$")
MAX_EVAL_CASES = 20  # from the UI; the CLI has no such limit
UPLOAD_CHUNK = 1024 * 1024


def get_services(request: Request) -> Services:
    services: Services | None = request.app.state.services
    if services is None:
        raise HTTPException(503, request.app.state.unavailable)
    return services


def get_workspace(
    request: Request,
    x_workspace: str | None = Header(default=None),
    w: str | None = Query(default=None),
) -> str:
    if request.state.guest:
        return GUEST_WORKSPACE
    workspace = x_workspace or w
    if not workspace:
        return OWNER_WORKSPACE  # the web app sends no id, with or without a login
    if not WORKSPACE_ID.match(workspace):
        raise HTTPException(400, "Malformed X-Workspace id.")
    return workspace


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def throttle(services: Services, request: Request, workspace: str) -> None:
    """429 with Retry-After when this client or workspace is asking too often."""
    wait = services.ip_limiter.retry_after(client_ip(request))
    if not request.state.guest:  # all guests share one workspace: one must not stop the rest
        wait = max(wait, services.workspace_limiter.retry_after(workspace))
    if wait > 0:
        raise HTTPException(
            429, "Too many requests.", headers={"Retry-After": str(math.ceil(wait))}
        )


def sse(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sse_response(stream: AsyncIterator[str]) -> StreamingResponse:
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream, media_type="text/event-stream", headers=headers)


def clean_name(filename: str | None) -> str:
    """The file name ends up in model prompts and the UI, so keep it to harmless characters."""
    base = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^\w .()\-֐-׿]", "_", base)[:120].strip()
    return cleaned or "document.pdf"


async def read_pdf(upload: UploadFile, limit_bytes: int) -> bytes:
    # shortcut: the framework has already spooled the whole upload by now, so this cap protects
    # memory but not disk. Before a public deploy, reject on Content-Length in a middleware.
    data = bytearray()
    while chunk := await upload.read(UPLOAD_CHUNK):
        data += chunk
        if len(data) > limit_bytes:
            raise HTTPException(
                413, f"{clean_name(upload.filename)} is over the {limit_bytes >> 20} MB limit."
            )
    try:
        validate_pdf_header(bytes(data[:1024]))
    except IngestError as error:
        raise HTTPException(400, f"{clean_name(upload.filename)}: {error.message}") from error
    return bytes(data)


@router.post("/documents", status_code=202)
async def upload_documents(
    request: Request,
    files: list[UploadFile],
    workspace: str = Depends(get_workspace),
    services: Services = Depends(get_services),
) -> list[DocMeta]:
    settings = services.settings
    if settings.uploads == "off":
        raise HTTPException(403, "Uploads are disabled on this deployment.")
    throttle(services, request, workspace)
    if services.docs.count_owned_by(workspace) + len(files) > settings.max_docs_per_workspace:
        raise HTTPException(
            409, f"A library holds at most {settings.max_docs_per_workspace} documents."
        )

    contents = [
        await read_pdf(f, settings.max_upload_mb * 1024 * 1024) for f in files
    ]  # check all first
    now = time.time()
    created = []
    for upload, data in zip(files, contents, strict=True):
        meta = DocMeta(
            doc_id=new_doc_id(),
            workspace_id=workspace,
            name=clean_name(upload.filename),
            created_at=now,
            expires_at=now + settings.doc_ttl_minutes * 60 if settings.doc_ttl_minutes else None,
        )
        services.docs.create(meta, data)
        task = asyncio.create_task(ingest_document(services, meta.doc_id))
        request.app.state.tasks.add(task)  # a task nobody references can be garbage collected
        task.add_done_callback(request.app.state.tasks.discard)
        created.append(meta)
    return created


@router.get("/documents")
async def list_documents(
    workspace: str = Depends(get_workspace), services: Services = Depends(get_services)
) -> list[DocMeta]:
    return services.docs.visible_to(workspace)


@router.get("/samples")
async def list_samples(services: Services = Depends(get_services)) -> list[DocMeta]:
    return [m for m in services.docs.all() if m.workspace_id == PUBLIC_WORKSPACE]


def readable(services: Services, doc_id: str, workspace: str) -> DocMeta:
    meta = services.docs.can_read(doc_id, workspace)
    if meta is None:
        raise HTTPException(404, "No such document.")
    return meta


@router.get("/documents/{doc_id}/events")
async def document_events(
    doc_id: str, workspace: str = Depends(get_workspace), services: Services = Depends(get_services)
) -> StreamingResponse:
    """Progress of one document until it is ready or failed. Polls the meta file twice a second."""
    readable(services, doc_id, workspace)

    async def stream() -> AsyncIterator[str]:
        last = ""
        while True:
            meta = services.docs.get(doc_id)
            if meta is None:
                yield sse("gone", {"doc_id": doc_id})
                return
            snapshot = meta.model_dump_json()
            if snapshot != last:
                last = snapshot
                yield sse("doc", meta.model_dump())
            if meta.status in ("ready", "failed"):
                return
            await asyncio.sleep(0.5)

    return sse_response(stream())


@router.get("/documents/{doc_id}/file")
async def document_file(
    doc_id: str, workspace: str = Depends(get_workspace), services: Services = Depends(get_services)
) -> FileResponse:
    readable(services, doc_id, workspace)
    path = services.docs.pdf_path(doc_id)
    if path is None or not path.exists():
        raise HTTPException(404, "No such document.")
    return FileResponse(path, media_type="application/pdf", content_disposition_type="inline")


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(
    doc_id: str, workspace: str = Depends(get_workspace), services: Services = Depends(get_services)
) -> None:
    meta = readable(services, doc_id, workspace)
    if meta.workspace_id != workspace:
        raise HTTPException(403, "Sample documents cannot be deleted.")
    await services.store.delete_doc(doc_id)
    services.docs.delete(doc_id)


@router.post("/chat")
async def chat(
    body: ChatRequest,
    request: Request,
    workspace: str = Depends(get_workspace),
    services: Services = Depends(get_services),
) -> StreamingResponse:
    throttle(services, request, workspace)
    if body.doc_ids is not None:
        allowed = [d for d in body.doc_ids if services.docs.can_read(d, workspace)]
        if not allowed:
            raise HTTPException(404, "None of the selected documents exist.")
        body = body.model_copy(update={"doc_ids": allowed})
    scope = Scope(
        workspace_id=workspace, doc_ids=body.doc_ids, page_min=body.page_min, page_max=body.page_max
    )
    key = f"{workspace}:{body.message_id}"
    # A replayed answer costs nothing, so a retry does not use up a guest's question.
    guest_asks = request.state.guest and services.replay.get(key) is None
    if guest_asks and not services.guest_quota.take(client_ip(request)):
        until_midnight_utc = 86400 - int(time.time()) % 86400
        raise HTTPException(429, "guest_limit", headers={"Retry-After": str(until_midnight_utc)})

    async def stream() -> AsyncIterator[str]:
        replayed = services.replay.get(key)
        if replayed is not None:  # the client retried; answering again would spend model calls
            for name, data in replayed:
                yield sse(name, data)
            return
        collected: list[tuple[str, dict[str, Any]]] = []
        async for name, data in services.engine.run(body, scope):
            collected.append((name, data))
            yield sse(name, data)
        if collected and collected[-1][0] in ("done", "abstain"):
            services.replay.put(key, collected)

    return sse_response(stream())


@router.get("/highlight")
async def highlight(
    doc_id: str,
    page: int = Query(ge=1),
    start: int = Query(ge=0),
    end: int = Query(ge=1),
    workspace: str = Depends(get_workspace),
    services: Services = Depends(get_services),
) -> list[Rect]:
    """Rectangles for a span of page text, for a viewer that wants to redraw a highlight."""
    readable(services, doc_id, workspace)
    path = services.docs.pdf_path(doc_id)
    if end <= start or end - start > 5000 or path is None or not path.exists():
        raise HTTPException(400, "Invalid span.")
    try:
        [rects] = await locate_spans_async(
            str(path), [(page, start, end)], services.settings.extract_timeout_seconds
        )
    except (IsolatedTimeout, IsolatedCrash) as error:
        raise HTTPException(503, "Could not locate the text on the page.") from error
    return rects


@router.get("/similar")
async def similar(
    chunk_id: str,
    k: int = Query(default=5, ge=1, le=10),
    workspace: str = Depends(get_workspace),
    services: Services = Depends(get_services),
) -> list[dict[str, Any]]:
    """Passages near this one, across every document in the library (Qdrant recommend)."""
    try:
        uuid.UUID(chunk_id)
    except ValueError as error:
        raise HTTPException(400, "Malformed chunk id.") from error
    chunks = await services.store.similar(chunk_id, Scope(workspace_id=workspace), k)
    return [c.model_dump(exclude={"workspace_id", "expires_at"}) for c in chunks]


def valid_chat_id(chat_id: str) -> str:
    if not CHAT_ID.match(chat_id):
        raise HTTPException(400, "Malformed chat id.")
    return chat_id


@router.get("/chats")
async def list_chats(services: Services = Depends(get_services)) -> list[ChatSummary]:
    return services.chats.summaries()


@router.get("/chats/{chat_id}")
async def read_chat(chat_id: str, services: Services = Depends(get_services)) -> dict[str, Any]:
    chat = services.chats.get(valid_chat_id(chat_id))
    if chat is None:
        raise HTTPException(404, "No such chat.")
    return chat


@router.put("/chats/{chat_id}")
async def save_chat(
    chat_id: str, body: ChatBody, services: Services = Depends(get_services)
) -> ChatSummary:
    valid_chat_id(chat_id)
    if len(json.dumps(body.messages, ensure_ascii=False)) > MAX_BYTES:
        raise HTTPException(413, "This chat is too long to save.")
    return services.chats.put(chat_id, body, time.time())


@router.delete("/chats/{chat_id}", status_code=204)
async def delete_chat(chat_id: str, services: Services = Depends(get_services)) -> None:
    services.chats.delete(valid_chat_id(chat_id))


@router.post("/eval/run")
async def eval_run(
    spec: CasesFile,
    request: Request,
    workspace: str = Depends(get_workspace),
    services: Services = Depends(get_services),
) -> StreamingResponse:
    """Run a cases file against the caller's library and stream progress, then the report."""
    throttle(services, request, workspace)
    if len(spec.cases) > MAX_EVAL_CASES:
        raise HTTPException(413, f"At most {MAX_EVAL_CASES} cases can be run from the UI.")

    async def stream() -> AsyncIterator[str]:
        events = run_eval(spec, services.retriever, services.engine, services.settings, workspace)
        async for event in events:
            yield sse(event["type"], event)

    return sse_response(stream())
