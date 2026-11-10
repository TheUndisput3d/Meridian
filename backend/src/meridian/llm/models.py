"""Usage ledger: one row per model call, reserved before the call and settled after it."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey

USD = Numeric(14, 6)


class UsageEntry(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "usage_ledger"

    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    paid: Mapped[bool] = mapped_column(nullable=False)
    # reserved -> settled. Reserved rows older than the reservation TTL no longer count.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="reserved")
    reserved_usd: Mapped[Decimal] = mapped_column(USD, nullable=False)
    cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
