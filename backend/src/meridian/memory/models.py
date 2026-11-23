"""What Meridian remembers about its owner: a profile, names for people, and facts."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.core.models import CreatedAt, UUIDPrimaryKey, utcnow


class Profile(Base):
    """A single row (id 1). Empty fields fall back to the settings (e.g. OWNER_TIMEZONE)."""

    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    working_start: Mapped[str] = mapped_column(String(5), nullable=False, default="09:00")
    working_end: Mapped[str] = mapped_column(String(5), nullable=False, default="17:30")
    meeting_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    signature: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), default=utcnow, onupdate=utcnow
    )


class ContactAlias(UUIDPrimaryKey, CreatedAt, Base):
    """What the owner calls someone ("my landlord") -> who that is."""

    __tablename__ = "contact_aliases"

    alias: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)  # stored lower-case
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(320), nullable=False)


class Fact(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "facts"

    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="owner")  # owner | agent
