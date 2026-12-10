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
INTEGRATIONS_AGENT = "integrations"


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
    extra_servers: Callable[[], Awaitable[list[ServerConfig]]] | None = None,
    on_changed: Callable[[set[str]], Awaitable[None]] | None = None,
) -> Callable[[RunScope], AbstractAsyncContextManager[ToolBox]]:
    """``actions`` makes the run's action sink; without it, tools needing approval are not offered.
    ``internal`` provides the in-process servers (``transport: internal``) by name.
    ``extra_servers`` loads the owner's bring-your-own servers for each run (all go to the
    Integrations agent); ``on_changed`` hears about those whose tools no longer match the approval."""
    servers = load_servers(config, env)

    @asynccontextmanager
    async def open_toolbox(scope: RunScope) -> AsyncIterator[ToolBox]:
        extra = await extra_servers() if extra_servers else []
        assignments = {**ASSIGNMENTS, INTEGRATIONS_AGENT: tuple(s.name for s in extra)}
        async with MCPHost(
            await ready_servers(servers, checks) + extra,
            service_token=service_token,
            in_process=dict(internal or {}),
        ) as host:
            if host.changed and on_changed:
                await on_changed(set(host.changed))
            yield MCPToolBox(
                host,
                assignments,
                actions=actions(scope) if actions else None,
                seen_addresses=scope.seen_addresses,
                cards=scope.cards,
                turn_cards=scope.turn_cards,
            )

    return open_toolbox
