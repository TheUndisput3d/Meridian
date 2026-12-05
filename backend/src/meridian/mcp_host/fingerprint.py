"""A stable fingerprint of what an MCP server offers, so changes to approved tools are noticed.

Covers each tool's name, title, description, input schema and annotations: everything a model reads
or the host decides on. A server that rewrites a tool description after the owner approved it
("tool poisoning") gets a different fingerprint and is switched off until approved again.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from mcp.types import Tool


def tool_summary(tool: Tool) -> dict[str, Any]:
    annotations = tool.annotations.model_dump(exclude_none=True) if tool.annotations else None
    return {
        "name": tool.name,
        "title": tool.title or "",
        "description": tool.description or "",
        "input_schema": tool.input_schema,
        "annotations": annotations,
    }


def fingerprint(tools: list[Tool]) -> str:
    summaries = sorted((tool_summary(t) for t in tools), key=lambda s: s["name"])
    canonical = json.dumps(summaries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
