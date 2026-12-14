"""FastAPI application: builds the services at startup and mounts the routes."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.auth import require_user
from app.auth import router as auth_router
from app.config import get_settings
from app.limits import RateLimiter
from app.routes import router
from app.services import (
    Services,
    ServicesUnavailable,
    build_services,
    ensure_sample,
    fail_interrupted,
    sweep_forever,
)

log = logging.getLogger("doclens")


def create_app(services: Services | None = None) -> FastAPI:
    """Pass `services` to run without startup (tests); otherwise they are built from settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sweeper: asyncio.Task[None] | None = None
        if app.state.services is None:
            try:
                app.state.services = await build_services(get_settings())
            except ServicesUnavailable as error:
                app.state.unavailable = str(error)  # /health explains; routes answer 503
                log.warning("%s", error)
        if app.state.services is not None:
            await app.state.services.store.ensure_collection()  # idempotent
            await fail_interrupted(app.state.services)
            sweeper = asyncio.create_task(sweep_forever(app.state.services))
            if app.state.services.settings.guest_enabled:  # in the background: startup stays fast
                app.state.tasks.add(asyncio.create_task(ensure_sample(app.state.services)))
        yield
        if sweeper:
            sweeper.cancel()

    settings = services.settings if services else get_settings()
    # With a login set this is a deployment others can reach, so the API reference is not served.
    app = FastAPI(
        title="DocLens API",
        lifespan=lifespan,
        openapi_url=None if settings.auth_enabled else "/openapi.json",  # /docs and /redoc too
    )
    app.state.services = services
    app.state.settings = settings  # login and CORS read this, so they work without services
    app.state.login_limiter = RateLimiter(per_minute=10, burst=5)
    app.state.unavailable = "Services are not configured."
    app.state.tasks = set()  # running ingest jobs, kept so they are not garbage collected
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,  # the session cookie travels with every request
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["X-Workspace", "Content-Type", "Range"],
        # pdf.js reads these to fetch a PDF in pieces; the client reads Retry-After on a 429.
        expose_headers=["Retry-After", "Content-Range", "Accept-Ranges", "Content-Length"],
    )
    app.include_router(auth_router)
    app.include_router(router, dependencies=[Depends(require_user)])

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        """What is configured and what is not. Presence only, never secret values."""
        live: Services | None = request.app.state.services
        settings = live.settings if live else get_settings()
        return {
            "status": "ok" if live else "degraded",
            "uploads": settings.uploads,
            "auth": "on" if settings.auth_enabled else "off",
            "guest": "on" if settings.guest_enabled else "off",
            "missing": {
                "embeddings": settings.missing_for_embeddings(),
                "chat": settings.missing_for_chat(),
            },
            "vectordb": settings.vectordb_mode,
            # "uncalibrated" means no abstain floor has been measured yet, so the gate never fires.
            "gate": "uncalibrated"
            if settings.dense_gate_floor is None
            else settings.dense_gate_floor,
            "tracing": "off",
            "tokens": {"used": live.budget.used, "cap": live.budget.cap} if live else None,
        }

    return app


app = create_app()
