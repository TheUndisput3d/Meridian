"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer

from meridian import __version__
from meridian.actions.routes import router as actions_router
from meridian.auth.routes import router as auth_router
from meridian.conversations.events import EventHub
from meridian.conversations.routes import router as chat_router
from meridian.core.db import Database
from meridian.core.errors import install_error_handlers
from meridian.core.logging import configure_logging
from meridian.google.routes import internal as google_internal_router
from meridian.google.routes import router as google_router
from meridian.google.vault import GoogleVault
from meridian.google.workspace import router as workspace_router
from meridian.integrations.routes import router as integrations_router
from meridian.knowledge.embeddings import build_embedder, build_reranker
from meridian.knowledge.routes import router as documents_router
from meridian.llm.routes import router as models_router
from meridian.llm.usage import router as usage_router
from meridian.mcp_host.hub_client import HubClient
from meridian.memory.routes import router as memory_router
from meridian.notifications.routes import router as notifications_router
from meridian.settings import Settings, get_settings


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
    *,
    google_http: httpx.AsyncClient | None = None,
    mcp_in_process: dict[str, MCPServer] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if google_http is not None and settings.environment != "test":
        raise ValueError("Injecting a Google HTTP client is only allowed in tests")
    if mcp_in_process is not None and settings.environment != "test":
        raise ValueError("In-process MCP servers are only allowed in tests")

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
        app.state.hub_client = HubClient(
            settings.mcp_hub_url,
            settings.mcp_service_token.get_secret_value() if settings.mcp_service_token else None,
            in_process=mcp_in_process,
        )
        # Loaded on first search, not at startup, so the API stays small until documents are used.
        app.state.embedder = build_embedder(settings.knowledge_embedder, settings.model_cache_dir)
        app.state.reranker = build_reranker(settings.knowledge_reranker, settings.model_cache_dir)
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
    app.include_router(workspace_router)
    app.include_router(actions_router)
    app.include_router(notifications_router)
    app.include_router(memory_router)
    app.include_router(documents_router)
    app.include_router(integrations_router)
    app.include_router(usage_router)
    app.include_router(models_router)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
