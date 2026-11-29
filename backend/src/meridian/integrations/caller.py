"""Makes an approved call to a bring-your-own MCP server (used by the action executor)."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import TextContent

from meridian.core.crypto import TokenCipher
from meridian.core.db import Database
from meridian.integrations import service
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.hub_client import HubCallError


class IntegrationCaller:
    """Connects to one approved server, checks its tools still match the approval, calls the tool.

    No approval token is sent: third-party servers don't know about them. A failure while connecting
    means nothing was sent ("failed"); a failure during the call leaves the outcome unknown, and the
    executor never retries those automatically.
    """

    def __init__(
        self, db: Database, cipher: TokenCipher, *, in_process: dict[str, MCPServer] | None = None
    ) -> None:
        self.db = db
        self.cipher = cipher
        self.in_process = in_process  # tests: serve these names in-process instead of over HTTP

    @staticmethod
    def handles(server: str) -> bool:
        return server.startswith(service.PREFIX)

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with self.db.session() as session:
            config = next(
                (c for c in await service.server_configs(session, self.cipher) if c.name == server), None
            )
        if config is None:
            raise HubCallError("This integration was removed, switched off or isn't approved any more")
        async with MCPHost([config], in_process=self.in_process) as host:
            if server in host.changed:
                async with self.db.session() as session:
                    await service.mark_changed(session, {server})
                raise HubCallError(
                    "The server's tools changed since you approved them; review it in Settings"
                )
            if server in host.unavailable:
                raise HubCallError(f"Could not connect to {config.title}: {host.unavailable[server]}")
            try:
                result = await host.call(server, tool, arguments)
            except Exception as error:
                raise HubCallError(
                    f"{config.title} did not answer ({type(error).__name__})", unreachable=True
                ) from error
        text = " ".join(c.text for c in result.content if isinstance(c, TextContent))[:4000]
        if result.is_error:
            raise HubCallError(text or f"{config.title} reported an error")
        return result.structured_content or {"text": text}
