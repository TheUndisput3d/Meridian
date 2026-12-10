import pytest
from pydantic import SecretStr
from sqlalchemy import select

from meridian.conversations.models import ChatMessage, Run
from meridian.core.jobs import Job
from meridian.notifications.models import Notification
from meridian.settings import Settings
from meridian.workflows.brief import BRIEF_PROMPT, DailyBrief
from meridian.workflows.clock import OwnerClock

pytestmark = pytest.mark.integration


async def test_the_brief_is_a_normal_turn_with_a_notification(clean_database) -> None:
    settings = Settings(_env_file=None, environment="test", secret_key=SecretStr("t" * 48))
    clock = OwnerClock(clean_database, None, settings.owner_timezone)
    conversation = await DailyBrief(clean_database, settings, clock).start()
    assert conversation is not None
    assert conversation.title.startswith("Daily brief · ")
    async with clean_database.session() as session:
        [message] = list(await session.scalars(select(ChatMessage)))
        [run] = list(await session.scalars(select(Run)))
        [job] = list(await session.scalars(select(Job)))
        [note] = list(await session.scalars(select(Notification)))
    assert message.content == BRIEF_PROMPT
    assert run.status == "queued"
    assert job.kind == "agent.run"
    assert note.link == f"/c/{conversation.id}"
