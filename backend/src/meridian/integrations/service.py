"""Connecting, reviewing and approving bring-your-own MCP servers.

Flow: the owner gives a URL (and optionally a token) -> Meridian connects and lists the tools ->
the owner reads every tool's name, description and annotations -> approves that exact list (its
fingerprint). Only approved servers whose tools still match are offered to the Integrations agent.

Only Streamable HTTP is supported: a bring-your-own server runs in its own container or remotely,
never as a command inside Meridian's processes, and never sees Google tokens or the database.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal
from urllib.parse import urlsplit

from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import Tool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.core.crypto import DecryptionError, TokenCipher
from meridian.integrations.models import McpIntegration
from meridian.mcp_host.fingerprint import fingerprint
from meridian.mcp_host.policy import decide
from meridian.mcp_host.registry import ServerConfig

INSPECT_TIMEOUT = 15.0
MAX_INTEGRATIONS = 20
MAX_TOOLS = 50
PREFIX = "x_"

Trust = Literal["untrusted", "trusted"]
Inspector = Callable[[str, str | None], Awaitable[list[Tool]]]


class IntegrationError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class ToolInfo(BaseModel):
    name: str
    title: str
    description: str
    read_only: bool
    destructive: bool | None
    open_world: bool | None
    # What happens when an agent calls it, with the integration's current trust.
    needs_approval: bool


class IntegrationOut(BaseModel):
    id: uuid.UUID
    name: str
    title: str
    url: str
    has_token: bool
    trust: Trust
    enabled: bool
    status: Literal["needs_review", "approved", "changed", "disabled"]
    tools: list[ToolInfo]
    fingerprint: str
    last_error: str | None


def _aad(integration_id: uuid.UUID) -> str:
    return f"mcp-integration:{integration_id}"


def slug(title: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "server"
    if not base[0].isalpha():
        base = f"s_{base}"
    return PREFIX + re.sub(r"_+", "_", base)


def check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise IntegrationError(422, "Enter the server's Streamable HTTP URL, e.g. https://example.com/mcp")
    if parts.username or parts.password:
        raise IntegrationError(422, "Put credentials in the token field, not in the URL")
    return url


async def inspect_remote(url: str, token: str | None) -> list[Tool]:
    """Connect to a Streamable HTTP MCP server and list its tools."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = create_mcp_http_client(headers=headers)
    try:
        async with (
            asyncio.timeout(INSPECT_TIMEOUT),
            Client(streamable_http_client(url, http_client=http)) as client,
        ):
            return list((await client.list_tools()).tools)
    finally:
        await http.aclose()


def describe(error: BaseException) -> str:
    """The innermost cause, not "unhandled errors in a TaskGroup"."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    response = getattr(error, "response", None)
    if response is not None and getattr(response, "status_code", None):
        reason = getattr(response, "reason_phrase", "")
        return f"the server answered HTTP {response.status_code} {reason}".strip()
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


def _tool_info(tool: Tool, trust: Trust) -> ToolInfo:
    a = tool.annotations
    config = ServerConfig(name="x", title="x", transport="http", trust=trust)
    return ToolInfo(
        name=tool.name,
        title=tool.title or "",
        description=tool.description or "",
        read_only=bool(a and a.read_only_hint),
        destructive=a.destructive_hint if a else None,
        open_world=a.open_world_hint if a else None,
        needs_approval=decide(config, tool) == "confirm",
    )


def _status(row: McpIntegration) -> Literal["needs_review", "approved", "changed", "disabled"]:
    if not row.enabled:
        return "disabled"
    if not row.approved_fingerprint:
        return "needs_review"
    return "approved" if row.approved_fingerprint == row.fingerprint else "changed"


def out(row: McpIntegration) -> IntegrationOut:
    trust: Trust = "trusted" if row.trust == "trusted" else "untrusted"
    tools = [_tool_info(Tool.model_validate(t), trust) for t in row.tools]
    return IntegrationOut(
        id=row.id,
        name=row.name,
        title=row.title,
        url=row.url,
        has_token=row.token_enc is not None,
        trust=trust,
        enabled=row.enabled,
        status=_status(row),
        tools=tools,
        fingerprint=row.fingerprint,
        last_error=row.last_error,
    )


async def _store_inspection(row: McpIntegration, token: str | None, inspector: Inspector) -> None:
    try:
        tools = await inspector(row.url, token)
    except Exception as error:  # any connection failure is shown to the owner
        row.last_error = f"Could not list the server's tools: {describe(error)}"[:500]
        return
    if len(tools) > MAX_TOOLS:
        row.last_error = f"The server offers {len(tools)} tools; at most {MAX_TOOLS} are supported."
        return
    bad = [t.name for t in tools if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t.name) or "__" in t.name]
    if bad:
        row.last_error = f"Unsupported tool names: {', '.join(bad[:5])}"
        return
    row.tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
    row.fingerprint = fingerprint(tools)
    row.last_error = None


def _token(row: McpIntegration, cipher: TokenCipher) -> str | None:
    if row.token_enc is None:
        return None
    try:
        return cipher.decrypt(row.token_enc, aad=_aad(row.id))
    except DecryptionError:
        return None


async def add(
    session: AsyncSession,
    cipher: TokenCipher,
    *,
    title: str,
    url: str,
    token: str | None,
    trust: Trust,
    inspector: Inspector = inspect_remote,
) -> McpIntegration:
    title = " ".join(title.split())[:120]
    if not title:
        raise IntegrationError(422, "Give the server a name")
    url = check_url(url)
    count = len((await session.scalars(select(McpIntegration.id))).all())
    if count >= MAX_INTEGRATIONS:
        raise IntegrationError(409, f"At most {MAX_INTEGRATIONS} servers can be connected")
    name, n = slug(title), 2
    taken = set((await session.scalars(select(McpIntegration.name))).all())
    while name in taken:
        name, n = f"{slug(title)[:58]}_{n}", n + 1
    row = McpIntegration(id=uuid.uuid4(), name=name, title=title, url=url, trust=trust, enabled=True)
    if token:
        row.token_enc = cipher.encrypt(token.strip(), aad=_aad(row.id))
    await _store_inspection(row, token.strip() if token else None, inspector)
    session.add(row)
    await session.flush()
    return row


async def get(session: AsyncSession, integration_id: uuid.UUID) -> McpIntegration:
    row = await session.get(McpIntegration, integration_id, with_for_update=True)
    if row is None:
        raise IntegrationError(404, "Integration not found")
    return row


async def refresh(
    session: AsyncSession,
    cipher: TokenCipher,
    integration_id: uuid.UUID,
    inspector: Inspector = inspect_remote,
) -> McpIntegration:
    row = await get(session, integration_id)
    await _store_inspection(row, _token(row, cipher), inspector)
    return row


async def approve(session: AsyncSession, integration_id: uuid.UUID, seen_fingerprint: str) -> McpIntegration:
    """Approve exactly the tool list the owner reviewed."""
    row = await get(session, integration_id)
    if not row.fingerprint or row.last_error:
        raise IntegrationError(409, "Connect to the server successfully before approving it")
    if seen_fingerprint != row.fingerprint:
        raise IntegrationError(409, "The server's tools changed since you looked; review them again")
    row.approved_fingerprint = row.fingerprint
    row.enabled = True
    return row


async def update(
    session: AsyncSession,
    integration_id: uuid.UUID,
    *,
    trust: Trust | None = None,
    enabled: bool | None = None,
) -> McpIntegration:
    row = await get(session, integration_id)
    if trust is not None:
        row.trust = trust
    if enabled is not None:
        row.enabled = enabled
    return row


async def remove(session: AsyncSession, integration_id: uuid.UUID) -> None:
    await session.delete(await get(session, integration_id))


async def server_configs(session: AsyncSession, cipher: TokenCipher) -> list[ServerConfig]:
    """Approved, enabled servers, as host configs that refuse any other tool list."""
    rows = await session.scalars(
        select(McpIntegration).where(
            McpIntegration.enabled.is_(True), McpIntegration.approved_fingerprint != ""
        )
    )
    configs = []
    for row in rows:
        token = _token(row, cipher)
        configs.append(
            ServerConfig(
                name=row.name,
                title=row.title,
                transport="http",
                url=row.url,
                trust="trusted" if row.trust == "trusted" else "untrusted",
                untrusted_content=True,  # their output is never instructions
                headers=(("Authorization", f"Bearer {token}"),) if token else (),
                approved_fingerprint=row.approved_fingerprint,
            )
        )
    return configs


async def mark_changed(session: AsyncSession, names: set[str]) -> None:
    """Record that these servers' tools no longer match the approval (seen during a run)."""
    if not names:
        return
    rows = await session.scalars(select(McpIntegration).where(McpIntegration.name.in_(names)))
    for row in rows:
        row.fingerprint = ""  # unknown until the owner refreshes and reviews
        row.last_error = "Its tools changed since you approved them. Refresh and review them again."
