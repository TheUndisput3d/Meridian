"""meridian-contacts: find people and resolve a name to the right email address."""

from __future__ import annotations

import re
from datetime import datetime

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from meridian.google.mime import InvalidMessage, check_address
from meridian.google.models import Contact
from meridian.mcp_servers.common import READ_ONLY, GoogleSource, google_errors

SOURCE_RANK = {"contacts": 0, "other_contacts": 1, "mail": 2}
WORD = re.compile(r"\w+")


class ContactsResult(BaseModel):
    contacts: list[Contact]
    note: str = ""


class Candidate(BaseModel):
    name: str
    email: str
    organization: str = ""
    source: str
    last_emailed: datetime | None = None
    last_email: str = ""  # the subject of the newest email exchanged with them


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
        """Search the owner's saved contacts and the people they have written to.

        query: plain words. Each is matched against the names, email addresses and companies, so
        "rita" finds Rita Kapoor and also ritaworks@mail.example. There are no wildcards or
        operators, and none are needed.
        """
        # A model that wants "starts with rita" writes rita*; the star is not part of any name.
        words = " ".join(query.replace("*", " ").replace("%", " ").replace('"', " ").split())
        async with google_errors():
            client = await google()
            contacts = await client.search_contacts(words, max(1, min(limit, 25)))
        note = "" if contacts else f"No name, address or company in the owner's contacts matches {words!r}."
        return ContactsResult(contacts=contacts, note=note)

    @server.tool(annotations=READ_ONLY)
    async def resolve_person(name: str, hint: str = "") -> Resolution:
        """Find the email address for a name ("Dana", "Sam from Northwind").

        Only for a name: an email address you already have, from the owner or from an earlier
        lookup, needs no resolving. Combines saved contacts, other contacts and people the owner has
        emailed with recently. The result says whether more than one person fits the name.
        hint: the owner's own words about which person is meant, when their message has any: a
        company, a surname, or what an email exchanged with them is about. It is matched against
        each person's company, address and the subjects of the emails exchanged with them. Leave it
        empty when the owner said nothing of the kind: words they did not write are not used.
        """
        wanted = name.strip()
        if "@" in wanted:
            try:
                address = check_address(wanted)
            except InvalidMessage as error:
                raise ToolError(
                    f"{wanted!r} looks like an email address but is not a valid one. Tell the owner and "
                    "ask them for the right address."
                ) from error
            async with google_errors():
                client = await google()
                known = [
                    Candidate(name=c.name, email=address, organization=c.organization, source=c.source)
                    for c in await client.search_contacts(address, 5)
                    if address.lower() in (e.lower() for e in c.emails)
                ]
            return Resolution(
                candidates=known[:1] or [Candidate(name=address, email=address, source="given")],
                ambiguous=False,
                advice="This is already an email address. Use it exactly as written.",
            )
        async with google_errors():
            client = await google()
            by_email: dict[str, Candidate] = {}
            subjects: dict[str, list[str]] = {}  # of the emails exchanged with each address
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
                    subjects.setdefault(person.email.lower(), []).append(message.subject)
                    if candidate.last_emailed is None or message.date > candidate.last_emailed:
                        candidate.last_emailed = message.date
                        candidate.last_email = message.subject
        candidates = list(by_email.values())
        if hint:
            # What is known of each candidate, as words: who they are and what was written about.
            described = {
                c.email: set(
                    WORD.findall(
                        " ".join(
                            [c.organization, c.email, c.name, *subjects.get(c.email.lower(), [])]
                        ).lower()
                    )
                )
                for c in candidates
            }
            # A word of the hint that fits none of them says nothing about which one is meant
            # ("email" in "renewal email"); the others all have to fit the same person.
            telling = [w for w in WORD.findall(hint.lower()) if any(w in d for d in described.values())]
            fitting = [c for c in candidates if telling and all(w in described[c.email] for w in telling)]
            candidates = fitting or candidates
        # A full name that is exactly one contact's name means that contact, not everyone who shares
        # the first name.
        exact = [c for c in candidates if c.name.casefold() == wanted.casefold()]
        candidates = exact or candidates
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
            advice = (
                "More than one person fits this name. last_email is the subject of the newest email "
                "exchanged with each of them. If the owner's message says which one is meant (a "
                "company, a surname, what an email of theirs is about), look the person up again with "
                "that as the hint. If nothing in it says which, ask them. If they asked for everyone "
                "who matches, these are the people."
            )
        else:
            advice = "One person matches."
        return Resolution(candidates=candidates[:8], ambiguous=ambiguous, advice=advice)

    return server
