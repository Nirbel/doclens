"""Guest mode: questions about the example manual only, nothing of the owner's, a daily cap."""

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi.routing import APIRoute

from app.auth import COOKIE, GUEST_ROUTES
from app.limits import GuestQuota
from app.main import create_app
from app.models import GUEST_WORKSPACE, OWNER_WORKSPACE
from app.routes import router
from app.services import SAMPLE_PDF, ensure_sample
from tests.api_helpers import Api
from tests.pdfs import ENGLISH_PAGE, make_pdf
from tests.test_auth_and_chats import ACCOUNT, LOGIN

ON = {**ACCOUNT, "guest_mode": True}
QUESTION = {"question": "how often is the air filter inspected"}


async def enter(api: Api) -> None:
    assert (await api.client.post("/auth/guest")).status_code == 200


async def owner_document(api: Api) -> str:
    """Upload as the owner, then drop the session."""
    await api.client.post("/auth/login", json=LOGIN)
    meta = await api.upload_ready(OWNER_WORKSPACE)
    await api.client.post("/auth/logout")
    return str(meta["doc_id"])


async def seed(api: Api, tmp_path: Path) -> str:
    """The example manual, as startup puts it in the guest library (a one page stand-in)."""
    await ensure_sample(api.services, make_pdf(tmp_path / "sample.pdf", [ENGLISH_PAGE]))
    [meta] = [m for m in api.services.docs.all() if m.workspace_id == GUEST_WORKSPACE]
    assert meta.status == "ready"
    return meta.doc_id


async def ask(api: Api, message_id: str, **extra: object):  # noqa: ANN201
    body = {"message_id": message_id, **QUESTION, **extra}
    return await api.client.post("/chat", json=body)


@pytest.mark.parametrize(
    "settings",
    [ACCOUNT, {"guest_mode": True}],
    ids=["switched off", "no account set"],
)
async def test_there_is_no_guest_unless_it_is_on_and_there_is_an_account(
    make_api: Callable[..., Api], settings: dict[str, object]
) -> None:
    api = make_api(**settings)
    assert (await api.client.post("/auth/guest")).status_code == 404
    assert (await api.client.get("/health")).json()["guest"] == "off"


async def test_a_guest_cookie_is_worthless_when_guest_mode_is_off(
    make_api: Callable[..., Api],
) -> None:
    api = make_api(**ACCOUNT)
    api.client.cookies.set(COOKIE, "guest")
    assert (await api.client.get("/documents")).status_code == 401
    assert (await api.client.get("/auth/me")).status_code == 401


async def test_entering_as_a_guest(make_api: Callable[..., Api]) -> None:
    api = make_api(**ON)
    assert (await api.client.get("/health")).json()["guest"] == "on"
    assert (await api.client.get("/documents")).status_code == 401  # still has to ask to come in
    await enter(api)
    assert (await api.client.get("/auth/me")).json() == {"auth": True, "guest": True}
    assert (await api.client.get("/documents")).status_code == 200


def test_the_list_of_guest_routes_is_short_on_purpose() -> None:
    expected = {
        ("GET", "/documents"),
        ("GET", "/documents/{doc_id}/file"),
        ("POST", "/chat"),
        ("GET", "/similar"),
    }
    assert expected == GUEST_ROUTES


async def test_every_other_route_is_closed_to_guests(make_api: Callable[..., Api]) -> None:
    """Walks the router, so a route added later is closed until someone lists it."""
    api = make_api(**ON)
    await enter(api)
    closed = [
        (method, route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if (method, route.path) not in GUEST_ROUTES
    ]
    assert len(closed) >= 8
    for method, path in closed:
        url = path.replace("{doc_id}", "0" * 32).replace("{chat_id}", "0" * 32)
        response = await api.client.request(method, url)
        assert response.status_code == 403, (method, path, response.status_code)


async def test_a_guest_cannot_reach_the_owners_documents(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON)
    private = await owner_document(api)
    sample = await seed(api, tmp_path)
    await enter(api)
    for extra in ({}, {"headers": {"X-Workspace": OWNER_WORKSPACE}}):
        listed = (await api.client.get("/documents", **extra)).json()
        assert [m["doc_id"] for m in listed] == [sample]
        assert (await api.client.get(f"/documents/{private}/file", **extra)).status_code == 404
    by_query = await api.client.get(f"/documents?w={OWNER_WORKSPACE}")
    assert [m["doc_id"] for m in by_query.json()] == [sample]
    assert (await api.client.get(f"/documents/{sample}/file")).status_code == 200

    assert (await ask(api, "m" * 12, doc_ids=[private])).status_code == 404
    answer = await ask(api, "n" * 12)
    assert answer.status_code == 200 and private not in answer.text and sample in answer.text


async def test_a_guest_cannot_pull_neighbours_of_an_owner_passage(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON)
    private = await owner_document(api)
    await seed(api, tmp_path)
    points, _ = await api.services.store.client.scroll(api.services.store.collection, limit=50)
    [owned] = [str(p.id) for p in points if p.payload and p.payload["doc_id"] == private][:1]
    await enter(api)
    assert (await api.client.get(f"/similar?chunk_id={owned}")).json() == []


async def test_the_owners_search_does_not_pick_up_the_guest_manual(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON)
    private = await owner_document(api)
    sample = await seed(api, tmp_path)
    await api.client.post("/auth/login", json=LOGIN)
    assert sample not in (await api.client.get("/documents")).text
    answer = await ask(api, "o" * 12)
    assert private in answer.text and sample not in answer.text


async def test_each_visitor_gets_a_few_questions_a_day_and_a_retry_is_free(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON, guest_daily_per_visitor=2)
    await seed(api, tmp_path)
    await enter(api)
    assert (await ask(api, "a" * 12)).status_code == 200
    assert (await ask(api, "a" * 12)).status_code == 200  # the same message, replayed
    assert (await ask(api, "b" * 12)).status_code == 200
    spent = len(api.llm_requests)
    blocked = await ask(api, "c" * 12)
    assert blocked.status_code == 429 and blocked.json()["detail"] == "guest_limit"
    assert int(blocked.headers["retry-after"]) >= 1
    assert len(api.llm_requests) == spent  # refused before any model call


async def test_one_noisy_guest_does_not_slow_down_the_others(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON, rate_burst=2, rate_per_minute=1)
    await seed(api, tmp_path)

    async def visitor(address: str) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=create_app(api.services), client=(address, 5000))
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        assert (await client.post("/auth/guest")).status_code == 200
        return client

    async def status(client: httpx.AsyncClient, message_id: str) -> int:
        return (await client.post("/chat", json={"message_id": message_id, **QUESTION})).status_code

    noisy, other = await visitor("10.0.0.1"), await visitor("10.0.0.2")
    assert [await status(noisy, c * 12) for c in "abc"] == [200, 200, 429]
    assert await status(other, "d" * 12) == 200
    await noisy.aclose()
    await other.aclose()


async def test_the_owner_has_no_daily_cap(make_api: Callable[..., Api]) -> None:
    api = make_api(**ON, guest_daily_per_visitor=0, guest_daily_total=0)
    await owner_document(api)
    await api.client.post("/auth/login", json=LOGIN)
    assert (await ask(api, "p" * 12)).status_code == 200


def test_the_total_cap_covers_all_visitors_survives_a_restart_and_resets_daily(
    tmp_path: Path,
) -> None:
    day = ["2026-01-01"]
    path = tmp_path / "guests.json"
    quota = GuestQuota(path, per_visitor=2, total=3, today=lambda: day[0])
    assert [quota.take(ip) for ip in ("a", "a", "a", "b")] == [True, True, False, True]
    assert not quota.take("c")  # the day's total is spent
    restarted = GuestQuota(path, per_visitor=2, total=3, today=lambda: day[0])
    assert not restarted.take("c")
    assert "a" not in path.read_text().replace("date", "")  # no visitor address is stored
    day[0] = "2026-01-02"
    assert restarted.take("a") and quota.take("a")


async def test_the_example_manual_is_indexed_once_and_a_failed_copy_is_replaced(
    make_api: Callable[..., Api], tmp_path: Path
) -> None:
    api = make_api(**ON)
    first = await seed(api, tmp_path)
    assert await seed(api, tmp_path) == first
    meta = api.services.docs.get(first)
    assert meta is not None and meta.expires_at is None
    api.services.docs.save(meta.model_copy(update={"status": "failed"}))
    assert await seed(api, tmp_path) != first


def test_the_shipped_example_manual_is_where_the_server_looks_for_it() -> None:
    assert SAMPLE_PDF.is_file()


@pytest.mark.parametrize(("settings", "status"), [(ACCOUNT, 404), ({}, 200)])
async def test_the_api_reference_is_only_served_without_an_account(
    make_api: Callable[..., Api], settings: dict[str, object], status: int
) -> None:
    api = make_api(**settings)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert (await api.client.get(path)).status_code == status, path
