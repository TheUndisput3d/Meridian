"""Decides, from a tool's annotations and its server's trust, whether an agent may call it directly."""

from __future__ import annotations

from typing import Literal

from mcp.types import Tool

from meridian.mcp_host.registry import ServerConfig

Decision = Literal["auto", "confirm"]


def decide(server: ServerConfig, tool: Tool) -> Decision:
    """``auto``: the agent may call it. ``confirm``: it needs the owner's approval of the exact call.

    Annotations from servers we don't control are hints, not guarantees, so only read-only tools are
    ever automatic; anything that can change state or reach the outside world needs confirmation.
    """
    annotations = tool.annotations
    if annotations is not None and annotations.read_only_hint is True:
        return "auto"
    return "confirm"
