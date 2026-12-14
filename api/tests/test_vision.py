"""Pictures: which pages are picked, how a page is described, and how it joins the index."""

import asyncio
import json
import logging
import tomllib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.ingest import build_picture_chunks, extract_document
from app.llm import RETRY_MARGIN, Provider
from app.models import DocMeta
from app.services import _picture_reader, _Progress
from app.vision import (
    BATCH_PAGES,
    PARK_SECONDS,
    ChatPictureReader,
    PictureReaderChain,
    VisionError,
    VisionQuotaSpent,
    find_picture_pages,
    read_pictures,
    render_pages,
)
from tests.api_helpers import Api
from tests.pdfs import make_picture_pdf

META = DocMeta(doc_id="d" * 32, workspace_id="w1", name="figures.pdf", created_at=0.0)
DESCRIPTION = "Letter V marks the shut-off valve. Letter G marks the pressure gauge beside it."


class FakeReader:
    """Stands in for the vision model: a description or an error per page."""

    def __init__(self, by_page: dict[int, str | Exception]) -> None:
        self.by_page = by_page
        self.calls: list[int] = []
        self.seen: dict[int, tuple[bytes, str]] = {}

    async def describe(self, png: bytes, page: int, page_text: str) -> str:
        self.calls.append(page)
        self.seen[page] = (png[:4], page_text)
        value = self.by_page.get(page, "")
        if isinstance(value, Exception):
            raise value
        return value


def _pdf(tmp_path: Path, extra: int = 0) -> str:
    return str(make_picture_pdf(tmp_path / "figures.pdf", extra))


async def _read(path: str, reader: FakeReader, **overrides: Any):  # noqa: ANN202
    pages = extract_document(path, 50)
    options: dict[str, Any] = {
        "max_pages": 50,
        "concurrency": 2,
        "timeout": 60.0,
        "chunk_chars": 900,
        "chunk_overlap": 130,
    }
    return await read_pictures(reader, META, path, pages, **{**options, **overrides})


# --- which pages -------------------------------------------------------------------------


def test_a_raster_picture_or_a_drawing_is_found_and_text_or_a_table_is_not(tmp_path: Path) -> None:
    assert find_picture_pages(_pdf(tmp_path)) == [3, 4]  # not page 1 (text) or 2 (a table)


def test_pages_are_rendered_as_png_images(tmp_path: Path) -> None:
    images = render_pages(_pdf(tmp_path), [3, 4])
    assert set(images) == {3, 4}
    assert all(png.startswith(b"\x89PNG") for png in images.values())


# --- the model call ----------------------------------------------------------------------


def _reader(
    handler: Callable[[httpx.Request], httpx.Response], name: str = "gemini", **kw: Any
) -> ChatPictureReader:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ChatPictureReader(Provider(name, "https://g.test/v1", "SECRET-KEY", "vis"), client, **kw)


def _counted(calls: list[str], name: str, reply: Callable[[], httpx.Response]) -> ChatPictureReader:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(name)
        return reply()

    return _reader(handler, name)


def _ok(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def _fake_time(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Sleeping moves a fake clock, so waits are exact and the test takes no time."""
    now = [0.0]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr("app.vision.asyncio.sleep", sleep)
    monkeypatch.setattr("app.vision.monotonic", lambda: now[0])
    return waits


def _limited(quota: str = "PerMinute", delay: str = "27s") -> httpx.Response:
    """Gemini's rate-limit reply: the wait is in the body, and there is no Retry-After header."""
    details = [
        {"violations": [{"quotaId": f"GenerateRequests{quota}PerProjectPerModel-FreeTier"}]},
        {"retryDelay": delay},
    ]
    return httpx.Response(429, json=[{"error": {"code": 429, "details": details}}])


async def test_the_reader_sends_the_page_image_and_its_text() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return _ok(f"  {DESCRIPTION}  ")

    text = await _reader(handler).describe(b"\x89PNGdata", 3, "Figure 2 shows the supply line.")
    assert text == DESCRIPTION
    body = sent[0]
    assert body["model"] == "vis"
    prompt, image = body["messages"][0]["content"]
    assert "page 3" in prompt["text"] and "Figure 2 shows the supply line." in prompt["text"]
    assert image["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.mark.parametrize("reply", ["NONE", "none.", " None "])
async def test_none_means_the_page_has_no_picture_worth_indexing(reply: str) -> None:
    assert await _reader(lambda r: _ok(reply)).describe(b"x", 1, "") == ""


async def test_a_429_is_waited_out_and_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = _fake_time(monkeypatch)
    replies = [httpx.Response(429, headers={"retry-after": "4"}), _ok(DESCRIPTION)]
    assert await _reader(lambda r: replies.pop(0)).describe(b"x", 1, "") == DESCRIPTION
    assert waits == [4 + RETRY_MARGIN]


async def test_the_wait_google_puts_in_the_body_is_honoured(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    waits = _fake_time(monkeypatch)
    replies = [_limited(), _ok(DESCRIPTION)]
    with caplog.at_level(logging.WARNING, logger="app.vision"):
        assert await _reader(lambda r: replies.pop(0)).describe(b"x", 7, "") == DESCRIPTION
    assert waits == [27 + RETRY_MARGIN]
    assert "page 7" in caplog.text and "HTTP 429" in caplog.text
    assert "SECRET-KEY" not in caplog.text


async def test_a_page_still_limited_after_several_waits_is_given_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = _fake_time(monkeypatch)
    with pytest.raises(VisionError, match="HTTP 429"):
        await _reader(lambda r: _limited()).describe(b"x", 1, "")
    assert len(waits) == 4  # five tries, a full window apart


async def test_a_spent_daily_quota_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = _fake_time(monkeypatch)
    with pytest.raises(VisionQuotaSpent):
        await _reader(lambda r: _limited("PerDay")).describe(b"x", 1, "")
    assert waits == []


async def test_requests_are_spaced_to_stay_under_the_per_minute_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = _fake_time(monkeypatch)
    reader = _reader(lambda r: _ok(DESCRIPTION), rpm=12)
    for page in (1, 2, 3):
        await reader.describe(b"x", page, "")
    assert waits == [5.0, 5.0]


async def test_a_rejected_request_is_not_retried_and_the_error_hides_the_key() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text="bad image SECRET-KEY")

    with pytest.raises(VisionError) as error:
        await _reader(handler).describe(b"x", 1, "")
    assert len(calls) == 1 and str(error.value) == "HTTP 400"


async def test_a_service_that_keeps_failing_ends_in_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits = _fake_time(monkeypatch)
    with pytest.raises(VisionError, match="HTTP 503"):
        await _reader(lambda r: httpx.Response(503), attempts=2).describe(b"x", 1, "")
    assert waits == [1.0]


# --- backup models -----------------------------------------------------------------------


async def test_a_page_the_first_model_cannot_read_goes_to_the_next(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[str] = []
    chain = PictureReaderChain(
        [
            _counted(calls, "gemini", lambda: httpx.Response(400, text="SECRET-KEY")),
            _counted(calls, "groq", lambda: _ok(DESCRIPTION)),
        ]
    )
    with caplog.at_level(logging.WARNING, logger="app.vision"):
        assert await chain.describe(b"x", 4, "") == DESCRIPTION
        assert await chain.describe(b"x", 5, "") == DESCRIPTION
    assert calls == ["gemini", "groq"] * 2  # one bad page does not put a model aside
    assert "page 4" in caplog.text and "gemini: HTTP 400" in caplog.text
    assert "SECRET-KEY" not in caplog.text


@pytest.mark.parametrize(("quota", "tries"), [("PerDay", 1), ("PerMinute", 5)])
async def test_a_model_out_of_quota_is_put_aside_for_a_while(
    quota: str, tries: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_time(monkeypatch)
    calls: list[str] = []
    chain = PictureReaderChain(
        [
            _counted(calls, "gemini", lambda: _limited(quota)),
            _counted(calls, "groq", lambda: _ok(DESCRIPTION)),
        ]
    )
    await chain.describe(b"x", 1, "")
    await chain.describe(b"x", 2, "")
    assert calls == ["gemini"] * tries + ["groq", "groq"]
    await asyncio.sleep(PARK_SECONDS)  # the fake clock: the model is asked again afterwards
    calls.clear()
    await chain.describe(b"x", 3, "")
    assert calls == ["gemini"] * tries + ["groq"]


async def test_when_every_model_is_put_aside_they_are_still_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_time(monkeypatch)
    calls: list[str] = []
    chain = PictureReaderChain([_counted(calls, "gemini", lambda: _limited("PerDay"))])
    for page in (1, 2):
        with pytest.raises(VisionError, match="gemini: HTTP 429"):
            await chain.describe(b"x", page, "")
    assert calls == ["gemini", "gemini"]


def test_groq_is_paced_to_its_token_limit_and_openrouter_is_not() -> None:
    settings = Settings(
        _env_file=None, gemini_api_key="g", groq_api_key="q", openrouter_api_key="o"
    )
    chain = _picture_reader(settings)
    assert isinstance(chain, PictureReaderChain)
    assert [reader._interval for reader in chain._readers] == [5.0, 30.0, 0.0]


def test_backups_are_added_for_the_keys_that_are_set() -> None:
    def names(**keys: str) -> list[tuple[str, str]]:
        reader = _picture_reader(Settings(_env_file=None, gemini_api_key="g", **keys))
        readers = reader._readers if isinstance(reader, PictureReaderChain) else [reader]
        return [(r.name, r.model) for r in readers]

    gemini = ("gemini", "gemini-3.1-flash-lite")
    assert names(groq_api_key="", openrouter_api_key="") == [gemini]
    assert names(groq_api_key="q", openrouter_api_key="o") == [
        gemini,
        ("groq", "qwen/qwen3.8-27b"),
        ("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
    ]
    assert names(groq_api_key="q", openrouter_api_key="o", groq_vision_model="") == [
        gemini,
        ("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
    ]


# --- passages ----------------------------------------------------------------------------


def test_picture_passages_follow_the_page_text_and_keep_their_ids() -> None:
    first = build_picture_chunks(META, 3, 1000, DESCRIPTION, 900, 130)
    again = build_picture_chunks(META, 3, 1000, DESCRIPTION, 900, 130)
    [chunk] = first
    assert chunk.kind == "picture" and chunk.page == 3 and chunk.text == DESCRIPTION
    assert chunk.char_start >= 1000  # sorts after the page text and never overlaps it
    assert [c.id for c in first] == [c.id for c in again]  # re-indexing replaces, never doubles


def test_a_long_description_is_cut_into_passages_like_page_text() -> None:
    long = " ".join(f"Part {n} sits next to part {n + 1} on the left." for n in range(60))
    chunks = build_picture_chunks(META, 5, 200, long, 900, 130)
    assert len(chunks) > 1 and all(len(c.text) <= 900 for c in chunks)
    assert len({c.id for c in chunks}) == len(chunks)


# --- reading a document ------------------------------------------------------------------


async def test_every_picture_page_is_described_with_its_own_text(tmp_path: Path) -> None:
    reader = FakeReader({3: DESCRIPTION, 4: "A control panel with three buttons and a screen."})
    result = await _read(_pdf(tmp_path), reader)
    assert result.read == [3, 4] and result.failed == [] and result.left_out == 0
    assert [c.page for c in result.chunks] == [3, 4]
    png, text = reader.seen[3]
    assert png == b"\x89PNG" and "Figure 2" in text  # the model sees the page text for context


async def test_a_failed_page_is_reported_and_the_others_still_count(tmp_path: Path) -> None:
    reader = FakeReader({3: DESCRIPTION, 4: VisionError("HTTP 503")})
    result = await _read(_pdf(tmp_path), reader)
    assert result.read == [3] and result.failed == [4]


async def test_a_page_with_no_picture_worth_describing_is_neither_read_nor_failed(
    tmp_path: Path,
) -> None:
    result = await _read(_pdf(tmp_path), FakeReader({3: "", 4: DESCRIPTION}))
    assert result.read == [4] and result.failed == []


async def test_reading_stops_when_the_service_keeps_failing(tmp_path: Path) -> None:
    fails = {page: VisionError("HTTP 429") for page in range(3, 12)}
    reader = FakeReader(dict(fails))
    result = await _read(_pdf(tmp_path, extra=7), reader)  # 9 picture pages in all
    assert result.read == [] and result.failed == list(range(3, 12))
    assert len(reader.calls) <= BATCH_PAGES  # never past the first batch: the rest were skipped


async def test_short_rate_limits_never_abort_the_rest_of_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_time(monkeypatch)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return _limited() if len(calls) % 3 == 0 else _ok(DESCRIPTION)

    result = await _read(_pdf(tmp_path, extra=7), _reader(handler))  # 9 picture pages
    assert result.read == list(range(3, 12)) and result.failed == []


async def test_a_spent_daily_quota_stops_the_whole_document(tmp_path: Path) -> None:
    reader = FakeReader({page: VisionQuotaSpent("HTTP 429") for page in range(3, 12)})
    result = await _read(_pdf(tmp_path, extra=7), reader, concurrency=1)
    assert len(reader.calls) == 1 and result.failed == list(range(3, 12))


async def test_pages_beyond_the_limit_are_left_out_and_counted(tmp_path: Path) -> None:
    reader = FakeReader({3: DESCRIPTION, 4: DESCRIPTION})
    result = await _read(_pdf(tmp_path), reader, max_pages=1)
    assert reader.calls == [3] and result.left_out == 1


# --- the upload pipeline -----------------------------------------------------------------


async def test_the_description_is_indexed_next_to_the_text(
    make_api: Callable[..., Api], new_workspace: Callable[[], str], tmp_path: Path
) -> None:
    api, ws = make_api(), new_workspace()
    api.services.vision = FakeReader({3: DESCRIPTION, 4: "A control panel with three buttons."})
    data = Path(_pdf(tmp_path)).read_bytes()
    [meta] = (await api.upload(ws, ("files", data, "figures.pdf"))).json()
    done = await api.ready(ws, meta["doc_id"])
    assert done["status"] == "ready" and done["picture_pages"] == [3, 4]
    assert await api.services.store.count(meta["doc_id"]) == done["chunks"]
    pages = await api.services.retriever.page_chunks(_scope(ws), [(meta["doc_id"], 3)])
    assert [c.kind for c in pages] == ["text", "picture"]  # reading order: page text, then picture


async def test_a_page_that_could_not_be_read_is_a_warning_not_a_failure(
    make_api: Callable[..., Api], new_workspace: Callable[[], str], tmp_path: Path
) -> None:
    api, ws = make_api(vision_max_pages=1), new_workspace()
    api.services.vision = FakeReader({3: VisionError("HTTP 503")})
    data = Path(_pdf(tmp_path)).read_bytes()
    [meta] = (await api.upload(ws, ("files", data, "figures.pdf"))).json()
    done = await api.ready(ws, meta["doc_id"])
    assert done["status"] == "ready" and done["picture_pages"] == []
    assert "Pictures on 1 page(s) could not be read." in done["warnings"]
    assert any("1 more page(s) were not read" in w for w in done["warnings"])


async def test_without_a_reader_the_document_is_indexed_as_before(
    make_api: Callable[..., Api], new_workspace: Callable[[], str], tmp_path: Path
) -> None:
    api, ws = make_api(), new_workspace()
    assert api.services.vision is None
    data = Path(_pdf(tmp_path)).read_bytes()
    [meta] = (await api.upload(ws, ("files", data, "figures.pdf"))).json()
    done = await api.ready(ws, meta["doc_id"])
    assert done["status"] == "ready" and done["picture_pages"] == [] and done["warnings"] == []


def test_the_progress_bar_never_moves_backwards(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api()
    meta = DocMeta(doc_id=uuid.uuid4().hex, workspace_id="w", name="m.pdf", created_at=0.0)
    api.services.docs.create(meta, b"%PDF-1.4")
    progress = _Progress(api.services, meta.model_copy(update={"progress": 0.1}), 10)
    progress.text(5)
    before = progress.shown
    progress.expect_pictures(4)  # found late: the share of the work that is done drops
    progress.picture_done()
    assert progress.shown >= before


def _scope(workspace: str):  # noqa: ANN202
    from app.models import Scope

    return Scope(workspace_id=workspace)


def test_the_image_library_ships_with_the_server_not_only_with_the_tests() -> None:
    """Pages are rendered through Pillow, and the Docker image installs no development tools."""
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert any(need.startswith("pillow") for need in project["project"]["dependencies"])
    lock = tomllib.loads((Path(__file__).parents[1] / "uv.lock").read_text())
    api = next(package for package in lock["package"] if package["name"] == "doclens-api")
    assert {"name": "pillow"} in api["dependencies"]  # the image installs from the lock
