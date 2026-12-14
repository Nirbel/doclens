"""Optional sign-in with the email and password named in the settings. No user table.

The session is a cookie that holds an expiry time and an HMAC of it. The key comes from the
account settings, so changing the password signs everyone out, and the server stores nothing.
With no account configured (development, tests) every route is open and `/auth/me` says so.

shortcut: the cookie is not marked Secure (local http), the password is compared as plain text,
and the browser must reach this API from the same site (localhost to localhost). Serve both
over https and store a password hash before this is shown to anyone but its owner.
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
    """Dependency for every route except /health and /auth: 401 without a valid session."""
    settings: Settings = request.app.state.settings
    if settings.auth_enabled and not is_valid_token(
        settings, request.cookies.get(COOKIE), time.time()
    ):
        raise HTTPException(401, "Sign in required.")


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
    response.set_cookie(
        COOKIE,
        make_token(settings, time.time()),
        max_age=settings.session_days * SECONDS_PER_DAY,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",  # behind nginx: what the visitor used
    )
    return {"auth": True, "email": settings.auth_email}


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.get("/me")
async def me(request: Request) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return {"auth": False}
    require_user(request)
    return {"auth": True, "email": settings.auth_email}
