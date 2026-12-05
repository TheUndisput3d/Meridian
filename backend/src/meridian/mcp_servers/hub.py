"""mcp-hub: serves the first-party MCP servers over Streamable HTTP at /mcp/<name>.

Runs as its own process with deliberately little privilege: it has no database credentials, no model
keys and no app secret. Callers must present the internal service token. In demo mode Google is an
in-memory FakeGoogle; in real mode it calls Google's REST APIs with a short-lived access token that it
asks the API for (the refresh token never leaves the API's encrypted vault).

    python -m meridian.mcp_servers.hub
"""

from __future__ import annotations

import asyncio
import hmac
import time
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Literal

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from meridian.core.logging import configure_logging, get_logger
from meridian.google.client import GoogleClient
from meridian.google.fake import FakeGoogle
from meridian.google.models import GoogleError
from meridian.google.rest import RestGoogle
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.common import GoogleSource
from meridian.mcp_servers.contacts import build_contacts_server
from meridian.mcp_servers.gmail import build_gmail_server
from meridian.mcp_servers.search import SearchBackend, build_search_server, search_backend
from meridian.mcp_servers.tasks import build_tasks_server

log = get_logger(__name__)

Scope = MutableMapping[str, Any]
ASGIApp = Callable[[Scope, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]


class HubSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    mcp_service_token: SecretStr = Field(min_length=32)
    google_mode: Literal["demo", "real"] = "real"
    # Verifies the owner's approval of outward actions (shared with the API and worker only).
    approval_signing_key: SecretStr | None = None
    # Web search backends: Tavily when it has a key (SearXNG then becomes the fallback), and SearXNG.
    # With neither, the search server is left out.
    tavily_api_key: SecretStr | None = None
    searxng_url: str = ""
    # Where to ask for Google access tokens in real mode.
    api_url: str = "http://api:8000"
    # Host headers the hub answers to (DNS-rebinding protection).
    mcp_allowed_hosts: list[str] = ["mcp-hub:8100", "localhost:8100", "127.0.0.1:8100"]
    host: str = "0.0.0.0"  # noqa: S104 - listens on the private compose network only
    port: int = 8100
    log_level: str = "INFO"
    log_json: bool = False


class ApiTokenProvider:
    """Short-lived Google access tokens from the API's vault, cached until shortly before expiry."""

    def __init__(self, http: httpx.AsyncClient, api_url: str, service_token: str) -> None:
        self._http = http
        self._url = f"{api_url.rstrip('/')}/api/internal/google/access-token"
        self._auth = {"Authorization": f"Bearer {service_token}"}
        self._cached: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    async def __call__(self) -> str:
        async with self._lock:
            if self._cached and self._cached[1] > time.time():
                return self._cached[0]
            try:
                response = await self._http.post(self._url, headers=self._auth, timeout=20)
            except httpx.HTTPError as error:
                raise GoogleError(f"Could not reach the Meridian API: {type(error).__name__}") from error
            if response.status_code == 409:
                raise GoogleError(response.json().get("detail") or "Google is not connected", reconnect=True)
            if response.status_code != 200:
                raise GoogleError(f"Could not get a Google access token (HTTP {response.status_code})")
            body = response.json()
            self._cached = (body["access_token"], float(body["expires_at"]))
            return self._cached[0]


def google_source(settings: HubSettings, http: httpx.AsyncClient | None = None) -> GoogleSource:
    if settings.google_mode == "demo":
        demo = FakeGoogle()

        async def get_demo() -> GoogleClient:
            return demo

        return get_demo

    http = http or httpx.AsyncClient()
    tokens = ApiTokenProvider(http, settings.api_url, settings.mcp_service_token.get_secret_value())
    real = RestGoogle(tokens, http)

    async def get_real() -> GoogleClient:
        return real

    return get_real


def build_servers(
    google: GoogleSource, approvals: ApprovalVerifier | None = None, search: SearchBackend | None = None
) -> dict[str, MCPServer]:
    approvals = approvals or ApprovalVerifier(None)
    servers = {
        "gmail": build_gmail_server(google, approvals),
        "calendar": build_calendar_server(google, approvals),
        "contacts": build_contacts_server(google),
        "tasks": build_tasks_server(google, approvals),
    }
    if search is not None:
        servers["search"] = build_search_server(search)
    return servers


class BearerAuth:
    """Rejects requests without the service token; /healthz stays open for container healthchecks."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] != "/healthz":
            supplied = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(supplied, self.expected):
                await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_hub(settings: HubSettings, servers: dict[str, MCPServer] | None = None) -> ASGIApp:
    if servers is None:
        key = settings.approval_signing_key.get_secret_value() if settings.approval_signing_key else None
        tavily = settings.tavily_api_key.get_secret_value() if settings.tavily_api_key else ""
        search = search_backend(tavily, settings.searxng_url)
        servers = build_servers(google_source(settings), ApprovalVerifier(key), search)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=settings.mcp_allowed_hosts, allowed_origins=[]
    )
    routes: list[Any] = []
    for name, server in servers.items():
        app = server.streamable_http_app(
            streamable_http_path=f"/mcp/{name}",
            transport_security=security,
            stateless_http=True,
            json_response=True,
        )
        routes.extend(app.routes)

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "servers": sorted(servers), "google": settings.google_mode})

    routes.append(Route("/healthz", healthz))

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for server in servers.values():
                await stack.enter_async_context(server.session_manager.run())
            log.info("mcp_hub.started", servers=sorted(servers), google=settings.google_mode)
            yield

    return BearerAuth(
        Starlette(routes=routes, lifespan=lifespan), settings.mcp_service_token.get_secret_value()
    )


def main() -> None:
    settings = HubSettings()  # type: ignore[call-arg]  # fields come from the environment
    configure_logging(settings.log_level, json=settings.log_json)
    uvicorn.run(create_hub(settings), host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":
    main()
