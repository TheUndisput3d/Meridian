"""Builds the per-run tool box the agent worker uses."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from meridian.agents.specs import SPECIALISTS
from meridian.agents.tools import ToolBox
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import ServerConfig, load_servers
from meridian.mcp_host.toolbox import MCPToolBox

# Integration name -> "is it connected right now?"
ReadinessChecks = Mapping[str, Callable[[], Awaitable[bool]]]

ASSIGNMENTS = {name: spec.servers for name, spec in SPECIALISTS.items()}


async def ready_servers(servers: list[ServerConfig], checks: ReadinessChecks) -> list[ServerConfig]:
    """Servers whose required integrations are connected; others aren't offered to the agents at all."""
    cache: dict[str, bool] = {}
    out = []
    for server in servers:
        for requirement in server.requires:
            if requirement not in cache:
                check = checks.get(requirement)
                cache[requirement] = bool(check and await check())
        if all(cache[r] for r in server.requires):
            out.append(server)
    return out


def mcp_toolbox_factory(
    config: Path, env: Mapping[str, str], *, service_token: str | None, checks: ReadinessChecks
) -> Callable[[], AbstractAsyncContextManager[ToolBox]]:
    servers = load_servers(config, env)

    @asynccontextmanager
    async def open_toolbox() -> AsyncIterator[ToolBox]:
        async with MCPHost(await ready_servers(servers, checks), service_token=service_token) as host:
            yield MCPToolBox(host, ASSIGNMENTS)

    return open_toolbox
