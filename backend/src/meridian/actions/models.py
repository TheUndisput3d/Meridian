"""Proposals (actions waiting for, or after, the owner's decision) and the action log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey, utcnow

# pending → approved → executing → succeeded | failed | unknown
# pending → rejected | expired | replaced (the agent prepared a newer version)
PROPOSAL_STATUSES = (
    "pending",
    "approved",
    "executing",
    "succeeded",
    "failed",
    "unknown",
    "rejected",
    "expired",
    "replaced",
)
OPEN_STATUSES = ("pending", "approved", "executing", "unknown")


class Proposal(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "proposals"

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    agent: Mapped[str] = mapped_column(String(32), nullable=False)
    server: Mapped[str] = mapped_column(String(64), nullable=False)
    tool: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # email | event | event_update | ...
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    arguments_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Read-only context for the card, e.g. the event as it is before a change.
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Proposed after the agent read content written by someone else (an email, a web page).
    untrusted_origin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origin_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Flags from the reviewer (code checks and the reviewer model): [{level, text, by}].
    review: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ActionLog(UUIDPrimaryKey, CreatedAt, Base):
    """Every change Meridian made in the owner's accounts, approved or automatic."""

    __tablename__ = "action_log"

    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("proposals.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    server: Mapped[str] = mapped_column(String(64), nullable=False)
    tool: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)  # succeeded | failed | unknown
    # Ids and links of what changed (never message bodies).
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
