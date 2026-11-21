"""The notification bell."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update

from meridian.api.deps import CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.core.models import utcnow
from meridian.notifications.models import Notification

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    link: str
    read_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    unread: int
    items: list[NotificationOut]


@router.get("", response_model=NotificationList)
async def list_notifications(
    db: DbSession, _: CurrentUser, limit: Annotated[int, Query(ge=1, le=100)] = 30
) -> NotificationList:
    unread = await db.scalar(
        select(func.count()).select_from(Notification).where(Notification.read_at.is_(None))
    )
    rows = await db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(limit))
    return NotificationList(
        unread=unread or 0, items=[NotificationOut.model_validate(r, from_attributes=True) for r in rows]
    )


@router.post("/{notification_id}/read", status_code=204)
async def mark_read(db: DbSession, _: CurrentUser, notification_id: uuid.UUID) -> None:
    result = await db.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    if result.rowcount == 0 and await db.get(Notification, notification_id) is None:  # type: ignore[attr-defined]
        raise AppError(404, "Notification not found")


@router.post("/read-all", status_code=204)
async def mark_all_read(db: DbSession, _: CurrentUser) -> None:
    await db.execute(update(Notification).where(Notification.read_at.is_(None)).values(read_at=utcnow()))
