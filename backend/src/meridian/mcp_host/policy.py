"""Decides, from a tool's annotations and its server's trust, whether an agent may call it directly."""

from __future__ import annotations

from typing import Literal

from mcp.types import Tool

from meridian.mcp_host.registry import ServerConfig

Decision = Literal["auto", "confirm"]


def decide(server: ServerConfig, tool: Tool) -> Decision:
    """``auto``: the agent may call it. ``confirm``: it needs the owner's approval of the exact call.

    - Read-only tools are automatic.
    - Private, reversible changes (not destructive, not reaching other people: drafts, tasks, labels)
      are automatic on first-party and trusted servers, and can be undone from the activity log.
    - Everything else needs confirmation: anything outward-facing or destructive, anything without
      annotations, and any non-read-only tool of an untrusted server (whose annotations are only hints).
    """
    a = tool.annotations
    if a is None:
        return "confirm"
    if a.read_only_hint is True:
        return "auto"
    private_and_reversible = a.open_world_hint is False and a.destructive_hint is False
    if private_and_reversible and server.trust in ("first_party", "trusted"):
        return "auto"
    return "confirm"
