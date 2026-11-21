"""Durable state for background workflows: reply follow-ups and the scheduler's run ledger."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey

FOLLOWUP_STATUSES = ("watching", "replied", "expired", "cancelled")


class FollowUp(UUIDPrimaryKey, CreatedAt, Base):
    """An email Meridian sent that is waiting for a reply (for example, one proposing meeting times)."""

    __tablename__ = "followups"

    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("proposals.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # The message Meridian sent; anything later in the thread from someone else is a reply.
    sent_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    recipients: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    subject: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    # Meeting times offered in the email, if any: a reply choosing one becomes a booking card.
    slots: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    meeting: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="watching", index=True)
    reply: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScheduleRun(Base):
    """One row per scheduled task and period, so a periodic job is enqueued once even with many workers."""

    __tablename__ = "schedule_runs"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    period: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
