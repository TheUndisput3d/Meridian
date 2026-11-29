"""Which MCP servers exist, how to reach them, and how far to trust them (config/mcp_servers.yaml)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

Trust = Literal["first_party", "trusted", "untrusted"]

_VAR = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def expand(value: str, env: Mapping[str, str]) -> str:
    """Expand ${VAR} and ${VAR:-default}."""
    return _VAR.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), value)


@dataclass(frozen=True)
class ServerConfig:
    name: str
    title: str
    # internal: built by the worker/API in-process (servers that need the database, like memory).
    transport: Literal["http", "stdio", "internal"]
    url: str = ""
    command: str = ""
    args: tuple[str, ...] = ()
    trust: Trust = "first_party"
    # Results contain text written by third parties (emails, web pages): delimit it as data.
    untrusted_content: bool = False
    # Send the hub's service token (first-party servers on the private network).
    service_auth: bool = False
    # Integrations that must be connected before the server is offered, e.g. ("google",).
    requires: tuple[str, ...] = ()
    # Refuse calls whose "url" argument points at a private or internal address (SSRF guard).
    public_urls_only: bool = False
    # Refuse this server's writes once the run has read text written by others (emails, web pages),
    # so injected instructions can't plant something that lasts (memory, documents).
    no_writes_after_untrusted: bool = False
    # Extra HTTP headers (a bring-your-own server's own token). Never logged.
    headers: tuple[tuple[str, str], ...] = ()
    # Bring-your-own servers: the tools fingerprint the owner approved. A server offering anything
    # else is not connected.
    approved_fingerprint: str = ""

    def __repr__(self) -> str:  # keep header values (tokens) out of logs and tracebacks
        return f"ServerConfig(name={self.name!r}, transport={self.transport!r}, trust={self.trust!r})"


def load_servers(path: Path, env: Mapping[str, str]) -> list[ServerConfig]:
    raw = yaml.safe_load(path.read_text()) or {}
    servers = []
    for name, spec in (raw.get("servers") or {}).items():
        if spec.get("enabled", True) is False:
            continue
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or "__" in name:
            raise ValueError(
                f"MCP server name {name!r} must be lowercase letters, digits and single underscores"
            )
        servers.append(
            ServerConfig(
                name=name,
                title=spec.get("title", name),
                transport=spec["transport"],
                url=expand(spec.get("url", ""), env),
                command=expand(spec.get("command", ""), env),
                args=tuple(expand(str(a), env) for a in spec.get("args", [])),
                trust=spec.get("trust", "first_party"),
                untrusted_content=spec.get("untrusted_content", False),
                service_auth=spec.get("service_auth", False),
                requires=tuple(spec.get("requires", [])),
                public_urls_only=spec.get("public_urls_only", False),
                no_writes_after_untrusted=spec.get("no_writes_after_untrusted", False),
            )
        )
    return servers
