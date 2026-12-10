"""The scheduled daily brief: a normal agent turn in a fresh conversation, announced by a notification.

Reusing the chat path means the brief gets the same agents, tools, budgets, timeline and approval cards
as asking "what's on my plate today?" by hand.
"""

from __future__ import annotations

from datetime import datetime

from meridian.conversations.models import Conversation
from meridian.conversations.service import ModeUnavailableError, resolve_mode, start_turn
from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob
from meridian.core.logging import get_logger
from meridian.llm.overrides import effective_catalog
from meridian.notifications.service import notify
from meridian.settings import Settings
from meridian.workflows.clock import OwnerClock

log = get_logger(__name__)
BRIEF_JOB = "brief.daily"
BRIEF_PROMPT = (
    "Give me my daily brief for today: my meetings with times, emails from people that are waiting for "
    "my reply, and tasks due today or overdue. Keep it short, grouped under those three headings, and "
    "point out anything that needs me first."
)


class DailyBrief:
    def __init__(self, db: Database, settings: Settings, clock: OwnerClock) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock

    async def __call__(self, job: ClaimedJob) -> None:
        await self.start()

    async def start(self) -> Conversation | None:
        async with self.db.session() as session:
            catalog = await effective_catalog(session)
        try:
            mode_id = resolve_mode(self.settings, None, catalog=catalog)
        except ModeUnavailableError as error:
            log.warning("brief.skipped", reason=error.title)
            return None
        today = datetime.now(await self.clock.zone())
        async with self.db.session() as session:
            conversation = Conversation(title=f"Daily brief · {today:%a %d %b}")
            session.add(conversation)
            await session.flush()
            await start_turn(session, conversation, BRIEF_PROMPT, mode_id)
            notify(
                session,
                kind="brief",
                title=f"Your brief for {today:%A %d %B}",
                body="Meetings, emails waiting for you and tasks due.",
                link=f"/c/{conversation.id}",
            )
        return conversation
