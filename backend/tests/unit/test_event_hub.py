import asyncio
import time
import uuid

from meridian.conversations.events import EventHub


async def test_a_notification_during_a_read_is_not_lost() -> None:
    hub = EventHub(None)
    hub._conn = object()  # pretend LISTEN is connected, so waits are long rather than polling
    run_id = uuid.uuid4()
    with hub.subscribe(run_id) as subscription:
        subscription.arm()
        # ...the stream reads the events table here, and meanwhile the worker emits an event:
        hub._on_notify(None, 0, "meridian_run_events", str(run_id))
        started = time.monotonic()
        await subscription.wait(15)
        assert time.monotonic() - started < 0.5


async def test_arm_forgets_wakeups_that_were_already_read() -> None:
    hub = EventHub(None)
    hub._conn = object()
    run_id = uuid.uuid4()
    with hub.subscribe(run_id) as subscription:
        hub._on_notify(None, 0, "meridian_run_events", str(run_id))
        subscription.arm()
        started = time.monotonic()
        await subscription.wait(0.2)
        assert time.monotonic() - started >= 0.2


async def test_other_runs_do_not_wake_a_subscription_and_it_unregisters() -> None:
    hub = EventHub(None)
    hub._conn = object()
    run_id = uuid.uuid4()
    with hub.subscribe(run_id) as subscription:
        subscription.arm()
        hub._on_notify(None, 0, "meridian_run_events", str(uuid.uuid4()))
        assert not subscription.event.is_set()
    assert hub._waiters == {}


async def test_without_listen_it_polls_every_second() -> None:
    hub = EventHub(None)
    with hub.subscribe(uuid.uuid4()) as subscription:
        subscription.arm()
        started = time.monotonic()
        await asyncio.wait_for(subscription.wait(15), timeout=3)
        assert time.monotonic() - started < 1.5
