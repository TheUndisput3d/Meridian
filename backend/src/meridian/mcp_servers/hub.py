"""mcp-hub: serves the first-party MCP servers over Streamable HTTP at /mcp/<name>.

Runs as its own process with deliberately little privilege: it has no database credentials, no model
keys and no app secret. Callers must present the internal service token. In demo mode Google is an
in-memory FakeGoogle; in real mode it fetches a short-lived access token per call (added with OAuth).

    python -m meridian.mcp_servers.hub
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Literal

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
from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.common import GoogleSource
from meridian.mcp_servers.contacts import build_contacts_server
from meridian.mcp_servers.gmail import build_gmail_server
from meridian.mcp_servers.tasks import build_tasks_server

log = get_logger(__name__)

Scope = MutableMapping[str, Any]
ASGIApp = Callable[[Scope, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]


class HubSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    mcp_service_token: SecretStr = Field(min_length=32)
    google_mode: Literal["demo", "real"] = "real"
    # Host headers the hub answers to (DNS-rebinding protection).
    mcp_allowed_hosts: list[str] = ["mcp-hub:8100", "localhost:8100", "127.0.0.1:8100"]
    host: str = "0.0.0.0"  # noqa: S104 - listens on the private compose network only
    port: int = 8100
    log_level: str = "INFO"
    log_json: bool = False


def google_source(settings: HubSettings) -> GoogleSource:
    if settings.google_mode == "demo":
        demo = FakeGoogle()

        async def get_demo() -> GoogleClient:
            return demo

        return get_demo

    async def not_connected() -> GoogleClient:
        raise GoogleError("Google is not connected", reconnect=True)

    return not_connected


def build_servers(google: GoogleSource) -> dict[str, MCPServer]:
    return {
        "gmail": build_gmail_server(google),
        "calendar": build_calendar_server(google),
        "contacts": build_contacts_server(google),
        "tasks": build_tasks_server(google),
    }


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
    servers = servers if servers is not None else build_servers(google_source(settings))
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
