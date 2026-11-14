"""Stores the owner's Google grant encrypted, and hands out short-lived access tokens."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import DateTime, LargeBinary, String, Text, delete, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.crypto import TokenCipher
from meridian.core.db import Base, Database
from meridian.core.logging import get_logger
from meridian.core.models import CreatedAt, UUIDPrimaryKey, utcnow
from meridian.google.models import GoogleError
from meridian.google.oauth import SCOPES, Grant, OAuthClient, refresh_access_token, revoke

log = get_logger(__name__)
EXPIRY_MARGIN = 120  # refresh access tokens two minutes early


class GoogleAccount(UUIDPrimaryKey, CreatedAt, Base):
    """The connected Google account (Meridian has one owner, so at most one row)."""

    __tablename__ = "google_accounts"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    refresh_token_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # connected | reconnect_needed
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="connected")
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


@dataclass(frozen=True)
class AccountStatus:
    email: str
    scopes: list[str]
    status: str
    connected_at: datetime
    last_error: str | None

    @property
    def missing_scopes(self) -> list[str]:
        return sorted(set(SCOPES) - set(self.scopes) - {"openid"})


def _aad(email: str) -> str:
    return f"google:refresh:{email}"


async def google_connected(db: Database) -> bool:
    """Whether a usable Google grant is stored (cheap; for deciding which tools to offer)."""
    async with db.session() as session:
        status = await session.scalar(select(GoogleAccount.status))
    return status == "connected"


class GoogleVault:
    def __init__(
        self, db: Database, cipher: TokenCipher, client: OAuthClient | None, http: httpx.AsyncClient
    ) -> None:
        self.db = db
        self.cipher = cipher
        self.client = client
        self.http = http
        self._cached: tuple[str, float] | None = None  # (access token, expires at)
        self._lock = asyncio.Lock()

    async def store(self, grant: Grant) -> None:
        """Replace any previous account with this grant."""
        async with self.db.session() as session:
            await session.execute(delete(GoogleAccount))
            session.add(
                GoogleAccount(
                    id=uuid.uuid4(),
                    email=grant.email,
                    scopes=list(grant.scopes),
                    refresh_token_enc=self.cipher.encrypt(grant.refresh_token, aad=_aad(grant.email)),
                    status="connected",
                )
            )
        self._cached = (grant.access_token, time.time() + grant.expires_in - EXPIRY_MARGIN)
        log.info("google.connected", scopes=len(grant.scopes))

    async def status(self) -> AccountStatus | None:
        async with self.db.session() as session:
            account = await session.scalar(select(GoogleAccount))
            if account is None:
                return None
            return AccountStatus(
                account.email, account.scopes, account.status, account.created_at, account.last_error
            )

    async def is_connected(self) -> bool:
        return await google_connected(self.db)

    async def access_token(self) -> tuple[str, float]:
        """A valid access token and its expiry; GoogleError(reconnect=True) if the grant is gone."""
        async with self._lock:
            if self._cached and self._cached[1] > time.time():
                return self._cached
            if self.client is None:
                raise GoogleError("Google OAuth is not configured")
            async with self.db.session() as session:
                account = await session.scalar(select(GoogleAccount))
                if account is None:
                    raise GoogleError("Google is not connected", reconnect=True)
                if account.status != "connected":
                    raise GoogleError("Google needs to be reconnected", reconnect=True)
                refresh_token = self.cipher.decrypt(account.refresh_token_enc, aad=_aad(account.email))
            try:
                token, expires_in = await refresh_access_token(self.http, self.client, refresh_token)
            except GoogleError as error:
                if error.reconnect:
                    await self._mark_reconnect(str(error))
                raise
            self._cached = (token, time.time() + expires_in - EXPIRY_MARGIN)
            return self._cached

    async def _mark_reconnect(self, reason: str) -> None:
        self._cached = None
        async with self.db.session() as session:
            account = await session.scalar(select(GoogleAccount))
            if account is not None:
                account.status = "reconnect_needed"
                account.last_error = reason
                account.updated_at = utcnow()
        log.warning("google.reconnect_needed", reason=reason)

    async def disconnect(self) -> None:
        """Revoke the grant at Google (best effort) and forget it."""
        async with self.db.session() as session:
            account = await session.scalar(select(GoogleAccount))
            if account is None:
                return
            try:
                refresh_token = self.cipher.decrypt(account.refresh_token_enc, aad=_aad(account.email))
                await revoke(self.http, refresh_token)
            except Exception as error:  # still forget it locally
                log.warning("google.revoke_failed", error=type(error).__name__)
            await session.execute(delete(GoogleAccount))
        self._cached = None
        log.info("google.disconnected")
