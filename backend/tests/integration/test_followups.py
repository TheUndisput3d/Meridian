"""Hero flow 3: offer times by email, watch for the reply, and have the booking ready."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from meridian.actions.executor import ActionExecutor
from meridian.mcp_host.hub_client import HubClient
from meridian.notifications.models import Notification
from meridian.workflows.clock import OwnerClock
from meridian.workflows.followups import FollowUpWatcher
from meridian.workflows.models import FollowUp, ScheduleRun
from meridian.workflows.scheduler import Schedule, Scheduler

from .support import KEY, approved, job_for, proposals

pytestmark = pytest.mark.integration

PRIYA = "priya@lumen.example"


async def offer_times(api, box, db, *, to: str = "sam@northwind.example"):
    """The mail agent finds slots, then proposes an email offering them, awaiting the reply."""
    async with box() as toolbox:
        found = await toolbox.call(
            "calendar",
            "calendar__find_slots",
            {"attendees": [], "duration_minutes": 30, "start": "2027-01-11", "end": "2027-01-15"},
        )
        assert not found.is_error
        specs = {s.name: s for s in await toolbox.tools_for("mail")}
        assert "await_reply" in specs["gmail__send_email"].input_schema["properties"]
        return await approved(
            api,
            toolbox,
            db,
            args={
                "reply_to_thread_id": "",
                "to": [to],
                "subject": "Time for a sync?",
                "body": "Would Monday 09:00, Tuesday 09:00 or Wednesday 09:00 work?",
                "await_reply": True,
            },
        )


async def test_a_reply_that_picks_a_time_becomes_a_booking_card(
    api_with_hub, box, clean_database, servers, google
) -> None:
    proposal = await offer_times(api_with_hub, box, clean_database)
    assert "await_reply" not in proposal.arguments  # host option: never sent to the server
    hub = HubClient("http://unused", None, in_process=servers)
    await ActionExecutor(clean_database, hub, KEY)(job_for(proposal.id))

    async with clean_database.session() as session:
        [followup] = list(await session.scalars(select(FollowUp)))
    assert followup.status == "watching"
    assert len(followup.slots) == 3

    watcher = FollowUpWatcher(clean_database, hub)
    assert await watcher.check_all() == 0  # no reply yet

    google.add_reply(
        followup.thread_id, "sam@northwind.example", "Tuesday works for me.\n\n> Would Monday..."
    )
    assert await watcher.check_all() == 1
    assert await watcher.check_all() == 0  # handled once

    booking = (await proposals(clean_database))[-1]
    assert booking.tool == "create_event"
    assert booking.status == "pending"
    assert booking.arguments["start"] == followup.slots[1]["start"]
    assert booking.arguments["attendees"] == ["sam@northwind.example"]
    assert booking.untrusted_origin is True  # chosen by someone else's email: the card says so
    async with clean_database.session() as session:
        [note] = list(await session.scalars(select(Notification)))
    assert note.title.startswith("Sam Patel picked Tue")
    assert note.link == "/approvals"

    # The prepared booking is a normal proposal: approving it books the event with the same safeguards.
    response = await api_with_hub.post(
        f"/api/proposals/{booking.id}/approve", json={"version": 1, "arguments_hash": booking.arguments_hash}
    )
    assert response.status_code == 200
    await ActionExecutor(clean_database, hub, KEY)(job_for(booking.id))
    assert (await api_with_hub.get(f"/api/proposals/{booking.id}")).json()["status"] == "succeeded"


async def test_a_vague_reply_only_notifies(api_with_hub, box, clean_database, servers, google) -> None:
    proposal = await offer_times(api_with_hub, box, clean_database)
    hub = HubClient("http://unused", None, in_process=servers)
    await ActionExecutor(clean_database, hub, KEY)(job_for(proposal.id))
    async with clean_database.session() as session:
        [followup] = list(await session.scalars(select(FollowUp)))
    google.add_reply(followup.thread_id, "sam@northwind.example", "Let me check and get back to you.")
    await FollowUpWatcher(clean_database, hub).check_all()

    assert len(await proposals(clean_database)) == 1  # no booking guessed
    notes = (await api_with_hub.get("/api/notifications")).json()
    assert notes["unread"] == 1
    assert notes["items"][0]["title"] == "Sam Patel replied to “Time for a sync?”"
    await api_with_hub.post("/api/notifications/read-all")
    assert (await api_with_hub.get("/api/notifications")).json()["unread"] == 0


async def test_demo_persona_answers_straight_away(api_with_hub, box, clean_database, servers) -> None:
    proposal = await offer_times(api_with_hub, box, clean_database, to=PRIYA)
    hub = HubClient("http://unused", None, in_process=servers)
    await ActionExecutor(clean_database, hub, KEY)(job_for(proposal.id))
    assert await FollowUpWatcher(clean_database, hub).check_all() == 1
    assert (await proposals(clean_database))[-1].arguments["start"].startswith("2027-01-11T09:00")


async def test_scheduler_enqueues_each_period_once(clean_database) -> None:
    from datetime import UTC, datetime, time

    from meridian.core.jobs import Job

    now = datetime(2027, 1, 11, 8, 1, tzinfo=UTC)
    clock = {"now": now}
    schedules = [
        Schedule("followups", "followups.check", every=timedelta(minutes=2)),
        Schedule("brief", "brief.daily", daily_at=time(8, 0)),
    ]
    london = OwnerClock(clean_database, None, "Europe/London").zone
    first = Scheduler(clean_database, schedules, london, clock=lambda: clock["now"])
    second = Scheduler(clean_database, schedules, london, clock=lambda: clock["now"])
    assert sorted(await first.tick()) == ["brief", "followups"]
    assert await second.tick() == []  # another worker, same period
    clock["now"] = now + timedelta(minutes=2)
    assert await first.tick() == ["followups"]  # the brief already ran today
    async with clean_database.session() as session:
        kinds = sorted(j.kind for j in await session.scalars(select(Job)))
        runs = list(await session.scalars(select(ScheduleRun)))
    assert kinds == ["brief.daily", "followups.check", "followups.check"]
    assert len(runs) == 3


async def test_an_email_to_someone_just_offered_slots_awaits_the_reply(box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call(
            "calendar",
            "calendar__find_slots",
            {
                "attendees": ["sam@northwind.example"],
                "duration_minutes": 30,
                "start": "2027-01-11",
                "end": "2027-01-15",
            },
        )
        await toolbox.call(
            "mail",
            "gmail__send_email",
            {"reply_to_thread_id": "", "to": ["sam@northwind.example"], "subject": "Sync?", "body": "Times?"},
        )
        await toolbox.call(
            "mail",
            "gmail__send_email",
            {"reply_to_thread_id": "", "to": ["dana@acme.example"], "subject": "Unrelated", "body": "Hi"},
        )
        await toolbox.call(
            "mail",
            "gmail__send_email",
            {
                "reply_to_thread_id": "",
                "to": ["sam@northwind.example"],
                "subject": "FYI",
                "body": "No reply needed",
                "await_reply": False,
            },
        )
    sam, dana, fyi = await proposals(clean_database)
    assert sam.context["await_reply"] is True
    assert len(sam.context["slots"]) == 3
    assert "await_reply" not in dana.context
    assert "await_reply" not in fyi.context
