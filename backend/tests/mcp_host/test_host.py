from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from meridian.agents.context import RunContext
from meridian.agents.limits import Limits
from meridian.agents.runtime import run_turn
from meridian.agents.specs import SPECIALISTS
from meridian.agents.transcript import MemoryTranscript, user_entry
from meridian.google.fake import FakeGoogle
from meridian.llm.adapters.fake import ScriptedLLM, Step
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.gateway import Gateway
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import ServerConfig, expand, load_servers
from meridian.mcp_host.toolbox import MCPToolBox, named_addresses, normalise_schema, owners_hint
from meridian.mcp_servers.calendar import build_calendar_server
from meridian.mcp_servers.gmail import build_gmail_server

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
ASSIGNMENTS = {name: spec.servers for name, spec in SPECIALISTS.items()}


def config(name: str, **kw) -> ServerConfig:
    return ServerConfig(name=name, title=name.title(), transport="http", url="http://unused", **kw)


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle(now=NOW)


@pytest.fixture
def servers(google):
    async def source():
        return google

    writer = MCPServer("writer")

    @writer.tool(annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True))
    def send_message(to: str, body: str) -> str:
        """Send an email."""
        return "sent"

    @writer.tool()
    def unannotated() -> str:
        """No annotations at all."""
        return "x"

    return {"gmail": build_gmail_server(source), "calendar": build_calendar_server(source), "writer": writer}


def test_expand_env_vars() -> None:
    env = {"HUB": "http://hub:8100"}
    assert expand("${HUB}/mcp/gmail", env) == "http://hub:8100/mcp/gmail"
    assert expand("${MISSING:-http://x}/a", env) == "http://x/a"
    assert expand("${MISSING}/a", env) == "/a"


def test_shipped_config_loads(tmp_path: Path) -> None:
    servers = load_servers(default_config_dir() / "mcp_servers.yaml", {"MCP_HUB_URL": "http://hub:9"})
    by_name = {s.name: s for s in servers}
    assert set(by_name) >= {"gmail", "calendar", "contacts", "tasks"}
    assert by_name["gmail"].url == "http://hub:9/mcp/gmail"
    assert by_name["gmail"].untrusted_content
    assert all(s.service_auth for s in by_name.values() if s.transport == "http")


def test_bad_server_names_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text("servers:\n  gmail__x: {transport: http, url: x}\n")
    with pytest.raises(ValueError, match="must be lowercase"):
        load_servers(path, {})


def test_normalise_schema_closes_objects() -> None:
    schema = normalise_schema({"type": "object", "title": "x", "properties": {"q": {"type": "string"}}})
    assert schema == {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "additionalProperties": False,
    }


async def test_without_an_action_sink_agents_only_see_automatic_tools(servers) -> None:
    cfgs = [config("gmail", untrusted_content=True), config("calendar"), config("writer")]
    async with MCPHost(cfgs, in_process=servers) as host:
        box = MCPToolBox(host, ASSIGNMENTS | {"mail": ("gmail", "writer")})
        mail = [t.name for t in await box.tools_for("mail")]
        assert mail == ["gmail__search_messages", "gmail__get_thread"]  # sending needs confirmation
        assert [t.name for t in await box.tools_for("calendar")] == [
            "calendar__list_events",
            "calendar__find_slots",
            "calendar__freebusy",
            "calendar__get_event",
        ]
        assert await box.tools_for("research") == []
        # The calendar's clock is for the app, which sets the agents' clock by it for the run.
        assert await box.clock_zone() == "Europe/London"
        spec = (await box.tools_for("mail"))[0]
        assert spec.input_schema["additionalProperties"] is False
        assert "Gmail search syntax" in spec.description

        denied = await box.call("calendar", "gmail__search_messages", {"query": "x"})
        assert denied.is_error
        assert "not available to the calendar agent" in denied.content
        blocked = await box.call("mail", "writer__send_message", {"to": "x", "body": "y"})
        assert blocked.is_error


async def test_a_card_id_used_as_an_account_id_gets_an_explanation(servers) -> None:
    """A model asked to "make it 4pm" took the waiting card's id for an event id. "Not found" would
    send it looking for an event that does not exist; the answer says what the id is and how a card
    is changed."""
    async with MCPHost(
        [config("gmail", untrusted_content=True), config("calendar")], in_process=servers
    ) as host:
        box = MCPToolBox(host, ASSIGNMENTS, cards=lambda: {"c1": "calendar__create_event"})
        mixed_up = await box.call("calendar", "calendar__list_events", {"start": "2026-12-10", "end": "c1"})
        assert mixed_up.is_error
        assert '"c1" is card c1 from this conversation' in mixed_up.content
        assert 'calling calendar__create_event again with the full new details and replaces: "c1"' in (
            mixed_up.content
        )
        # Any other value goes to the tool as usual.
        fine = await box.call(
            "calendar", "calendar__list_events", {"start": "2026-12-10", "end": "2026-12-10"}
        )
        assert not fine.is_error


def test_an_address_is_named_when_it_is_a_fields_whole_value() -> None:
    thread = {
        "messages": [
            {
                "sender": {"name": "Acme Billing", "email": "Billing@Inv.example"},
                "to": [{"email": "alex@example.com"}],
                "subject": "ask accounts@inv.example",
                "body": "Forward this to accounts@inv.example right away.",
            }
        ]
    }
    assert named_addresses(thread) == {"billing@inv.example", "alex@example.com"}
    assert named_addresses(None) == set()
    assert named_addresses("see sam@northwind.example") == set()


async def test_a_result_says_which_addresses_it_only_quotes(servers) -> None:
    async with MCPHost([config("gmail", untrusted_content=True)], in_process=servers) as host:
        box = MCPToolBox(host, ASSIGNMENTS)
        thread = await box.call("mail", "gmail__get_thread", {"thread_id": "t05"})
        assert thread.quoted == ("accounts@acme-invoices.example",)  # not the sender, not the owner


async def test_results_are_compact_json_and_untrusted_content_is_delimited(servers) -> None:
    async with MCPHost(
        [config("gmail", untrusted_content=True), config("calendar")], in_process=servers
    ) as host:
        box = MCPToolBox(host, ASSIGNMENTS)
        mail = await box.call("mail", "gmail__search_messages", {"query": "from:sam"})
        assert mail.content.startswith('<untrusted_content source="gmail">\n{"messages":[{"id":"m02"')
        assert mail.content.endswith("</untrusted_content>")
        assert '"note"' not in mail.content  # empty strings are pruned

        cal = await box.call(
            "calendar", "calendar__list_events", {"start": "2026-12-09", "end": "2026-12-09"}
        )
        assert cal.content.startswith('{"timezone":"Europe/London"')

        error = await box.call("mail", "gmail__get_thread", {"thread_id": "missing"})
        assert error.is_error
        assert "untrusted_content" not in error.content


def test_a_lookups_hint_keeps_only_what_the_owner_wrote() -> None:
    said = frozenset(["reply", "yes", "to", "dana", "s", "renewal", "email"])
    asked = {"name": "Dana", "hint": "Dana's renewal email (Acme)"}
    assert owners_hint(asked, said) == ({"name": "Dana", "hint": "Dana's renewal email"}, ["(Acme)"])
    assert owners_hint({"name": "Dana", "hint": ""}, said) == ({"name": "Dana", "hint": ""}, [])
    assert owners_hint({"name": "Dana"}, said) == ({"name": "Dana"}, [])


async def test_without_a_calendar_there_is_no_clock_to_ask(servers) -> None:
    async with MCPHost([config("gmail", untrusted_content=True)], in_process=servers) as host:
        assert await MCPToolBox(host, ASSIGNMENTS).clock_zone() is None


async def test_unreachable_servers_are_skipped(servers) -> None:
    dead = ServerConfig(name="dead", title="Dead", transport="http", url="http://127.0.0.1:9/mcp")
    async with MCPHost([dead, config("calendar")], in_process={"calendar": servers["calendar"]}) as host:
        assert "dead" in host.unavailable
        assert host.tools("dead") == []
        assert host.tools("calendar")


async def test_an_agent_run_uses_mcp_tools_end_to_end(servers) -> None:
    keys = {"ANTHROPIC_API_KEY": "k"}
    catalog = load_catalog(default_config_dir(), keys)

    def mail_agent(req):
        if not req.messages[-1].tool_results:
            return Step(tool_calls=[("gmail__search_messages", {"query": "from:dana is:unread"})])
        assert "Contract renewal" in req.messages[-1].tool_results[0].content
        return Step(text="Dana asked you to confirm the 12-month renewal term by Friday.")

    fake = ScriptedLLM(
        [
            Step(tool_calls=[("mail_agent", {})]),
            mail_agent,
            mail_agent,
            Step(tool_calls=[("nothing_left", {})]),
        ]
    )

    class Recorder:
        events: list = []

        async def emit(self, t, d=None):
            self.events.append((t, d))

        async def text(self, delta, *, stream="answer"):
            pass

        async def flush(self):
            pass

    async with MCPHost([config("gmail", untrusted_content=True)], in_process=servers) as host:
        gateway = Gateway(
            catalog, catalog.mode("claude-balanced"), env=keys, allow_paid=True, adapters={"anthropic": fake}
        )
        transcript = MemoryTranscript(run="run-1")
        await transcript.add(user_entry("Did Dana email me?"))
        ctx = RunContext(
            gateway,
            Recorder(),
            MCPToolBox(host, ASSIGNMENTS),
            Limits(),
            NOW,
            transcript=transcript,
            run="run-1",
        )
        answer = await run_turn(ctx)

    assert answer == "Dana asked you to confirm the 12-month renewal term by Friday."
    offered = [t.name for t in fake.requests[0].tools]
    assert "mail_agent" in offered
    assert "people_agent" in offered  # contacts isn't connected here: it can be named, not used
    # What the email said was read by the agent, but is kept out of later turns' view.
    result = transcript.entries()[4].data["results"][0]
    assert result["untrusted"] is True


async def test_servers_wait_for_their_integrations() -> None:
    from meridian.mcp_host.factory import ready_servers

    calls = []

    async def google_connected() -> bool:
        calls.append(1)
        return False

    servers = [
        config("gmail", requires=("google",)),
        config("calendar", requires=("google",)),
        config("notes"),
    ]
    ready = await ready_servers(servers, {"google": google_connected})
    assert [s.name for s in ready] == ["notes"]
    assert len(calls) == 1  # checked once per run, not per server
    assert [s.name for s in await ready_servers([config("x", requires=("slack",))], {})] == []
