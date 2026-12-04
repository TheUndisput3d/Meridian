"""Personal access tokens for the external MCP endpoint. Only a SHA-256 of each token is stored."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import DateTime, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey, utcnow

PREFIX = "mrd_"
MAX_TOKENS = 10


class PersonalToken(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "personal_tokens"

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    # First characters, shown so the owner can tell tokens apart.
    hint: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    hint: str
    created_at: datetime
    last_used_at: datetime | None


class NewToken(TokenOut):
    token: str  # shown once


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def out(row: PersonalToken) -> TokenOut:
    return TokenOut(
        id=row.id, name=row.name, hint=row.hint, created_at=row.created_at, last_used_at=row.last_used_at
    )


class TokenError(Exception):
    pass


async def create(session: AsyncSession, name: str) -> NewToken:
    name = " ".join(name.split())[:80]
    if not name:
        raise TokenError("Give the token a name, e.g. the app that will use it")
    active = (await session.scalars(select(PersonalToken.id).where(PersonalToken.revoked_at.is_(None)))).all()
    if len(active) >= MAX_TOKENS:
        raise TokenError(f"At most {MAX_TOKENS} tokens; revoke one first")
    token = PREFIX + secrets.token_urlsafe(32)
    row = PersonalToken(
        id=uuid.uuid4(), name=name, hint=token[:8], token_hash=_hash(token), created_at=utcnow()
    )
    session.add(row)
    await session.flush()
    return NewToken(**out(row).model_dump(), token=token)


async def active(session: AsyncSession) -> list[TokenOut]:
    rows = await session.scalars(
        select(PersonalToken).where(PersonalToken.revoked_at.is_(None)).order_by(PersonalToken.created_at)
    )
    return [out(r) for r in rows]


async def revoke(session: AsyncSession, token_id: uuid.UUID) -> bool:
    row = await session.get(PersonalToken, token_id)
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = utcnow()
    return True


async def verify(session: AsyncSession, token: str) -> PersonalToken | None:
    """The live token row, with its last use recorded; None for unknown or revoked tokens."""
    if not token.startswith(PREFIX):
        return None
    row = await session.scalar(
        select(PersonalToken).where(
            PersonalToken.token_hash == _hash(token), PersonalToken.revoked_at.is_(None)
        )
    )
    if row is not None:
        row.last_used_at = utcnow()
    return row
