"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from starlette.routing import Route
from starlette.types import ASGIApp

from meridian import __version__
from meridian.actions.routes import router as actions_router
from meridian.auth.routes import router as auth_router
from meridian.conversations.events import EventHub
from meridian.conversations.routes import router as chat_router
from meridian.core.db import Database
from meridian.core.errors import install_error_handlers
from meridian.core.logging import configure_logging
from meridian.evals.routes import router as evals_router
from meridian.external_mcp.routes import router as tokens_router
from meridian.external_mcp.server import PATH as EXTERNAL_PATH
from meridian.external_mcp.server import TokenAuth, build_external_server, external_app
from meridian.google.routes import internal as google_internal_router
from meridian.google.routes import router as google_router
from meridian.google.vault import GoogleVault
from meridian.google.workspace import router as workspace_router
from meridian.integrations.routes import router as integrations_router
from meridian.knowledge.embeddings import build_embedder, build_reranker
from meridian.knowledge.routes import router as documents_router
from meridian.llm.catalog import default_config_dir
from meridian.llm.routes import router as models_router
from meridian.llm.usage import router as usage_router
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.hub_client import HubClient
from meridian.mcp_host.registry import ServerConfig, load_servers
from meridian.mcp_servers.knowledge import build_knowledge_server
from meridian.mcp_servers.memory import build_memory_server
from meridian.memory.routes import router as memory_router
from meridian.notifications.routes import router as notifications_router
from meridian.observability.tracing import setup_tracing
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

    external_endpoint, external_run = (
        _external_mcp(settings, lambda: app, mcp_in_process)
        if settings.external_mcp_enabled
        else (None, None)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, json=settings.log_json)
        setup_tracing("meridian-api", settings.tracing_endpoint, content=settings.tracing_content)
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
        async with AsyncExitStack() as stack:
            if external_run is not None:
                await stack.enter_async_context(external_run())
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
    app.include_router(tokens_router)
    if external_endpoint is not None:
        app.router.routes.append(
            Route(EXTERNAL_PATH, endpoint=TokenAuth(external_endpoint, lambda: app.state.database))
        )
    app.include_router(usage_router)
    app.include_router(models_router)
    app.include_router(evals_router)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app


def _external_mcp(
    settings: Settings, get_app: Callable[[], FastAPI], in_process: dict[str, MCPServer] | None
) -> tuple[ASGIApp, Callable[[], Any]]:
    """The external MCP endpoint over the first-party servers (built lazily: the database comes later)."""
    env = {**settings.provider_env(), "MCP_HUB_URL": settings.mcp_hub_url}
    servers = load_servers(default_config_dir() / "mcp_servers.yaml", env)
    token = settings.mcp_service_token.get_secret_value() if settings.mcp_service_token else None
    internal: dict[str, MCPServer] = {}

    def open_host(chosen: list[ServerConfig]) -> MCPHost:
        state = get_app().state
        if not internal:
            internal.update(in_process or {})
            internal.setdefault("memory", build_memory_server(state.database))
            internal.setdefault(
                "knowledge", build_knowledge_server(state.database, state.embedder, state.reranker)
            )
        return MCPHost(chosen, service_token=token, in_process=internal)

    hosts = [urlsplit(settings.public_base_url).netloc]
    if settings.environment in ("test", "development"):
        hosts.append("testserver")
    return external_app(build_external_server(servers, open_host), hosts)
