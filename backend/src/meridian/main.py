"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from meridian import __version__
from meridian.auth.routes import router as auth_router
from meridian.conversations.events import EventHub
from meridian.conversations.routes import router as chat_router
from meridian.core.db import Database
from meridian.core.errors import install_error_handlers
from meridian.core.logging import configure_logging
from meridian.settings import Settings, get_settings


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, json=settings.log_json)
        owned = database is None
        app.state.database = database or Database(
            settings.database_url.get_secret_value(), pool_size=settings.database_pool_size
        )
        app.state.event_hub = EventHub(None if settings.environment == "test" else settings.asyncpg_dsn)
        await app.state.event_hub.start()
        try:
            yield
        finally:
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

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
