"""Provider failover, tolerant JSON, the tracing privacy rule, and the on-disk document store."""

import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.docs import DocStore, new_doc_id
from app.llm import (
    MAX_RETRY_WAIT,
    RETRY_MARGIN,
    ChatChain,
    ChatError,
    Provider,
    is_daily_limit,
    parse_json_object,
    providers_from_settings,
    retry_after,
)
from app.models import PUBLIC_WORKSPACE, DocMeta
from app.tracing import MemoryTracer

MESSAGES = [{"role": "user", "content": "hi"}]


def _reply(content: str | None) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {}})


def _chain(handler, *providers: str) -> ChatChain:  # noqa: ANN001
    chain_providers = [
        Provider(name, f"https://{name}.test/v1", "key", f"{name}-model") for name in providers
    ]
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ChatChain(chain_providers, client, attempts=2, backoff=0.0)


def test_json_is_found_inside_fences_and_chatter() -> None:
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Sure! Here it is: {"a": {"b": 2}} Hope that helps.') == {
        "a": {"b": 2}
    }
    with pytest.raises(ValueError):
        parse_json_object("no json here")
    with pytest.raises(ValueError):
        parse_json_object("[1, 2, 3]")


async def test_first_provider_answers() -> None:
    chain = _chain(lambda r: _reply('{"ok": true}'), "groq", "openrouter")
    reply = await chain.complete_json(MESSAGES)
    assert reply.data == {"ok": True} and reply.provider == "groq"


async def test_rate_limit_falls_through_to_the_next_provider() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429) if "groq" in str(request.url) else _reply('{"from": "backup"}')

    reply = await _chain(handler, "groq", "openrouter").complete_json(MESSAGES)
    assert reply.provider == "openrouter" and reply.data == {"from": "backup"}


async def test_a_429_waits_as_long_as_the_provider_asks_then_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.llm.asyncio.sleep", record)
    replies = [httpx.Response(429, headers={"retry-after": "4"}), _reply('{"ok": true}')]
    reply = await _chain(lambda r: replies.pop(0), "groq").complete_json(MESSAGES)
    assert reply.data == {"ok": True}
    assert waits == [4 + RETRY_MARGIN]


async def test_a_limited_provider_hands_over_at_once_without_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.llm.asyncio.sleep", record)

    def handler(request: httpx.Request) -> httpx.Response:
        if "groq" in str(request.url):
            return httpx.Response(429, headers={"retry-after": "25"})
        return _reply('{"from": "gemini"}')

    reply = await _chain(handler, "groq", "gemini").complete_json(MESSAGES)
    assert reply.provider == "gemini"
    assert waits == []  # the backup answers now; waiting 25 s for Groq would only delay it


async def test_when_every_provider_is_limited_it_waits_for_the_soonest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.llm.asyncio.sleep", record)
    gemini_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "groq" in str(request.url):
            return httpx.Response(429, headers={"retry-after": "20"})
        gemini_calls.append(1)
        if len(gemini_calls) == 1:
            return httpx.Response(429, headers={"retry-after": "5"})
        return _reply('{"ok": true}')

    reply = await _chain(handler, "groq", "gemini").complete_json(MESSAGES)
    assert reply.provider == "gemini"
    assert waits == [5 + RETRY_MARGIN]


def test_providers_come_in_order_and_only_with_a_key() -> None:
    def settings(**keys: str) -> Settings:
        return Settings(_env_file=None, **keys)  # type: ignore[call-arg]

    assert providers_from_settings(settings()) == []
    full = providers_from_settings(
        settings(groq_api_key="g", gemini_api_key="m", openrouter_api_key="o")
    )
    assert [p.name for p in full] == ["groq", "gemini", "openrouter"]
    gemini = full[1]
    assert gemini.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert gemini.model == Settings(_env_file=None).gemini_model  # type: ignore[call-arg]
    assert [p.name for p in providers_from_settings(settings(gemini_api_key="m"))] == ["gemini"]


async def test_a_very_long_wait_is_capped_and_no_wait_follows_the_last_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.llm.asyncio.sleep", record)
    handler = lambda r: httpx.Response(429, headers={"retry-after": "3600"})  # noqa: E731
    with pytest.raises(ChatError, match="HTTP 429"):
        await _chain(handler, "groq").complete_json(MESSAGES)
    assert waits == [MAX_RETRY_WAIT]  # two attempts, one wait between them and none after


async def test_empty_and_unparseable_replies_count_as_failures() -> None:
    replies = {"groq": _reply(""), "openrouter": _reply("not json at all")}
    chain = _chain(
        lambda r: replies["groq" if "groq" in str(r.url) else "openrouter"], "groq", "openrouter"
    )
    with pytest.raises(ChatError, match="groq: empty reply.*openrouter: unusable reply"):
        await chain.complete_json(MESSAGES)


async def test_a_rejected_key_is_not_retried() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(401) if "groq" in str(request.url) else _reply('{"ok": 1}')

    reply = await _chain(handler, "groq", "openrouter").complete_json(MESSAGES)
    assert reply.provider == "openrouter"
    assert sum("groq" in url for url in calls) == 1  # one try, then on to the next provider


async def test_no_providers_is_a_clear_error() -> None:
    with pytest.raises(ChatError, match="no chat provider is configured"):
        await ChatChain([]).complete_json(MESSAGES)


async def test_the_error_message_never_contains_the_key_or_the_prompt() -> None:
    chain = _chain(lambda r: httpx.Response(500), "groq")
    with pytest.raises(ChatError) as error:
        await chain.complete_json([{"role": "user", "content": "SECRET QUESTION"}])
    assert "SECRET" not in str(error.value) and "key" not in str(error.value).replace("keys", "")


def test_text_is_dropped_for_private_documents_and_kept_for_public_ones() -> None:
    tracer = MemoryTracer("public_only")
    with tracer.span("answer", public=False, question="my secret", chunks=3) as span:
        span.set(answer="also secret", score=0.7)
    with tracer.span("answer", public=True, question="open question") as span:
        span.set(answer="open answer")
    private, public = tracer.events
    assert "question" not in private and "answer" not in private
    assert private["chunks"] == 3 and private["score"] == 0.7  # numbers always pass
    assert public["question"] == "open question" and public["answer"] == "open answer"


def test_never_mode_drops_text_even_for_public_documents() -> None:
    tracer = MemoryTracer("never")
    with tracer.span("answer", public=True, question="open question", chunks=1):
        pass
    assert "question" not in tracer.events[0] and tracer.events[0]["chunks"] == 1


def test_a_failing_span_records_the_error_type_and_still_raises() -> None:
    tracer = MemoryTracer()
    with pytest.raises(ZeroDivisionError), tracer.span("stage", public=False):
        1 / 0  # noqa: B018
    assert tracer.events[0]["error"] == "ZeroDivisionError"


def _meta(doc_id: str, workspace: str = "w1", expires: float | None = None) -> DocMeta:
    return DocMeta(
        doc_id=doc_id, workspace_id=workspace, name="a.pdf", created_at=1.0, expires_at=expires
    )


def test_doc_store_round_trip_and_visibility(tmp_path: Path) -> None:
    store = DocStore(tmp_path)
    mine, theirs, sample = new_doc_id(), new_doc_id(), new_doc_id()
    store.create(_meta(mine), b"%PDF-mine")
    store.create(_meta(theirs, "w2"), b"%PDF-theirs")
    store.create(_meta(sample, PUBLIC_WORKSPACE), b"%PDF-sample")
    assert {m.doc_id for m in store.visible_to("w1")} == {mine, sample}
    assert store.can_read(theirs, "w1") is None
    assert store.can_read(sample, "w1") is not None
    assert store.count_owned_by("w1") == 1  # samples do not count against the limit
    assert store.pdf_path(mine).read_bytes() == b"%PDF-mine"  # type: ignore[union-attr]


def test_doc_ids_cannot_escape_the_data_folder(tmp_path: Path) -> None:
    store = DocStore(tmp_path / "data")
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    for bad in ("../secret.txt", "..", "a/b", "", "G" * 32):
        assert store.pdf_path(bad) is None and store.get(bad) is None
        store.delete(bad)  # must not raise or remove anything
    assert secret.exists()


def test_expired_documents_are_listed_and_delete_removes_the_folder(tmp_path: Path) -> None:
    store = DocStore(tmp_path)
    old, fresh, forever = new_doc_id(), new_doc_id(), new_doc_id()
    store.create(_meta(old, expires=100.0), b"%PDF")
    store.create(_meta(fresh, expires=10_000.0), b"%PDF")
    store.create(_meta(forever, PUBLIC_WORKSPACE), b"%PDF")
    assert [m.doc_id for m in store.expired(now=500.0)] == [old]
    store.delete(old)
    assert store.get(old) is None and not (tmp_path / old).exists()


def test_a_corrupt_meta_file_is_skipped_not_fatal(tmp_path: Path) -> None:
    store = DocStore(tmp_path)
    good = new_doc_id()
    store.create(_meta(good), b"%PDF")
    broken = new_doc_id()
    (tmp_path / broken).mkdir()
    (tmp_path / broken / "meta.json").write_text(json.dumps({"not": "meta"}))
    assert [m.doc_id for m in store.all()] == [good]


@pytest.mark.parametrize("wrap", [False, True])
def test_the_delay_google_puts_in_the_body_is_read(wrap: bool) -> None:
    body = {"error": {"details": [{"@type": "x.RetryInfo", "retryDelay": "12s"}]}}
    response = httpx.Response(429, json=[body] if wrap else body)
    assert retry_after(response) == 12 + RETRY_MARGIN


def test_a_per_day_limit_is_told_apart_from_a_per_minute_one() -> None:
    def limited(quota: str) -> httpx.Response:
        details = [{"violations": [{"quotaId": quota}]}]
        return httpx.Response(429, json={"error": {"details": details}})

    assert is_daily_limit(limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    assert not is_daily_limit(limited("GenerateRequestsPerMinutePerProjectPerModel-FreeTier"))
    assert not is_daily_limit(httpx.Response(429, text="slow down"))


@pytest.mark.parametrize(
    ("message", "wait", "daily"),
    [
        ("Rate limit reached on tokens per day (TPD): Limit 200000", "433", True),  # Groq
        ("Rate limit exceeded: free-models-per-day", "", True),  # OpenRouter
        ("Rate limit reached", "3600", True),  # no per-minute window is this long
        ("Rate limit reached on tokens per minute (TPM): Limit 8000", "22", False),
    ],
)
def test_each_provider_words_a_daily_limit_its_own_way(
    message: str, wait: str, daily: bool
) -> None:
    response = httpx.Response(
        429, headers={"retry-after": wait}, json={"error": {"message": message}}
    )
    assert is_daily_limit(response) is daily
