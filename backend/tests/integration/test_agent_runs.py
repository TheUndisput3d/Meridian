"""Full path: API -> job -> worker -> agent graph -> events, assistant message and usage ledger."""

from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from meridian.agents.runner import AgentRunner
from meridian.conversations.models import ChatMessage, Run, RunEvent
from meridian.conversations.service import AGENT_RUN_JOB
from meridian.core.worker import Worker
from meridian.llm.adapters.fake import ScriptedLLM, Step
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.models import UsageEntry
from meridian.llm.types import LLMError, Usage
from meridian.settings import Settings

pytestmark = pytest.mark.integration


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, environment="test", secret_key=SecretStr("t" * 48), **overrides)


async def send(client, content="What's on my plate today?", mode_id=None) -> tuple[str, str]:
    conversation_id = (await client.post("/api/conversations", json={})).json()["id"]
    body = {"content": content} | ({"mode_id": mode_id} if mode_id else {})
    response = await client.post(f"/api/conversations/{conversation_id}/messages", json=body)
    assert response.status_code == 202, response.text
    return conversation_id, response.json()["run"]["id"]


def worker_for(db, fake, provider, env, **settings_overrides) -> Worker:
    catalog = load_catalog(default_config_dir(), env)
    runner = AgentRunner(db, settings(**settings_overrides), catalog, adapters={provider: fake}, env=env)
    return Worker(db, {AGENT_RUN_JOB: runner})


async def events(db, run_id) -> list[str]:
    async with db.session() as session:
        rows = await session.scalars(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq))
        return [r.type for r in rows]


async def test_open_local_run_streams_and_stores_the_answer(authed_client, clean_database) -> None:
    conversation_id, run_id = await send(authed_client)
    fake = ScriptedLLM([Step(text="You have a clear day.", usage=Usage(input_tokens=300, output_tokens=8))])
    assert await worker_for(clean_database, fake, "ollama", {}).run_once()

    assert await events(clean_database, run_id) == [
        "run.started",
        "message.delta",
        "message.completed",
        "run.finished",
    ]
    detail = (await authed_client.get(f"/api/conversations/{conversation_id}")).json()
    assistant = detail["messages"][-1]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == "You have a clear day."
    assert assistant["meta"]["usage"]["input_tokens"] == 300
    assert assistant["meta"]["usage"]["cost_usd"] == "0.000000"
    assert assistant["meta"]["agents"]["router"]["model"] == "Qwen3 4B Instruct"
    assert detail["active_run"] is None

    stream = await authed_client.get(f"/api/runs/{run_id}/events")
    assert "event: run.finished" in stream.text


async def test_paid_run_records_cost_in_the_ledger(authed_client, clean_database, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    _, run_id = await send(authed_client, mode_id="claude-balanced")
    fake = ScriptedLLM([Step(text="Hi!", usage=Usage(input_tokens=1000, output_tokens=100))])
    await worker_for(clean_database, fake, "anthropic", {"ANTHROPIC_API_KEY": "sk-test"}).run_once()
    async with clean_database.session() as session:
        entry = await session.scalar(select(UsageEntry))
        run = await session.get(Run, run_id)
    assert run.status == "succeeded"
    assert entry.model == "claude-sonnet-5-5"
    assert entry.cost_usd == Decimal("0.003")  # 1000 * $2/MTok + 100 * $10/MTok


async def test_budget_cap_fails_the_run_with_a_clear_message(
    authed_client, clean_database, monkeypatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    conversation_id, run_id = await send(authed_client, mode_id="claude-balanced")
    fake = ScriptedLLM([Step(text="never sent")])
    env = {"ANTHROPIC_API_KEY": "sk-test"}
    await worker_for(clean_database, fake, "anthropic", env, budget_daily_usd=Decimal("0.000001")).run_once()
    assert fake.requests == []
    assert (await events(clean_database, run_id))[-1] == "run.failed"
    message = (await authed_client.get(f"/api/conversations/{conversation_id}")).json()["messages"][-1]
    assert message["meta"]["error"]["kind"] == "budget"
    assert "Daily spending cap" in message["meta"]["error"]["message"]


async def test_unreachable_model_fails_the_run(authed_client, clean_database) -> None:
    _conversation_id, run_id = await send(authed_client)

    def down(req):
        raise LLMError(
            "Could not reach the model host at http://ollama:11434/v1. Is it running?", retryable=True
        )

    await worker_for(clean_database, ScriptedLLM([down]), "ollama", {}).run_once()
    async with clean_database.session() as session:
        run = await session.get(Run, run_id)
    assert run.status == "failed"
    assert "Is it running?" in run.error


async def test_cancelled_run_stops_before_the_next_model_call(authed_client, clean_database) -> None:
    _, run_id = await send(authed_client)
    await authed_client.post(f"/api/runs/{run_id}/cancel")
    fake = ScriptedLLM([Step(text="never")])
    await worker_for(clean_database, fake, "ollama", {}).run_once()
    assert fake.requests == []
    assert (await events(clean_database, run_id))[-1] == "run.cancelled"


async def test_duplicate_delivery_of_a_finished_run_is_a_no_op(authed_client, clean_database) -> None:
    _, _run_id = await send(authed_client)
    fake = ScriptedLLM([Step(text="once")])
    worker = worker_for(clean_database, fake, "ollama", {})
    await worker.run_once()
    async with clean_database.session() as session:
        await session.execute(text("UPDATE jobs SET status = 'queued', locked_by = NULL"))
    await worker.run_once()
    async with clean_database.session() as session:
        answers = (await session.scalars(select(ChatMessage).where(ChatMessage.role == "assistant"))).all()
    assert len(answers) == 1


async def test_follow_up_messages_include_the_conversation_history(authed_client, clean_database) -> None:
    conversation_id, _ = await send(authed_client, content="My name is Sam.")
    fake = ScriptedLLM([Step(text="Nice to meet you, Sam."), Step(text="You're Sam.")])
    worker = worker_for(clean_database, fake, "ollama", {})
    await worker.run_once()
    await authed_client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "Who am I?"})
    await worker.run_once()
    first, reply, second = fake.requests[1].messages
    # The earlier turn, stamped with when it was sent, then its reply, then the new message.
    assert first.role == "user"
    assert first.text.startswith("[Sent ")
    assert first.text.endswith("\nMy name is Sam.")
    assert (reply.role, reply.text) == ("assistant", "Nice to meet you, Sam.")
    assert second.text.startswith("[Sent ")
    assert "\nWho am I?\n\n[Date and time]" in second.text
