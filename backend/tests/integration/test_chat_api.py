import uuid

import pytest
from sqlalchemy import select

from meridian.conversations.events import RunRecorder
from meridian.conversations.models import Run, RunEvent
from meridian.core.jobs import Job

pytestmark = pytest.mark.integration


async def new_conversation(client) -> str:
    response = await client.post("/api/conversations", json={})
    assert response.status_code == 201
    return response.json()["id"]


async def test_modes_without_keys_default_to_open_local(authed_client) -> None:
    body = (await authed_client.get("/api/modes")).json()
    assert body["default"] == "open-local"
    modes = {m["id"]: m for m in body["modes"]}
    assert modes["open-local"]["available"]
    assert modes["open-local"]["strategy"] == "scaffolded"
    assert not modes["claude-max"]["available"]
    assert "ANTHROPIC_API_KEY" in modes["claude-max"]["unavailable_reason"]
    assert modes["claude-max"]["models"]["orchestrator"] == "Claude Opus 5.5"


async def test_modes_reflect_configured_keys(authed_client, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    body = (await authed_client.get("/api/modes")).json()
    assert body["default"] == "claude-balanced"


async def test_sending_a_message_creates_message_run_and_job_atomically(
    authed_client, clean_database
) -> None:
    conversation_id = await new_conversation(authed_client)
    response = await authed_client.post(
        f"/api/conversations/{conversation_id}/messages", json={"content": "What's on my plate today?"}
    )
    assert response.status_code == 202, response.text
    result = response.json()
    assert result["run"]["status"] == "queued"
    assert result["run"]["mode_id"] == "open-local"
    assert result["message"]["run_id"] == result["run"]["id"]
    async with clean_database.session() as session:
        job = await session.scalar(select(Job))
    assert job.kind == "agent.run"
    assert job.payload == {"run_id": result["run"]["id"]}

    detail = (await authed_client.get(f"/api/conversations/{conversation_id}")).json()
    assert detail["title"] == "What's on my plate today?"
    assert detail["active_run"]["id"] == result["run"]["id"]
    assert [m["role"] for m in detail["messages"]] == ["user"]


async def test_a_second_message_while_running_is_refused(authed_client) -> None:
    conversation_id = await new_conversation(authed_client)
    url = f"/api/conversations/{conversation_id}/messages"
    assert (await authed_client.post(url, json={"content": "one"})).status_code == 202
    assert (await authed_client.post(url, json={"content": "two"})).status_code == 409


async def test_unavailable_mode_is_refused_with_reason(authed_client) -> None:
    conversation_id = await new_conversation(authed_client)
    response = await authed_client.post(
        f"/api/conversations/{conversation_id}/messages", json={"content": "hi", "mode_id": "claude-max"}
    )
    assert response.status_code == 422
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


async def test_unsafe_chat_requests_require_csrf(authed_client) -> None:
    del authed_client.headers["x-csrf-token"]
    assert (await authed_client.post("/api/conversations", json={})).status_code == 403


async def start_run(client) -> uuid.UUID:
    conversation_id = await new_conversation(client)
    response = await client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "hi"})
    return uuid.UUID(response.json()["run"]["id"])


async def finish(db, run_id, status="succeeded") -> None:
    async with db.session() as session:
        (await session.get(Run, run_id)).status = status


def parse_sse(body: str) -> list[tuple[int, str]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith((":", "retry"))
        )
        if "id" in fields:
            events.append((int(fields["id"]), fields["event"]))
    return events


async def test_event_stream_replays_persisted_events_and_ends_on_terminal_event(
    authed_client, clean_database
) -> None:
    run_id = await start_run(authed_client)
    recorder = RunRecorder(clean_database, run_id)
    await recorder.emit("run.started", {"mode": "open-local"})
    await recorder.text("Hello ")
    await recorder.text("world")
    await recorder.emit("run.finished", {})
    await finish(clean_database, run_id)

    response = await authed_client.get(f"/api/runs/{run_id}/events")
    assert response.headers["content-type"].startswith("text/event-stream")
    assert parse_sse(response.text) == [(1, "run.started"), (2, "message.delta"), (3, "run.finished")]

    resumed = await authed_client.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": "2"})
    assert parse_sse(resumed.text) == [(3, "run.finished")]


async def test_recorder_coalesces_text_deltas(clean_database, authed_client) -> None:
    run_id = await start_run(authed_client)
    recorder = RunRecorder(clean_database, run_id, flush_ms=60_000, flush_chars=10_000)
    for word in ["a", "b", "c"]:
        await recorder.text(word)
    await recorder.flush()
    async with clean_database.session() as session:
        rows = (await session.scalars(select(RunEvent).where(RunEvent.run_id == run_id))).all()
    assert [(r.type, r.data) for r in rows] == [("message.delta", {"stream": "answer", "text": "abc"})]


async def test_recorder_continues_sequence_after_restart(clean_database, authed_client) -> None:
    run_id = await start_run(authed_client)
    await RunRecorder(clean_database, run_id).emit("run.started")
    await RunRecorder(clean_database, run_id).emit("run.started")  # a retried job
    async with clean_database.session() as session:
        seqs = (await session.scalars(select(RunEvent.seq).where(RunEvent.run_id == run_id))).all()
    assert sorted(seqs) == [1, 2]


async def test_cancel_marks_the_run(authed_client, clean_database) -> None:
    run_id = await start_run(authed_client)
    assert (await authed_client.post(f"/api/runs/{run_id}/cancel")).status_code == 200
    async with clean_database.session() as session:
        assert (await session.get(Run, run_id)).cancel_requested


async def test_unknown_run_is_404(authed_client) -> None:
    assert (await authed_client.get(f"/api/runs/{uuid.uuid4()}/events")).status_code == 404


async def test_the_latest_message_can_be_retried_in_another_mode(
    authed_client, clean_database, monkeypatch
) -> None:
    conversation_id = await new_conversation(authed_client)
    sent = (
        await authed_client.post(
            f"/api/conversations/{conversation_id}/messages", json={"content": "Plan my week"}
        )
    ).json()
    first_run, message_id = uuid.UUID(sent["run"]["id"]), sent["message"]["id"]
    url = f"/api/conversations/{conversation_id}/messages/{message_id}/retry"

    busy = await authed_client.post(url, json={"mode_id": "open-local"})
    assert busy.status_code == 409  # the first run is still queued
    await finish(clean_database, first_run, "failed")

    locked = await authed_client.post(url, json={"mode_id": "claude-balanced"})
    assert locked.status_code == 422  # no Anthropic key: the mode is unavailable
    assert "ANTHROPIC_API_KEY" in locked.json()["detail"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    retried = await authed_client.post(url, json={"mode_id": "claude-balanced"})
    assert retried.status_code == 202, retried.text
    assert retried.json()["mode_id"] == "claude-balanced"

    detail = (await authed_client.get(f"/api/conversations/{conversation_id}")).json()
    assert [m["role"] for m in detail["messages"]] == ["user"]  # no duplicate user message
    assert detail["messages"][0]["run_id"] == retried.json()["id"]
    assert detail["mode_id"] == "claude-balanced"
    async with clean_database.session() as session:
        runs = (await session.scalars(select(Run).where(Run.user_message_id == uuid.UUID(message_id)))).all()
    assert len(runs) == 2


async def test_only_the_latest_message_can_be_retried(authed_client, clean_database) -> None:
    conversation_id = await new_conversation(authed_client)
    first = (
        await authed_client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "one"})
    ).json()
    await finish(clean_database, uuid.UUID(first["run"]["id"]))
    second = (
        await authed_client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "two"})
    ).json()
    await finish(clean_database, uuid.UUID(second["run"]["id"]))
    stale = await authed_client.post(
        f"/api/conversations/{conversation_id}/messages/{first['message']['id']}/retry",
        json={"mode_id": "open-local"},
    )
    assert stale.status_code == 409
    assert "latest" in stale.json()["title"]
