"""Proposals end to end: interception, the owner's decision, and exactly-once execution."""

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from meridian.actions.executor import ActionExecutor, OutcomeUnknownError
from meridian.actions.models import ActionLog, Proposal
from meridian.actions.proposals import EXECUTE_JOB
from meridian.actions.sink import DbActionSink
from meridian.agents.specs import SPECIALISTS
from meridian.agents.tools import RunScope
from meridian.conversations.models import Conversation
from meridian.core.jobs import ClaimedJob, Job
from meridian.google.fake import FakeGoogle
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.hub_client import HubClient
from meridian.mcp_host.registry import ServerConfig
from meridian.mcp_host.toolbox import MCPToolBox
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.hub import build_servers

pytestmark = pytest.mark.integration
KEY = "a" * 48
ASSIGNMENTS = {name: spec.servers for name, spec in SPECIALISTS.items()}
SEND = {"to": ["dana@acme.example"], "subject": "Running late", "body": "Ten minutes late. Alex"}


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def servers(google):
    async def source():
        return google

    return build_servers(source, ApprovalVerifier(KEY))


@pytest.fixture
async def conversation(clean_database) -> uuid.UUID:
    async with clean_database.session() as session:
        conv = Conversation(id=uuid.uuid4(), title="t")
        session.add(conv)
    return conv.id


@pytest.fixture
def box(clean_database, servers, conversation):
    """Opens a tool box inside the test (MCP sessions must close in the task that opened them)."""

    @asynccontextmanager
    async def open_box():
        events: list[tuple[str, dict]] = []

        async def emit(kind, data):
            events.append((kind, data))

        configs = [
            ServerConfig(
                name=n, title=n.title(), transport="http", untrusted_content=n in ("gmail", "calendar")
            )
            for n in servers
        ]
        scope = RunScope(run_id=uuid.uuid4(), conversation_id=conversation, emit=emit)
        async with MCPHost(configs, in_process=servers) as host:
            toolbox = MCPToolBox(host, ASSIGNMENTS, actions=DbActionSink(clean_database, scope))
            toolbox.events = events  # type: ignore[attr-defined]
            yield toolbox

    return open_box


async def proposals(db) -> list[Proposal]:
    async with db.session() as session:
        return list(await session.scalars(select(Proposal).order_by(Proposal.created_at)))


def job_for(proposal_id, attempts=1, max_attempts=5) -> ClaimedJob:
    return ClaimedJob(uuid.uuid4(), EXECUTE_JOB, {"proposal_id": str(proposal_id)}, attempts, max_attempts)


# Interception ------------------------------------------------------------------------------


async def test_outward_tools_are_offered_without_the_token_and_marked(box) -> None:
    async with box() as toolbox:
        specs = {s.name: s for s in await toolbox.tools_for("mail")}
        send = specs["gmail__send_email"]
        assert "approval_token" not in send.input_schema["properties"]
        assert send.description.startswith("NEEDS THE OWNER'S APPROVAL")
        assert "tasks__create_task" in {s.name for s in await toolbox.tools_for("tasks")}


async def test_calling_send_creates_a_proposal_and_sends_nothing(box, clean_database, google) -> None:
    async with box() as toolbox:
        outcome = await toolbox.call("mail", "gmail__send_email", SEND | {"approval_token": "smuggled"})
        assert not outcome.is_error
        assert "not done yet" in outcome.content
        assert not [c for c in google.calls if c[0] == "send_message"]

        [proposal] = await proposals(clean_database)
        assert proposal.status == "pending"
        assert proposal.kind == "email"
        assert proposal.title == "Email to dana@acme.example: Running late"
        assert proposal.arguments == SEND | {
            "cc": None,
            "reply_to_thread_id": "",
        }  # defaults filled, token dropped
        assert proposal.untrusted_origin is False
        kind, data = toolbox.events[-1]
        assert kind == "proposal.created"
        assert data["id"] == str(proposal.id)


async def test_proposals_after_reading_mail_are_flagged(box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call("mail", "gmail__search_messages", {"query": "invoice"})
        await toolbox.call("mail", "gmail__send_email", SEND)
        [proposal] = await proposals(clean_database)
        assert proposal.untrusted_origin is True
        assert "gmail" in proposal.origin_note


async def test_event_changes_carry_the_current_event_and_unknown_ids_are_refused(box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call("calendar", "calendar__cancel_event", {"event_id": "e01"})
        [proposal] = await proposals(clean_database)
        assert proposal.context["event"]["events"][0]["title"] == "Design review"
        missing = await toolbox.call("calendar", "calendar__cancel_event", {"event_id": "nope"})
        assert missing.is_error
        assert len(await proposals(clean_database)) == 1


async def test_private_writes_run_and_are_logged(box, clean_database, google) -> None:
    async with box() as toolbox:
        outcome = await toolbox.call("tasks", "tasks__create_task", {"title": "Send the contract"})
        assert not outcome.is_error
        assert any(c[0] == "create_task" for c in google.calls)
        async with clean_database.session() as session:
            [entry] = list(await session.scalars(select(ActionLog)))
        assert (entry.tool, entry.outcome, entry.approved) == ("create_task", "succeeded", False)


# Decisions through the API -----------------------------------------------------------------


@pytest.fixture
async def api(clean_database):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    app = create_app(
        Settings(_env_file=None, environment="test", secret_key=SecretStr("t" * 48)), database=clean_database
    )
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        yield http


async def test_approve_needs_the_exact_version_and_hash_and_queues_once(api, box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call("mail", "gmail__send_email", SEND)
        [p] = await proposals(clean_database)
        url = f"/api/proposals/{p.id}"

        assert (
            await api.post(f"{url}/approve", json={"version": 1, "arguments_hash": "0" * 64})
        ).status_code == 409
        assert (
            await api.post(f"{url}/approve", json={"version": 2, "arguments_hash": p.arguments_hash})
        ).status_code == 409

        ok = await api.post(f"{url}/approve", json={"version": 1, "arguments_hash": p.arguments_hash})
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "approved"
        again = await api.post(f"{url}/approve", json={"version": 1, "arguments_hash": p.arguments_hash})
        assert again.status_code == 409
        assert (await api.post(f"{url}/reject", json={"version": 1})).status_code == 409

        async with clean_database.session() as session:
            queued = list(await session.scalars(select(Job).where(Job.kind == EXECUTE_JOB)))
        assert len(queued) == 1
        assert queued[0].payload == {"proposal_id": str(p.id)}


async def test_an_edit_makes_a_new_version_and_old_approvals_fail(api, box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call("mail", "gmail__send_email", SEND)
        [p] = await proposals(clean_database)
        url = f"/api/proposals/{p.id}"
        edited = await api.patch(url, json={"version": 1, "changes": {"body": "Twenty minutes late. Alex"}})
        assert edited.status_code == 200, edited.text
        body = edited.json()
        assert body["version"] == 2
        assert body["arguments"]["body"] == "Twenty minutes late. Alex"
        assert body["arguments_hash"] != p.arguments_hash

        stale = await api.post(f"{url}/approve", json={"version": 1, "arguments_hash": p.arguments_hash})
        assert stale.status_code == 409
        for bad in ({"to": ["not-an-address"]}, {"to": []}, {"bcc": ["x@y.example"]}, {"subject": 3}):
            assert (await api.patch(url, json={"version": 2, "changes": bad})).status_code == 422, bad
        fresh = await api.post(
            f"{url}/approve", json={"version": 2, "arguments_hash": body["arguments_hash"]}
        )
        assert fresh.status_code == 200


async def test_reject_expired_and_listing(api, box, clean_database) -> None:
    async with box() as toolbox:
        await toolbox.call("mail", "gmail__send_email", SEND)
        await toolbox.call("mail", "gmail__send_email", SEND | {"subject": "Second"})
        first, second = await proposals(clean_database)
        assert (await api.post(f"/api/proposals/{first.id}/reject", json={"version": 1})).json()[
            "status"
        ] == "rejected"

        async with clean_database.session() as session:
            old = await session.get(Proposal, second.id)
            old.created_at = datetime.now(UTC) - timedelta(days=2)
        expired = await api.post(
            f"/api/proposals/{second.id}/approve",
            json={"version": 1, "arguments_hash": second.arguments_hash},
        )
        assert expired.status_code == 409
        assert "expired" in expired.json()["title"]

        pending = (await api.get("/api/proposals", params={"status": "pending"})).json()
        assert [p["id"] for p in pending] == [str(second.id)]
        detail = (await api.get(f"/api/conversations/{first.conversation_id}")).json()
        assert [p["id"] for p in detail["proposals"]] == [str(second.id), str(first.id)]  # backdated above


# Execution ---------------------------------------------------------------------------------


async def approved(api, toolbox, db, tool="gmail__send_email", agent="mail", args=None) -> Proposal:
    await toolbox.call(agent, tool, args or SEND)
    p = (await proposals(db))[-1]
    response = await api.post(
        f"/api/proposals/{p.id}/approve", json={"version": 1, "arguments_hash": p.arguments_hash}
    )
    assert response.status_code == 200, response.text
    return p


async def test_executor_sends_once_and_logs(api, box, clean_database, servers, google) -> None:
    async with box() as toolbox:
        p = await approved(api, toolbox, clean_database)
        executor = ActionExecutor(clean_database, HubClient("http://unused", None, in_process=servers), KEY)
        await executor(job_for(p.id))
        await executor(job_for(p.id))  # duplicate delivery: nothing happens

        sends = [c for c in google.calls if c[0] == "send_message"]
        assert len(sends) == 1
        assert sends[0][1]["message_id"] == f"<{p.id}@meridian.local>"
        result = (await api.get(f"/api/proposals/{p.id}")).json()
        assert result["status"] == "succeeded"
        assert result["result"]["status"] == "sent"
        activity = (await api.get("/api/activity")).json()
        assert activity[0]["approved"] is True
        assert activity[0]["detail"]["gmail_link"].startswith("https://mail.google.com/")
        assert "body" not in str(activity[0]["detail"])


async def test_unknown_outcome_is_retried_without_a_duplicate(
    api, box, clean_database, servers, google
) -> None:
    async with box() as toolbox:
        p = await approved(api, toolbox, clean_database)

    class FlakyHub(HubClient):
        """Delivers the call, then loses the response (the worst case for exactly-once)."""

        async def call(self, server, tool, arguments):
            await super().call(server, tool, arguments)
            from meridian.mcp_host.hub_client import HubCallError

            raise HubCallError("connection reset", unreachable=True)

    flaky = ActionExecutor(clean_database, FlakyHub("http://unused", None, in_process=servers), KEY)
    with pytest.raises(OutcomeUnknownError):
        await flaky(job_for(p.id, attempts=1))
    assert (await api.get(f"/api/proposals/{p.id}")).json()["status"] == "unknown"

    healthy = ActionExecutor(clean_database, HubClient("http://unused", None, in_process=servers), KEY)
    await healthy(job_for(p.id, attempts=2))
    final = (await api.get(f"/api/proposals/{p.id}")).json()
    assert final["status"] == "succeeded"
    assert final["result"]["status"] == "already_sent"
    assert len([c for c in google.calls if c[0] == "send_message"]) == 1


async def test_a_refused_action_fails_visibly_and_can_be_retried(api, box, clean_database, servers) -> None:
    async with box() as toolbox:
        p = await approved(api, toolbox, clean_database)
    wrong_key = ActionExecutor(clean_database, HubClient("http://unused", None, in_process=servers), "b" * 48)
    await wrong_key(job_for(p.id))
    failed = (await api.get(f"/api/proposals/{p.id}")).json()
    assert failed["status"] == "failed"
    assert "approval" in failed["error"]
    assert (await api.post(f"/api/proposals/{p.id}/retry")).json()["status"] == "approved"


async def test_booking_an_event(api, box, clean_database, servers, google) -> None:
    async with box() as toolbox:
        args = {
            "title": "Sync with Sam",
            "start": "2027-01-15T14:00",
            "end": "2027-01-15T14:30",
            "attendees": ["sam@northwind.example"],
        }
        p = await approved(
            api, toolbox, clean_database, tool="calendar__create_event", agent="calendar", args=args
        )
        await ActionExecutor(clean_database, HubClient("http://unused", None, in_process=servers), KEY)(
            job_for(p.id)
        )
        result = (await api.get(f"/api/proposals/{p.id}")).json()
        assert result["status"] == "succeeded", result
        assert result["result"]["event"]["id"] == p.id.hex
        assert (await google.get_event(p.id.hex)).meet_link


async def test_incomplete_or_malformed_calls_are_sent_back_to_the_agent(box, clean_database) -> None:
    async with box() as toolbox:
        missing = await toolbox.call(
            "calendar", "calendar__create_event", {"title": "Sync", "start": "2027-01-15T14:00", "end": None}
        )
        assert missing.is_error
        assert "missing required parameter(s): end" in missing.content
        wrong = await toolbox.call("mail", "gmail__send_email", SEND | {"to": "dana@acme.example"})
        assert wrong.is_error
        assert "to" in wrong.content
        assert await proposals(clean_database) == []


@pytest.fixture
async def api_with_hub(clean_database, servers):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(
        _env_file=None,
        environment="test",
        secret_key=SecretStr("t" * 48),
        approval_signing_key=SecretStr(KEY),
    )
    app = create_app(settings, database=clean_database, mcp_in_process=servers)
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        yield http


async def test_automatic_task_changes_can_be_undone_once(api_with_hub, box, google) -> None:
    async with box() as toolbox:
        await toolbox.call("tasks", "tasks__create_task", {"title": "Send the contract"})
    [entry] = (await api_with_hub.get("/api/activity")).json()
    assert entry["undoable"] is True
    task_count = len([c for c in google.calls if c[0] == "create_task"])
    assert task_count == 1

    undone = await api_with_hub.post(f"/api/activity/{entry['id']}/undo")
    assert undone.status_code == 200, undone.text
    assert undone.json()["undoable"] is False
    assert any(c[0] == "delete_task" for c in google.calls)
    again = await api_with_hub.post(f"/api/activity/{entry['id']}/undo")
    assert again.status_code == 409

    log = (await api_with_hub.get("/api/activity")).json()
    assert log[0]["title"].startswith("Removed task: Send the contract")
    assert log[0]["undoable"] is False


async def test_completing_a_task_is_undone_by_reopening_it(api_with_hub, box, google) -> None:
    open_task = (await google.list_tasks(include_completed=False))[0]
    async with box() as toolbox:
        await toolbox.call(
            "tasks", "tasks__complete_task", {"task_id": open_task.id, "list_id": open_task.list_id}
        )
    [entry] = (await api_with_hub.get("/api/activity")).json()
    assert (await api_with_hub.post(f"/api/activity/{entry['id']}/undo")).status_code == 200
    assert google.calls[-1] == (
        "set_task_completed",
        {"list_id": open_task.list_id, "id": open_task.id, "completed": False},
    )


async def test_delete_task_cannot_be_called_without_approval(servers) -> None:
    from mcp.client.client import Client

    async with Client(servers["tasks"]) as client:
        result = await client.call_tool("delete_task", {"task_id": "x", "list_id": "y"})
    assert result.is_error


async def test_booking_cards_carry_the_slots_found_in_the_run(box, clean_database) -> None:
    async with box() as toolbox:
        found = await toolbox.call(
            "calendar", "calendar__find_slots", {"start": "2027-01-11", "end": "2027-01-15", "count": 3}
        )
        assert not found.is_error, found.content
        await toolbox.call(
            "calendar",
            "calendar__create_event",
            {"title": "Sync", "start": "2027-01-11T09:00", "end": "2027-01-11T09:30"},
        )
    [proposal] = await proposals(clean_database)
    assert len(proposal.context["slots"]) == 3
