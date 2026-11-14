"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from meridian import __version__
from meridian.auth.routes import router as auth_router
from meridian.conversations.events import EventHub
from meridian.conversations.routes import router as chat_router
from meridian.core.db import Database
from meridian.core.errors import install_error_handlers
from meridian.core.logging import configure_logging
from meridian.google.routes import internal as google_internal_router
from meridian.google.routes import router as google_router
from meridian.google.vault import GoogleVault
from meridian.settings import Settings, get_settings


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
    *,
    google_http: httpx.AsyncClient | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if google_http is not None and settings.environment != "test":
        raise ValueError("Injecting a Google HTTP client is only allowed in tests")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, json=settings.log_json)
        owned = database is None
        app.state.database = database or Database(
            settings.database_url.get_secret_value(), pool_size=settings.database_pool_size
        )
        app.state.event_hub = EventHub(None if settings.environment == "test" else settings.asyncpg_dsn)
        await app.state.event_hub.start()
        http = google_http or httpx.AsyncClient(timeout=20)
        app.state.google_vault = GoogleVault(
            app.state.database, settings.token_cipher(), settings.google_oauth_client(), http
        )
        try:
            yield
        finally:
            if google_http is None:
                await http.aclose()
            await app.state.event_hub.stop()
            if owned:
                await app.state.database.dispose()

    app = FastAPI(
        title="Meridian API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    install_error_handlers(app)
    app.include_router(auth_router)
    app.include_router(chat_router)
    app.include_router(google_router)
    app.include_router(google_internal_router)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
