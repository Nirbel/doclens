"""Optional sign-in with the email and password named in the settings. No user table.

The session is a cookie that holds an expiry time and an HMAC of it. The key comes from the
account settings, so changing the password signs everyone out, and the server stores nothing.
With no account configured (development, tests) every route is open and `/auth/me` says so.

Guest mode lets a visitor in without the account. The guest cookie is a fixed word, not signed:
anyone may have one by asking, so forging it gains nothing. What it opens is `GUEST_ROUTES`.

The cookie is marked Secure when the visitor came over https, and the browser must reach this
API from the same site.

shortcut: the password is compared as plain text from the environment; store a hash if there is
ever more than one account.
"""

import hashlib
import hmac
import math
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.config import Settings

COOKIE = "doclens_session"
SECONDS_PER_DAY = 86400
GUEST = "guest"
# Everything a guest may call. A route that is not listed is the owner's, including new ones.
GUEST_ROUTES = frozenset(
    {
        ("GET", "/documents"),
        ("GET", "/documents/{doc_id}/file"),
        ("POST", "/chat"),
        ("GET", "/similar"),
    }
)

router = APIRouter(prefix="/auth")


def _sign(settings: Settings, expires: str) -> str:
    material = f"doclens|{settings.auth_email}|{settings.auth_password}"
    key = hashlib.sha256(material.encode()).digest()
    return hmac.new(key, expires.encode(), hashlib.sha256).hexdigest()


def make_token(settings: Settings, now: float) -> str:
    expires = str(int(now + settings.session_days * SECONDS_PER_DAY))
    return f"{expires}.{_sign(settings, expires)}"


def is_valid_token(settings: Settings, token: str | None, now: float) -> bool:
    if not token or "." not in token:
        return False
    expires, signature = token.split(".", 1)
    if not expires.isdigit() or int(expires) < now:
        return False
    return hmac.compare_digest(signature, _sign(settings, expires))


def require_user(request: Request) -> None:
    """Dependency for every route except /health and /auth: 401 without a valid session.

    A guest passes only on `GUEST_ROUTES` (403 elsewhere), marked in `request.state.guest`.
    """
    settings: Settings = request.app.state.settings
    request.state.guest = False
    token = request.cookies.get(COOKIE)
    if not settings.auth_enabled or is_valid_token(settings, token, time.time()):
        return
    if not (settings.guest_enabled and token == GUEST):
        raise HTTPException(401, "Sign in required.")
    if (request.method, request.scope["route"].path) not in GUEST_ROUTES:
        raise HTTPException(403, "Not available to guests.")
    request.state.guest = True


class Credentials(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


def _same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.strip().lower().encode(), expected.strip().lower().encode())


@router.post("/login")
async def login(body: Credentials, request: Request, response: Response) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return {"auth": False}
    ip = request.client.host if request.client else "unknown"
    wait = request.app.state.login_limiter.retry_after(ip)
    if wait > 0:
        raise HTTPException(
            429, "Too many attempts.", headers={"Retry-After": str(math.ceil(wait))}
        )
    # Both comparisons always run, so the response time does not say which one failed.
    email_ok = _same(body.email, settings.auth_email)
    password_ok = hmac.compare_digest(body.password.encode(), settings.auth_password.encode())
    if not (email_ok and password_ok):
        raise HTTPException(401, "Wrong email or password.")
    _set_session(
        request,
        response,
        make_token(settings, time.time()),
        settings.session_days * SECONDS_PER_DAY,
    )
    return {"auth": True, "email": settings.auth_email}


def _set_session(request: Request, response: Response, value: str, max_age: int) -> None:
    response.set_cookie(
        COOKIE,
        value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",  # behind nginx: what the visitor used
    )


@router.post("/guest")
async def enter_as_guest(request: Request, response: Response) -> dict[str, object]:
    if not request.app.state.settings.guest_enabled:
        raise HTTPException(404, "Guest access is off.")
    _set_session(request, response, GUEST, SECONDS_PER_DAY)
    return {"auth": True, "guest": True}


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.get("/me")
async def me(request: Request) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return {"auth": False}
    if settings.guest_enabled and request.cookies.get(COOKIE) == GUEST:
        return {"auth": True, "guest": True}
    require_user(request)
    return {"auth": True, "email": settings.auth_email}
