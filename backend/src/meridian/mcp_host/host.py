"""Connects to the configured MCP servers for the length of one agent run."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import CallToolResult, Tool

from meridian.core.logging import get_logger
from meridian.mcp_host.fingerprint import fingerprint
from meridian.mcp_host.policy import Decision, decide
from meridian.mcp_host.registry import ServerConfig
from meridian.observability.tracing import mark_error, preview, traced

log = get_logger(__name__)
CONNECT_TIMEOUT = 10.0
CALL_TIMEOUT = 60.0


@dataclass(frozen=True)
class HostedTool:
    server: ServerConfig
    tool: Tool
    decision: Decision


class ServerUnavailableError(Exception):
    pass


class MCPHost:
    """Opens one MCP session per server on entry and closes them on exit.

    Sessions are opened sequentially in the entering task (anyio cancel scopes must be exited in the
    task that entered them); afterwards any task can call tools concurrently over them. A server that
    can't be reached is skipped and its tools are simply not offered.
    """

    def __init__(
        self,
        servers: list[ServerConfig],
        *,
        service_token: str | None = None,
        in_process: dict[str, MCPServer] | None = None,
    ) -> None:
        self.servers = {s.name: s for s in servers}
        self._service_token = service_token
        self._in_process = in_process or {}
        self._stack = AsyncExitStack()
        self._clients: dict[str, Client] = {}
        self._tools: dict[str, list[HostedTool]] = {}
        self.unavailable: dict[str, str] = {}
        # Bring-your-own servers whose tools no longer match what the owner approved.
        self.changed: set[str] = set()

    async def __aenter__(self) -> Self:
        await self._stack.__aenter__()
        for server in self.servers.values():
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    client = await self._stack.enter_async_context(self._client(server))
                    listed = await client.list_tools()
            except Exception as error:  # a broken server must not take the run down with it
                self.unavailable[server.name] = f"{type(error).__name__}: {error}"
                log.warning("mcp.server_unavailable", server=server.name, error=self.unavailable[server.name])
                continue
            if server.approved_fingerprint and fingerprint(listed.tools) != server.approved_fingerprint:
                self.unavailable[server.name] = "its tools changed since the owner approved them"
                self.changed.add(server.name)
                log.warning("mcp.server_tools_changed", server=server.name)
                continue
            self._clients[server.name] = client
            self._tools[server.name] = [HostedTool(server, t, decide(server, t)) for t in listed.tools]
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self._stack.__aexit__(exc_type, exc, tb)

    def _client(self, server: ServerConfig) -> Client:
        if server.name in self._in_process:
            return Client(self._in_process[server.name])
        if server.transport == "internal":
            raise ServerUnavailableError(
                f"{server.name} runs in-process, but this process does not provide it"
            )
        if server.transport == "stdio":
            return Client(StdioServerParameters(command=server.command, args=list(server.args)))
        headers = dict(server.headers)
        if server.service_auth and self._service_token:
            headers["Authorization"] = f"Bearer {self._service_token}"
        http = create_mcp_http_client(headers=headers)
        self._stack.push_async_callback(http.aclose)
        return Client(streamable_http_client(server.url, http_client=http))

    def tools(self, server: str) -> list[HostedTool]:
        return self._tools.get(server, [])

    def find(self, server: str, tool: str) -> HostedTool | None:
        return next((t for t in self.tools(server) if t.tool.name == tool), None)

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        client = self._clients.get(server)
        if client is None:
            raise ServerUnavailableError(f"The {server} server is not connected")
        with traced(
            f"tool {server}.{tool}", "TOOL", **{"tool.name": tool, "meridian.mcp.server": server}
        ) as span:
            if (args := preview(arguments)) is not None:
                span.set_attribute("input.value", args)
            async with asyncio.timeout(CALL_TIMEOUT):
                result = await client.call_tool(tool, arguments)
            if result.is_error:
                mark_error(span, "tool returned an error")
            return result
