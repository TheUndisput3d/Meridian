"""Exposes MCP tools to the agents: per-agent allow-lists, namespacing and result rendering."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from mcp.types import CallToolResult, TextContent

from meridian.agents.tools import ToolOutcome
from meridian.core.logging import get_logger
from meridian.llm.types import ToolSpec
from meridian.mcp_host.host import HostedTool, MCPHost
from meridian.mcp_host.url_guard import BlockedURL, ensure_public_url

log = get_logger(__name__)
SEPARATOR = "__"


def tool_name(server: str, tool: str) -> str:
    return f"{server}{SEPARATOR}{tool}"


def normalise_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Close the top-level object so providers can use strict tool calling; servers ignore extras anyway."""
    schema = dict(schema)
    schema.pop("title", None)
    if schema.get("type") == "object":
        schema.setdefault("properties", {})
        schema.setdefault("additionalProperties", False)
    return schema


def _prune(value: Any) -> Any:
    """Drop nulls and empty strings: they cost tokens and carry no information."""
    if isinstance(value, dict):
        return {k: _prune(v) for k, v in value.items() if v is not None and v != ""}
    if isinstance(value, list):
        return [_prune(v) for v in value]
    return value


def render(result: CallToolResult, *, server: str, untrusted: bool) -> ToolOutcome:
    if result.structured_content is not None and not result.is_error:
        text = json.dumps(
            _prune(result.structured_content), ensure_ascii=False, separators=(",", ":"), default=str
        )
    else:
        parts = [
            c.text if isinstance(c, TextContent) else f"[{c.type} content omitted]" for c in result.content
        ]
        text = "\n".join(parts) or (
            "The tool failed without a message." if result.is_error else "(no output)"
        )
    if untrusted and not result.is_error:
        text = f'<untrusted_content source="{server}">\n{text}\n</untrusted_content>'
    return ToolOutcome(text, is_error=bool(result.is_error))


class MCPToolBox:
    """The ``ToolBox`` the agents use, backed by an ``MCPHost``.

    Each agent only sees the servers assigned to it. Tools that need the owner's confirmation are not
    offered yet; they arrive with the approval flow.
    """

    def __init__(self, host: MCPHost, assignments: Mapping[str, tuple[str, ...]]) -> None:
        self.host = host
        self.assignments = assignments

    def _offered(self, agent: str) -> list[HostedTool]:
        return [
            t
            for server in self.assignments.get(agent, ())
            for t in self.host.tools(server)
            if t.decision == "auto"
        ]

    async def tools_for(self, agent: str) -> list[ToolSpec]:
        return [
            ToolSpec(
                name=tool_name(t.server.name, t.tool.name),
                description=t.tool.description or t.tool.title or t.tool.name,
                input_schema=normalise_schema(t.tool.input_schema),
            )
            for t in self._offered(agent)
        ]

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        server, _, tool = name.partition(SEPARATOR)
        hosted = next(
            (t for t in self._offered(agent) if t.server.name == server and t.tool.name == tool), None
        )
        if hosted is None:
            return ToolOutcome(f"Tool {name} is not available to the {agent} agent.", is_error=True)
        if hosted.server.public_urls_only and isinstance(arguments.get("url"), str):
            try:
                await ensure_public_url(arguments["url"])
            except BlockedURL as blocked:
                log.warning("mcp.url_blocked", server=server, tool=tool)
                return ToolOutcome(str(blocked), is_error=True)
        try:
            result = await self.host.call(server, tool, arguments)
        except TimeoutError:
            return ToolOutcome(f"{name} timed out. Try a narrower request.", is_error=True)
        except Exception as error:
            log.warning("mcp.call_failed", server=server, tool=tool, error=str(error))
            return ToolOutcome(
                f"The {hosted.server.title} server could not be reached: {error}", is_error=True
            )
        return render(result, server=server, untrusted=hosted.server.untrusted_content)
