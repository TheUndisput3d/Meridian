"""One-off MCP tool calls from the API to the hub (the Inbox, Calendar and Tasks screens use this).

The screens read through the same MCP servers as the agents, so there is exactly one code path to
Google, and demo mode shows the same data the agents see.
"""

from __future__ import annotations

import asyncio
from typing import Any

from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import TextContent

from meridian.core.logging import get_logger

log = get_logger(__name__)
CALL_TIMEOUT = 30.0


class HubCallError(Exception):
    def __init__(self, message: str, *, reconnect: bool = False, unreachable: bool = False) -> None:
        super().__init__(message)
        self.reconnect = reconnect
        self.unreachable = unreachable


class HubClient:
    def __init__(
        self, base_url: str, service_token: str | None, *, in_process: dict[str, MCPServer] | None = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.service_token = service_token
        self.in_process = in_process or {}

    def _client(self, server: str) -> tuple[Client, Any]:
        if server in self.in_process:
            return Client(self.in_process[server]), None
        headers = {"Authorization": f"Bearer {self.service_token}"} if self.service_token else {}
        http = create_mcp_http_client(headers=headers)
        return Client(streamable_http_client(f"{self.base_url}/mcp/{server}", http_client=http)), http

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The tool's structured result. Raises HubCallError with the tool's message on failure."""
        client, http = self._client(server)
        try:
            async with asyncio.timeout(CALL_TIMEOUT), client:
                result = await client.call_tool(tool, arguments)
        except HubCallError:
            raise
        except Exception as error:
            log.warning("hub.call_failed", server=server, tool=tool, error=type(error).__name__)
            raise HubCallError("The Google tools service is not reachable", unreachable=True) from error
        finally:
            if http is not None:
                await http.aclose()
        if result.is_error or result.structured_content is None:
            message = (
                " ".join(c.text for c in result.content if isinstance(c, TextContent)) or "Google call failed"
            )
            raise HubCallError(message, reconnect="reconnect Google" in message)
        return result.structured_content
