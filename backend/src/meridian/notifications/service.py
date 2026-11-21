from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from meridian.notifications.models import Notification


def notify(session: AsyncSession, *, kind: str, title: str, body: str = "", link: str = "") -> Notification:
    """Add a notification in the caller's transaction."""
    notification = Notification(kind=kind, title=title[:300], body=body[:2000], link=link[:300])
    session.add(notification)
    return notification
