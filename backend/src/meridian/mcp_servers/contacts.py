"""meridian-contacts: find people and resolve a name to the right email address."""

from __future__ import annotations

from datetime import datetime

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from meridian.google.models import Contact
from meridian.mcp_servers.common import READ_ONLY, GoogleSource, google_errors

SOURCE_RANK = {"contacts": 0, "other_contacts": 1, "mail": 2}


class ContactsResult(BaseModel):
    contacts: list[Contact]


class Candidate(BaseModel):
    name: str
    email: str
    organization: str = ""
    source: str
    last_emailed: datetime | None = None


class Resolution(BaseModel):
    candidates: list[Candidate]
    ambiguous: bool
    advice: str


def build_contacts_server(google: GoogleSource) -> MCPServer:
    server = MCPServer(
        "meridian-contacts",
        title="Contacts",
        instructions="Find people in the owner's contacts and recent mail. Never guess an email address.",
    )

    @server.tool(annotations=READ_ONLY)
    async def search_contacts(query: str, limit: int = 10) -> ContactsResult:
        """Search saved contacts and "other contacts" by name, email or organisation."""
        async with google_errors():
            client = await google()
            return ContactsResult(contacts=await client.search_contacts(query, max(1, min(limit, 25))))

    @server.tool(annotations=READ_ONLY)
    async def resolve_person(name: str, hint: str = "") -> Resolution:
        """Work out who the owner means by a name ("Dana", "Sam from Northwind").

        Combines saved contacts, other contacts and people the owner has emailed with recently, and
        says whether the answer is ambiguous. hint: anything that narrows it down, like a company.
        If ambiguous, ask the owner which person they mean, listing the candidates.
        """
        async with google_errors():
            client = await google()
            by_email: dict[str, Candidate] = {}
            for contact in await client.search_contacts(name, 25):
                for email in contact.emails:
                    by_email.setdefault(
                        email.lower(),
                        Candidate(
                            name=contact.name,
                            email=email,
                            organization=contact.organization,
                            source=contact.source,
                        ),
                    )
            first = name.split()[0] if name.split() else name
            for message in await client.search_messages(f"{first} newer_than:6m", 50):
                for person in [message.sender, *message.to, *message.cc]:
                    if first.lower() not in person.name.lower() and first.lower() not in person.email.lower():
                        continue
                    candidate = by_email.setdefault(
                        person.email.lower(),
                        Candidate(name=person.name or person.email, email=person.email, source="mail"),
                    )
                    if candidate.last_emailed is None or message.date > candidate.last_emailed:
                        candidate.last_emailed = message.date
        candidates = list(by_email.values())
        if hint:
            narrowed = [
                c for c in candidates if hint.lower() in f"{c.organization} {c.email} {c.name}".lower()
            ]
            candidates = narrowed or candidates
        candidates.sort(
            key=lambda c: (
                SOURCE_RANK.get(c.source, 3),
                -(c.last_emailed.timestamp() if c.last_emailed else 0),
            )
        )
        people = {c.name.lower() for c in candidates}
        ambiguous = len(people) > 1
        if not candidates:
            advice = "Nobody matched. Ask the owner for the person's email address."
        elif ambiguous:
            advice = "More than one person matches. Ask the owner which one they mean before acting."
        else:
            advice = "One person matches."
        return Resolution(candidates=candidates[:8], ambiguous=ambiguous, advice=advice)

    return server
