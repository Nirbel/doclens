"""One-account sign-in, and the chat history files behind the sidebar."""

import asyncio
from collections.abc import Callable

import pytest

from app.auth import is_valid_token, make_token
from app.config import Settings
from tests.api_helpers import Api, parse_sse

ACCOUNT = {"auth_email": "owner@example.test", "auth_password": "pw-for-tests"}
LOGIN = {"email": "owner@example.test", "password": "pw-for-tests"}
CHAT = "a" * 32


async def test_without_an_account_nothing_asks_for_a_login(make_api: Callable[..., Api]) -> None:
    api = make_api()
    assert (await api.client.get("/auth/me")).json() == {"auth": False}
    assert (await api.client.get("/chats")).status_code == 200
    assert (await api.client.get("/health")).json()["auth"] == "off"


async def test_the_web_app_flow_works_with_no_login_and_no_workspace_header(
    make_api: Callable[..., Api],
) -> None:
    """What `./run.sh` does before AUTH_EMAIL is set: the browser sends no id and no cookie."""
    api = make_api()
    _, data, _ = api.pdf()
    upload = await api.client.post(
        "/documents", files=[("files", ("manual.pdf", data, "application/pdf"))]
    )
    assert upload.status_code == 202
    doc_id = upload.json()[0]["doc_id"]
    events = parse_sse((await api.client.get(f"/documents/{doc_id}/events")).text)
    assert events[-1][1]["status"] == "ready"
    body = {"message_id": "m" * 12, "question": "how often is the air filter inspected"}
    reply = await api.client.post("/chat", json=body)
    assert [n for n, _ in parse_sse(reply.text)][-1] == "done"
    assert (await api.client.get("/documents")).json()[0]["doc_id"] == doc_id


async def test_every_data_route_needs_the_session_once_an_account_is_set(
    make_api: Callable[..., Api],
) -> None:
    api = make_api(**ACCOUNT)
    for path in ("/documents", "/chats", "/samples", "/auth/me"):
        assert (await api.client.get(path)).status_code == 401, path
    health = await api.client.get("/health")  # stays public: it only says what is configured
    assert health.status_code == 200 and health.json()["auth"] == "on"


async def test_login_opens_the_api_with_no_workspace_header_and_logout_closes_it(
    make_api: Callable[..., Api],
) -> None:
    api = make_api(**ACCOUNT)
    ok = await api.client.post(
        "/auth/login", json={"email": " OWNER@example.test ", "password": LOGIN["password"]}
    )
    assert ok.status_code == 200 and "httponly" in ok.headers["set-cookie"].lower()
    assert (await api.client.get("/auth/me")).json() == {
        "auth": True,
        "email": ACCOUNT["auth_email"],
    }
    assert (await api.client.get("/documents")).json() == []  # the owner's library, no id needed
    assert (await api.client.post("/auth/logout")).status_code == 204
    assert (await api.client.get("/documents")).status_code == 401


@pytest.mark.parametrize(("scheme", "secure"), [("https", True), ("http", False)])
async def test_the_session_cookie_is_https_only_when_the_visitor_came_over_https(
    make_api: Callable[..., Api], scheme: str, secure: bool
) -> None:
    api = make_api(**ACCOUNT)
    ok = await api.client.post(f"{scheme}://test/auth/login", json=LOGIN)
    assert ("secure" in ok.headers["set-cookie"].lower().split("; ")) is secure


async def test_wrong_credentials_are_refused_and_guessing_is_slowed(
    make_api: Callable[..., Api],
) -> None:
    api = make_api(**ACCOUNT)
    wrong_password = {**LOGIN, "password": "nope"}
    wrong_email = {**LOGIN, "email": "someone@else.test"}
    assert (await api.client.post("/auth/login", json=wrong_password)).status_code == 401
    assert (await api.client.post("/auth/login", json=wrong_email)).status_code == 401
    for _ in range(3):
        await api.client.post("/auth/login", json=wrong_password)
    blocked = await api.client.post("/auth/login", json=LOGIN)  # even the right one waits
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) >= 1
    assert (await api.client.get("/auth/me")).status_code == 401


def test_a_session_token_fails_when_expired_tampered_or_for_another_password() -> None:
    settings = Settings(_env_file=None, **ACCOUNT)  # type: ignore[call-arg]
    now = 1_000_000.0
    token = make_token(settings, now)
    assert is_valid_token(settings, token, now + 60)
    assert not is_valid_token(settings, token, now + settings.session_days * 86400 + 1)
    expires, signature = token.split(".")
    assert not is_valid_token(settings, f"{int(expires) + 999}.{signature}", now)
    changed = Settings(_env_file=None, auth_email=ACCOUNT["auth_email"], auth_password="changed")  # type: ignore[call-arg]
    assert not is_valid_token(changed, token, now)
    assert not is_valid_token(settings, None, now)
    assert not is_valid_token(settings, "garbage", now)


async def test_a_chat_can_be_saved_reopened_updated_and_deleted(
    make_api: Callable[..., Api],
) -> None:
    api = make_api()
    body = {"title": "Air filter", "messages": [{"role": "user", "text": "שלום"}]}
    saved = await api.client.put(f"/chats/{CHAT}", json=body)
    assert saved.status_code == 200 and saved.json()["id"] == CHAT
    assert (await api.client.get(f"/chats/{CHAT}")).json()["messages"] == body["messages"]

    await api.client.put(f"/chats/{CHAT}", json={**body, "title": "Renamed"})
    listed = (await api.client.get("/chats")).json()
    assert [chat["title"] for chat in listed] == ["Renamed"]  # saved again, not duplicated

    assert (await api.client.delete(f"/chats/{CHAT}")).status_code == 204
    assert (await api.client.get(f"/chats/{CHAT}")).status_code == 404
    assert (await api.client.get("/chats")).json() == []
    assert (await api.client.delete(f"/chats/{CHAT}")).status_code == 204  # deleting twice is fine


async def test_the_chat_list_is_newest_first(make_api: Callable[..., Api]) -> None:
    api = make_api()
    for chat_id, title in (("1" * 32, "older"), ("2" * 32, "newer")):
        await api.client.put(f"/chats/{chat_id}", json={"title": title, "messages": []})
        await asyncio.sleep(0.02)
    assert [c["title"] for c in (await api.client.get("/chats")).json()] == ["newer", "older"]


async def test_chat_routes_refuse_odd_ids_and_oversized_chats(make_api: Callable[..., Api]) -> None:
    api = make_api()
    empty = {"title": "x", "messages": []}
    assert (await api.client.put("/chats/not-an-id", json=empty)).status_code == 400
    assert (await api.client.get("/chats/..%2F..%2Fsecret")).status_code in (400, 404)
    huge = {"title": "x", "messages": [{"text": "a" * 1_100_000}]}
    assert (await api.client.put(f"/chats/{CHAT}", json=huge)).status_code == 413
    assert (await api.client.get(f"/chats/{CHAT}")).status_code == 404  # nothing was written
