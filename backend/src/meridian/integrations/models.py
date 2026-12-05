"""Bring-your-own MCP servers: where they are, how far they are trusted, what the owner approved."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, LargeBinary, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey, utcnow


class McpIntegration(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "mcp_integrations"

    # Server name for the agents ("x_" + slug, so it can't shadow a first-party server).
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    # Optional bearer token, AES-GCM encrypted (aad binds it to this integration).
    token_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # untrusted: annotations are only hints, every non-read-only tool needs approval.
    trust: Mapped[str] = mapped_column(String(16), nullable=False, default="untrusted")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # What the server offered when last inspected, and the fingerprint of that list.
    tools: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # The fingerprint the owner approved; empty until approved. Differs from ``fingerprint`` when
    # the server's tools changed since.
    approved_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
