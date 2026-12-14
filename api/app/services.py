"""Wires the pieces together and runs the background jobs: ingest and the expiry sweep.

`make_services` takes the parts that talk to the outside world (embedder, chat chain, vector
store, document folder), so tests pass fakes. `build_services` makes the real ones from
settings and says which variables are missing if it cannot.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import batched
from pathlib import Path

from qdrant_client import AsyncQdrantClient

from app.answer import AnswerEngine
from app.chats import ChatStore
from app.config import PROJECT_ROOT, Settings
from app.docs import DocStore, new_doc_id
from app.embed import Embedder, EmbeddingError, GeminiEmbedder, estimate_tokens
from app.ingest import IngestError, build_chunks, extract_document
from app.isolated import IsolatedCrash, IsolatedTimeout, run_isolated_async
from app.limits import BudgetExceeded, GuestQuota, RateLimiter, ReplayCache, TokenBudget
from app.llm import GEMINI_OPENAI_URL, ChatChain, Provider, providers_from_settings
from app.models import GUEST_WORKSPACE, DocMeta, DocStatus, PageText
from app.retrieve import Retriever
from app.tracing import NoopTracer, Tracer
from app.vectordb import VectorStore, collection_name
from app.vision import (
    ChatPictureReader,
    PictureReader,
    PictureReaderChain,
    PictureResult,
    read_pictures,
)

log = logging.getLogger("doclens")
EMBED_SLICE = 64  # passages per progress step (two Gemini batches)
SAMPLE_PDF = PROJECT_ROOT / "web/public/samples/dc20-compressor-manual.pdf"


class ServicesUnavailable(RuntimeError):
    """A required service is not configured. The message names the missing variables."""


@dataclass
class Services:
    settings: Settings
    docs: DocStore
    store: VectorStore
    embedder: Embedder
    budget: TokenBudget
    retriever: Retriever
    chain: ChatChain
    engine: AnswerEngine
    tracer: Tracer
    ingest_slots: asyncio.Semaphore
    ip_limiter: RateLimiter
    workspace_limiter: RateLimiter
    replay: ReplayCache
    chats: ChatStore
    vision: PictureReader | None  # None: pictures are not read
    guest_quota: GuestQuota


def make_services(
    settings: Settings,
    *,
    docs: DocStore,
    store: VectorStore,
    embedder: Embedder,
    chain: ChatChain,
    tracer: Tracer | None = None,
    budget: TokenBudget | None = None,
    vision: PictureReader | None = None,
) -> Services:
    tracer = tracer or NoopTracer()
    budget = budget or TokenBudget(
        settings.data_dir / "tokens.json", settings.embed_daily_token_cap
    )
    retriever = Retriever(settings, embedder, store, budget)
    rate = (settings.rate_per_minute, settings.rate_burst)
    return Services(
        settings=settings,
        docs=docs,
        store=store,
        embedder=embedder,
        budget=budget,
        retriever=retriever,
        chain=chain,
        engine=AnswerEngine(settings, retriever, chain, docs, tracer),
        tracer=tracer,
        ingest_slots=asyncio.Semaphore(settings.ingest_concurrency),
        ip_limiter=RateLimiter(*rate),
        workspace_limiter=RateLimiter(*rate),
        replay=ReplayCache(),
        chats=ChatStore(settings.data_dir / "chats"),
        vision=vision,
        guest_quota=GuestQuota(
            settings.data_dir / "guests.json",
            settings.guest_daily_per_visitor,
            settings.guest_daily_total,
        ),
    )


def qdrant_client(settings: Settings) -> AsyncQdrantClient:
    """A Qdrant server if QDRANT_URL is set, else embedded storage under data/qdrant.

    Embedded mode keeps a lock on its folder, so only one process can use it at a time.
    """
    if settings.vectordb_mode == "server":
        return AsyncQdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)
    return AsyncQdrantClient(path=str(settings.data_dir / "qdrant"))


def _picture_reader(settings: Settings) -> PictureReader:
    """Gemini, with the key that embeds the text, then a backup for each other key that is set."""
    gemini = Provider("gemini", GEMINI_OPENAI_URL, settings.gemini_api_key, settings.vision_model)
    readers = [ChatPictureReader(gemini, rpm=settings.vision_rpm)]
    keyed = {provider.name: provider for provider in providers_from_settings(settings)}
    for name, model, rpm in (
        ("groq", settings.groq_vision_model, settings.groq_vision_rpm),
        ("openrouter", settings.openrouter_vision_model, 0),  # slow enough not to need it
    ):
        if name in keyed and model:
            readers.append(ChatPictureReader(replace(keyed[name], model=model), rpm=rpm))
    return readers[0] if len(readers) == 1 else PictureReaderChain(readers)


async def build_services(settings: Settings) -> Services:
    missing = settings.missing_for_embeddings()
    if missing:
        raise ServicesUnavailable("Not configured: " + ", ".join(missing))
    embedder = GeminiEmbedder(settings)
    name = collection_name(settings.collection_prefix, embedder.model_id, embedder.dimensions)
    client = qdrant_client(settings)
    store = VectorStore(client, name, embedder.dimensions)
    await store.ensure_collection()
    chain = ChatChain(providers_from_settings(settings), concurrency=settings.llm_concurrency)
    vision = _picture_reader(settings) if settings.read_pictures else None
    return make_services(
        settings,
        docs=DocStore(settings.data_dir / "docs"),
        store=store,
        embedder=embedder,
        chain=chain,
        vision=vision,
    )


def _progress(services: Services, meta: DocMeta, status: DocStatus, progress: float) -> DocMeta:
    updated = meta.model_copy(update={"status": status, "progress": progress})
    services.docs.save(updated)
    return updated


class _Progress:
    """One bar for the text embedding and the picture reading, which run side by side."""

    def __init__(self, services: Services, meta: DocMeta, text_total: int) -> None:
        self.services, self.meta, self.text_total = services, meta, text_total
        self.text_done = self.pictures_total = self.pictures_done = 0
        self.shown = meta.progress

    def _report(self) -> None:
        share = self.text_done / self.text_total
        if self.pictures_total:
            share = (share + self.pictures_done / self.pictures_total) / 2
        self.shown = max(self.shown, 0.1 + 0.8 * share)  # never moves backwards
        self.meta = _progress(self.services, self.meta, "embedding", self.shown)

    def text(self, done: int) -> None:
        self.text_done = done
        self._report()

    def expect_pictures(self, total: int) -> None:
        self.pictures_total = total

    def picture_done(self) -> None:
        self.pictures_done += 1
        self._report()


async def _embed(
    services: Services, texts: list[str], on_slice: Callable[[int], None]
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for part in batched(texts, EMBED_SLICE):  # a slice at a time, so progress moves
        vectors += await services.embedder.embed(list(part))
        on_slice(len(vectors))
    return vectors


async def _read(
    services: Services, meta: DocMeta, path: str, pages: list[PageText], progress: _Progress
) -> PictureResult:
    if services.vision is None:
        return PictureResult()
    settings = services.settings
    return await read_pictures(
        services.vision,
        meta,
        path,
        pages,
        max_pages=settings.vision_max_pages,
        concurrency=settings.vision_concurrency,
        timeout=settings.extract_timeout_seconds,
        chunk_chars=settings.chunk_chars,
        chunk_overlap=settings.chunk_overlap_chars,
        on_found=progress.expect_pictures,
        on_page=progress.picture_done,
    )


def _picture_warnings(result: PictureResult, limit: int) -> list[str]:
    warnings = []
    if result.failed:
        warnings.append(f"Pictures on {len(result.failed)} page(s) could not be read.")
    if result.left_out:
        warnings.append(
            f"Pictures on {result.left_out} more page(s) were not read: "
            f"the limit is {limit} pages per document."
        )
    return warnings


async def ingest_document(services: Services, doc_id: str) -> None:
    """Extract, chunk, embed and index one uploaded PDF. Never raises: failures land in meta."""
    meta = services.docs.get(doc_id)
    path = services.docs.pdf_path(doc_id)
    if meta is None or path is None:
        return
    settings = services.settings
    try:
        async with services.ingest_slots:
            meta = _progress(services, meta, "extracting", 0.1)
            pages = await run_isolated_async(
                extract_document,
                str(path),
                settings.max_pages,
                timeout=settings.extract_timeout_seconds,
            )
            chunks, meta = build_chunks(
                meta, pages, settings.chunk_chars, settings.chunk_overlap_chars
            )
            texts = [chunk.text for chunk in chunks]
            services.budget.charge_ingest(estimate_tokens(texts))
            progress = _Progress(services, _progress(services, meta, "embedding", 0.1), len(texts))
            # The text is embedded while the pictures are read: they use different quotas.
            text_job = asyncio.ensure_future(_embed(services, texts, progress.text))
            picture_job = asyncio.ensure_future(_read(services, meta, str(path), pages, progress))
            try:
                vectors, pictures = await asyncio.gather(text_job, picture_job)
            except BaseException:  # one failed: do not leave the other working on a lost cause
                text_job.cancel()
                picture_job.cancel()
                raise
            if pictures.chunks:
                picture_texts = [chunk.text for chunk in pictures.chunks]
                services.budget.charge_ingest(estimate_tokens(picture_texts))
                vectors += await _embed(services, picture_texts, lambda done: None)
            chunks += pictures.chunks
            meta = progress.meta.model_copy(
                update={
                    "chunks": len(chunks),
                    "picture_pages": pictures.read,
                    "warnings": [
                        *meta.warnings,
                        *_picture_warnings(pictures, settings.vision_max_pages),
                    ],
                }
            )
            await services.store.upsert(chunks, vectors)
        if services.docs.get(doc_id) is None:  # the owner deleted it while it was being indexed
            await services.store.delete_doc(doc_id)
            return
        services.docs.save(meta.model_copy(update={"status": "ready", "progress": 1.0}))
    except (IngestError, BudgetExceeded) as error:
        _fail(services, meta, getattr(error, "message", None) or str(error))
    except IsolatedTimeout:
        _fail(services, meta, "Reading this PDF took too long.")
    except EmbeddingError as error:  # its message is written to be shown, and names the cause
        log.warning("embedding failed for %s: %s", doc_id, error)
        _fail(services, meta, f"Could not index this document: {error}. Try again later.")
    except IsolatedCrash as error:
        log.warning("ingest failed for %s: %s", doc_id, type(error).__name__)
        _fail(services, meta, "This document could not be indexed right now. Try again later.")
    except Exception:
        log.exception("unexpected ingest failure for %s", doc_id)
        _fail(services, meta, "Something went wrong while indexing this document.")


async def ensure_sample(services: Services, pdf: Path = SAMPLE_PDF) -> None:
    """Index the example manual into the guest library, once. A failed copy is tried again."""
    for meta in services.docs.all():
        if meta.workspace_id == GUEST_WORKSPACE:
            if meta.status != "failed":
                return
            await services.store.delete_doc(meta.doc_id)
            services.docs.delete(meta.doc_id)
    meta = DocMeta(
        doc_id=new_doc_id(),
        workspace_id=GUEST_WORKSPACE,
        name=SAMPLE_PDF.name,  # the web app looks for this name to offer its example questions
        created_at=time.time(),
    )
    services.docs.create(meta, pdf.read_bytes())
    await ingest_document(services, meta.doc_id)


def _fail(services: Services, meta: DocMeta, message: str) -> None:
    services.docs.save(meta.model_copy(update={"status": "failed", "error": message}))


async def sweep_expired(services: Services, now: float | None = None) -> int:
    """Delete expired documents from disk and from Qdrant. Returns how many were removed.

    Documents without an expiry date (the default) are never touched.
    """
    now = time.time() if now is None else now
    expired = services.docs.expired(now)
    for meta in expired:
        await services.store.delete_doc(meta.doc_id)
        services.docs.delete(meta.doc_id)
    await services.store.delete_expired(
        now
    )  # points whose folder is already gone, e.g. after a redeploy
    return len(expired)


async def sweep_forever(services: Services) -> None:
    while True:
        await asyncio.sleep(services.settings.sweep_interval_seconds)
        try:
            await sweep_expired(services)
        except Exception:
            log.exception("sweep failed; will retry")


async def fail_interrupted(services: Services) -> int:
    """At startup nothing is being ingested, so any unfinished document was cut off by a restart."""
    count = 0
    for meta in services.docs.all():
        if meta.status in ("queued", "extracting", "embedding"):
            await services.store.delete_doc(meta.doc_id)  # a half-written index would be searchable
            _fail(services, meta, "The server restarted while indexing. Please upload it again.")
            count += 1
    return count
