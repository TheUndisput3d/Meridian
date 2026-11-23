"""Builds the per-run tool box the agent worker uses."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from meridian.actions.sink import ActionSink
from meridian.agents.specs import SPECIALISTS
from meridian.agents.tools import RunScope, ToolBox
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
    config: Path,
    env: Mapping[str, str],
    *,
    service_token: str | None,
    checks: ReadinessChecks,
    actions: Callable[[RunScope], ActionSink] | None = None,
    internal: Mapping[str, MCPServer] | None = None,
) -> Callable[[RunScope], AbstractAsyncContextManager[ToolBox]]:
    """``actions`` makes the run's action sink; without it, tools needing approval are not offered.
    ``internal`` provides the in-process servers (``transport: internal``) by name."""
    servers = load_servers(config, env)

    @asynccontextmanager
    async def open_toolbox(scope: RunScope) -> AsyncIterator[ToolBox]:
        async with MCPHost(
            await ready_servers(servers, checks), service_token=service_token, in_process=dict(internal or {})
        ) as host:
            yield MCPToolBox(host, ASSIGNMENTS, actions=actions(scope) if actions else None)

    return open_toolbox
