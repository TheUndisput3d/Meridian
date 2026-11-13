"""The hub over real HTTP: service-token auth, host checks and tools reachable through MCPHost."""

import asyncio
import socket
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn

from meridian.google.fake import FakeGoogle
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import ServerConfig
from meridian.mcp_host.toolbox import MCPToolBox
from meridian.mcp_servers.hub import HubSettings, build_servers, create_hub

from .conftest import NOW

TOKEN = "t" * 40


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
async def hub_url() -> AsyncIterator[str]:
    port = free_port()
    settings = HubSettings(
        mcp_service_token=TOKEN, google_mode="demo", mcp_allowed_hosts=[f"127.0.0.1:{port}"]
    )
    google = FakeGoogle(now=NOW)

    async def source():
        return google

    app = create_hub(settings, build_servers(source))
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn only exposes a flag
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


def servers(base: str) -> list[ServerConfig]:
    return [
        ServerConfig(name=n, title=n, transport="http", url=f"{base}/mcp/{n}", service_auth=True)
        for n in ("gmail", "calendar", "contacts", "tasks")
    ]


async def test_healthz_is_open_and_everything_else_needs_the_token(hub_url: str) -> None:
    async with httpx.AsyncClient() as client:
        health = await client.get(f"{hub_url}/healthz")
        assert health.json() == {
            "status": "ok",
            "servers": ["calendar", "contacts", "gmail", "tasks"],
            "google": "demo",
        }
        assert (await client.post(f"{hub_url}/mcp/gmail", json={})).status_code == 401
        wrong = await client.post(f"{hub_url}/mcp/gmail", json={}, headers={"Authorization": "Bearer nope"})
        assert wrong.status_code == 401


async def test_unknown_host_headers_are_refused(hub_url: str) -> None:
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{hub_url}/mcp/gmail",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Host": "evil.example",
                "Accept": "application/json, text/event-stream",
            },
        )
    assert response.status_code in (400, 421)


async def test_host_reaches_every_server_with_the_token(hub_url: str) -> None:
    async with MCPHost(servers(hub_url), service_token=TOKEN) as host:
        assert host.unavailable == {}
        box = MCPToolBox(host, {"mail": ("gmail", "contacts")})
        names = [t.name for t in await box.tools_for("mail")]
        assert names == [
            "gmail__search_messages",
            "gmail__get_thread",
            "contacts__search_contacts",
            "contacts__resolve_person",
        ]
        outcome = await box.call("mail", "contacts__resolve_person", {"name": "Sam", "hint": "northwind"})
        assert '"email":"sam@northwind.example"' in outcome.content


async def test_host_without_the_token_gets_no_tools(hub_url: str) -> None:
    async with MCPHost(servers(hub_url), service_token="wrong" * 8) as host:
        assert set(host.unavailable) == {"gmail", "calendar", "contacts", "tasks"}
