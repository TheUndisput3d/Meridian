"""Owner account and session management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.auth.models import Session, User
from meridian.core.models import utcnow
from meridian.core.security import hash_password, new_token, sha256_hex, verify_password

SESSION_TTL = timedelta(days=14)
# Refresh last_seen_at / expiry at most this often, to avoid a write per request.
TOUCH_INTERVAL = timedelta(minutes=5)


class OwnerAlreadyExistsError(Exception):
    pass


@dataclass(frozen=True)
class IssuedSession:
    token: str
    expires_at: datetime


async def owner_exists(db: AsyncSession) -> bool:
    return bool(await db.scalar(select(func.count()).select_from(User)))


async def create_owner(db: AsyncSession, *, email: str, display_name: str, password: str) -> User:
    """Create the single owner account. Only allowed while no account exists."""
    if await owner_exists(db):
        raise OwnerAlreadyExistsError
    user = User(
        email=email.strip().lower(), display_name=display_name.strip(), password_hash=hash_password(password)
    )
    db.add(user)
    await db.flush()
    return user


async def authenticate(db: AsyncSession, *, email: str, password: str) -> User | None:
    user = await db.scalar(select(User).where(User.email == email.strip().lower()))
    if not verify_password(user.password_hash if user else None, password):
        return None
    return user


async def issue_session(db: AsyncSession, user: User, *, user_agent: str | None) -> IssuedSession:
    token = new_token()
    now = utcnow()
    expires = now + SESSION_TTL
    db.add(
        Session(
            user_id=user.id,
            token_hash=sha256_hex(token),
            expires_at=expires,
            last_seen_at=now,
            user_agent=(user_agent or "")[:400] or None,
        )
    )
    await db.flush()
    return IssuedSession(token=token, expires_at=expires)


async def resolve_session(db: AsyncSession, token: str) -> User | None:
    """Return the user for a live session token, sliding its expiry forward."""
    session = await db.scalar(select(Session).where(Session.token_hash == sha256_hex(token)))
    now = utcnow()
    if session is None or session.expires_at <= now:
        return None
    if now - session.last_seen_at >= TOUCH_INTERVAL:
        session.last_seen_at = now
        session.expires_at = now + SESSION_TTL
    return await db.get(User, session.user_id)


async def revoke_session(db: AsyncSession, token: str) -> None:
    await db.execute(delete(Session).where(Session.token_hash == sha256_hex(token)))
