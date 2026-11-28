"""meridian-memory: the owner's profile, names for people, and remembered facts.

Unlike the Google servers in the hub, this one needs the database, so it runs inside the worker and
the API (in-process MCP sessions) rather than in the credential-less hub. It can also be run on its
own over stdio, e.g. for MCP Inspector:

    DATABASE_URL=... python -m meridian.mcp_servers.memory
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.core.db import Database
from meridian.mcp_servers.common import PRIVATE_WRITE, READ_ONLY
from meridian.memory import service
from meridian.memory.service import AliasOut, FactOut, MemoryError, ProfileData


class RecallResult(BaseModel):
    people: list[AliasOut]
    facts: list[FactOut]


class Remembered(BaseModel):
    fact: FactOut


class AliasResult(BaseModel):
    alias: AliasOut


class ProfileChanges(BaseModel):
    """Only the fields to change."""

    name: str | None = None
    timezone: str | None = Field(None, description="IANA timezone, e.g. Europe/London")
    working_start: str | None = Field(None, description="HH:MM, 24-hour, local time")
    working_end: str | None = Field(None, description="HH:MM, 24-hour, local time")
    meeting_minutes: int | None = None
    signature: str | None = Field(None, description="How the owner signs emails, e.g. 'Alex'")


def build_memory_server(db: Database) -> MCPServer:
    server = MCPServer(
        "meridian-memory",
        title="Memory",
        instructions=(
            "The owner's long-term memory. Recall before asking the owner something they may have told "
            "Meridian before. Only remember what the owner asked you to remember or clearly stated about "
            "themselves; never store passwords, codes or other secrets."
        ),
    )

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        try:
            async with db.session() as s:
                yield s
        except MemoryError as error:
            raise ToolError(str(error)) from error

    @server.tool(annotations=READ_ONLY)
    async def get_profile() -> ProfileData:
        """The owner's profile: name, timezone, working hours, default meeting length, email signature."""
        async with session() as s:
            return await service.get_profile(s)

    @server.tool(annotations=READ_ONLY)
    async def recall(query: str, limit: int = 8) -> RecallResult:
        """Look up what Meridian remembers: people by what the owner calls them ("my landlord", "Mum"),
        and facts and preferences ("no meetings on Fridays"). query: a few keywords."""
        async with session() as s:
            found = await service.recall(s, query, max(1, min(limit, 20)))
            return RecallResult(people=found.aliases, facts=found.facts)

    @server.tool(annotations=PRIVATE_WRITE)
    async def remember(fact: str) -> Remembered:
        """Store a fact or preference the owner stated, as one short self-contained sentence in the third
        person, e.g. "Prefers morning meetings." Duplicates are ignored."""
        async with session() as s:
            return Remembered(fact=await service.remember(s, fact, source="agent"))

    @server.tool(annotations=PRIVATE_WRITE)
    async def set_alias(alias: str, email: str, name: str = "") -> AliasResult:
        """Remember who the owner means by a name or role, e.g. alias "my landlord" ->
        email "tom@lettings.example", name "Tom Hale". Replaces an existing alias with the same words."""
        async with session() as s:
            return AliasResult(alias=await service.set_alias(s, alias, email, name))

    @server.tool(annotations=PRIVATE_WRITE)
    async def update_profile(changes: ProfileChanges) -> ProfileData:
        """Change profile fields the owner asked to change (timezone, working hours, signature, ...)."""
        async with session() as s:
            return await service.update_profile(s, changes.model_dump(exclude_none=True))

    return server


def main() -> None:  # pragma: no cover - a thin stdio entry point
    from meridian.settings import get_settings

    settings = get_settings()
    build_memory_server(Database(settings.database_url.get_secret_value())).run("stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
