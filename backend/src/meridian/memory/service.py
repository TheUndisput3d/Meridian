"""Reads and writes the owner's memory. Shared by the memory MCP server and the Memory page's API."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.memory.models import ContactAlias, Fact, Profile

MAX_FACTS = 500
MAX_FACT_CHARS = 500
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class MemoryError(ValueError):
    """Bad input the caller (an agent or the owner) can fix."""


class ProfileData(BaseModel):
    name: str = Field(default="", max_length=120)
    timezone: str = Field(
        default="", max_length=64, description="IANA timezone, e.g. Europe/London; empty = default"
    )
    working_start: str = Field(default="09:00", description="HH:MM, local time")
    working_end: str = Field(default="17:30", description="HH:MM, local time")
    meeting_minutes: int = Field(default=30, ge=5, le=480)
    signature: str = Field(default="", max_length=500, description="How the owner signs emails")

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str) -> str:
        if value:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(
                    f"unknown timezone {value!r}; use an IANA name like Europe/London"
                ) from error
        return value

    @field_validator("working_start", "working_end")
    @classmethod
    def _hhmm(cls, value: str) -> str:
        if not HHMM.match(value):
            raise ValueError("use HH:MM, 24-hour")
        return value


class AliasOut(BaseModel):
    id: uuid.UUID
    alias: str
    name: str
    email: str


class FactOut(BaseModel):
    id: uuid.UUID
    text: str
    source: str


@dataclass(frozen=True)
class Recalled:
    aliases: list[AliasOut]
    facts: list[FactOut]


def _alias_out(row: ContactAlias) -> AliasOut:
    return AliasOut(id=row.id, alias=row.alias, name=row.name, email=row.email)


def _fact_out(row: Fact) -> FactOut:
    return FactOut(id=row.id, text=row.text, source=row.source)


async def get_profile(session: AsyncSession) -> ProfileData:
    row = await session.get(Profile, 1)
    if row is None:
        return ProfileData()
    return ProfileData.model_validate(row, from_attributes=True)


async def update_profile(session: AsyncSession, changes: dict[str, object]) -> ProfileData:
    """Apply a partial update; unknown keys are refused rather than ignored."""
    unknown = set(changes) - set(ProfileData.model_fields)
    if unknown:
        raise MemoryError(f"unknown profile field(s): {', '.join(sorted(unknown))}")
    current = await get_profile(session)
    try:
        updated = ProfileData.model_validate(current.model_dump() | changes)
    except ValueError as error:
        raise MemoryError(str(error)) from error
    if updated.working_start >= updated.working_end:
        raise MemoryError("working_start must be before working_end")
    values = updated.model_dump()
    await session.execute(
        insert(Profile).values(id=1, **values).on_conflict_do_update(index_elements=["id"], set_=values)
    )
    return updated


def _clean_alias(alias: str) -> str:
    cleaned = " ".join(alias.lower().split())
    if not cleaned or len(cleaned) > 120:
        raise MemoryError("an alias must be 1-120 characters")
    return cleaned


async def set_alias(session: AsyncSession, alias: str, email: str, name: str = "") -> AliasOut:
    try:
        address = validate_email(email.strip(), check_deliverability=False).normalized
    except EmailNotValidError as error:
        raise MemoryError(f"invalid email address: {error}") from error
    values = {"alias": _clean_alias(alias), "email": address, "name": name.strip()[:200]}
    row = await session.scalar(
        insert(ContactAlias)
        .values(id=uuid.uuid4(), **values)
        .on_conflict_do_update(index_elements=["alias"], set_={"email": address, "name": values["name"]})
        .returning(ContactAlias)
    )
    assert row is not None
    return _alias_out(row)


async def remember(session: AsyncSession, text: str, *, source: str = "owner") -> FactOut:
    text = " ".join(text.split())
    if not text:
        raise MemoryError("nothing to remember")
    if len(text) > MAX_FACT_CHARS:
        raise MemoryError(f"keep a fact under {MAX_FACT_CHARS} characters")
    existing = await session.scalar(select(Fact).where(func.lower(Fact.text) == text.lower()))
    if existing is not None:
        return _fact_out(existing)
    if (await session.scalar(select(func.count()).select_from(Fact)) or 0) >= MAX_FACTS:
        raise MemoryError(f"memory is full ({MAX_FACTS} facts); the owner can remove some on the Memory page")
    fact = Fact(text=text, source=source)
    session.add(fact)
    await session.flush()
    return _fact_out(fact)


async def forget_fact(session: AsyncSession, fact_id: uuid.UUID) -> bool:
    return bool((await session.execute(delete(Fact).where(Fact.id == fact_id))).rowcount)  # type: ignore[attr-defined]


async def delete_alias(session: AsyncSession, alias_id: uuid.UUID) -> bool:
    deleted = await session.execute(delete(ContactAlias).where(ContactAlias.id == alias_id))
    return bool(deleted.rowcount)  # type: ignore[attr-defined]


async def list_all(session: AsyncSession) -> Recalled:
    aliases = await session.scalars(select(ContactAlias).order_by(ContactAlias.alias))
    facts = await session.scalars(select(Fact).order_by(Fact.created_at.desc()))
    return Recalled([_alias_out(a) for a in aliases], [_fact_out(f) for f in facts])


async def recall(session: AsyncSession, query: str, limit: int = 8) -> Recalled:
    """Aliases and facts that match the query by words or by trigram similarity, best first."""
    query = " ".join(query.lower().split())
    if not query:
        return Recalled([], [])
    alias_score = func.greatest(
        func.word_similarity(query, ContactAlias.alias), func.word_similarity(ContactAlias.alias, query)
    )
    aliases = await session.scalars(
        select(ContactAlias).where(alias_score > 0.4).order_by(alias_score.desc()).limit(limit)
    )
    words = func.to_tsvector("english", Fact.text)
    tsquery = func.websearch_to_tsquery("english", query)
    fact_score = func.ts_rank(words, tsquery) + func.word_similarity(query, Fact.text)
    facts = await session.scalars(
        select(Fact)
        .where(or_(words.op("@@")(tsquery), func.word_similarity(query, Fact.text) > 0.5))
        .order_by(fact_score.desc())
        .limit(limit)
    )
    return Recalled([_alias_out(a) for a in aliases], [_fact_out(f) for f in facts])


async def owner_note(
    session: AsyncSession, *, account_name: str = "", max_facts: int = 15, max_aliases: int = 15
) -> str:
    """A short "about the owner" block for the agents' prompts; empty when nothing is known.

    ``account_name``: the name the owner signed up with, used until they save one in their profile.
    Without it an owner who never opened the profile page had no name for the agents, and an email
    written for them was signed "[Owner's First Name]".
    """
    profile = await session.get(Profile, 1)
    lines: list[str] = []
    name = (profile.name if profile is not None else "") or account_name.strip()
    if name:
        lines.append(f"Name: {name}")
    if profile is not None:
        lines.append(
            f"Working hours: {profile.working_start}-{profile.working_end}; "
            f"default meeting length: {profile.meeting_minutes} minutes"
        )
        if profile.signature:
            lines.append(f"Signs emails as: {profile.signature}")
    aliases = (
        await session.scalars(select(ContactAlias).order_by(ContactAlias.alias).limit(max_aliases))
    ).all()
    if aliases:
        lines.append(
            "People: "
            + "; ".join(f'"{a.alias}" = {a.name + " " if a.name else ""}<{a.email}>' for a in aliases)
        )
    facts = (await session.scalars(select(Fact).order_by(Fact.created_at.desc()).limit(max_facts))).all()
    lines.extend(f"- {f.text}" for f in facts)
    return "\n".join(lines)
