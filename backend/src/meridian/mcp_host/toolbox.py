"""Exposes MCP tools to the agents: per-agent allow-lists, namespacing and result rendering."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import jsonschema
from mcp.types import CallToolResult, TextContent

from meridian.actions.proposals import NewProposal, normalise
from meridian.actions.review import addresses_in
from meridian.actions.sink import ActionSink
from meridian.agents.tools import ToolOutcome
from meridian.core.logging import get_logger
from meridian.llm.types import ToolSpec
from meridian.mcp_host.host import HostedTool, MCPHost
from meridian.mcp_host.url_guard import BlockedURL, ensure_public_url
from meridian.mcp_servers.approval import TOKEN_ARGUMENT

log = get_logger(__name__)
SEPARATOR = "__"


def tool_name(server: str, tool: str) -> str:
    return f"{server}{SEPARATOR}{tool}"


def normalise_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Close the top-level object so providers can use strict tool calling; servers ignore extras anyway."""
    schema = dict(schema)
    schema.pop("title", None)
    if schema.get("type") == "object":
        schema.setdefault("properties", {})
        schema.setdefault("additionalProperties", False)
    return schema


def _prune(value: Any) -> Any:
    """Drop nulls and empty strings: they cost tokens and carry no information."""
    if isinstance(value, dict):
        return {k: _prune(v) for k, v in value.items() if v is not None and v != ""}
    if isinstance(value, list):
        return [_prune(v) for v in value]
    return value


def invalid_arguments(arguments: dict[str, Any], input_schema: dict[str, Any]) -> str | None:
    """The first schema violation in a proposed call (after normalisation), or None."""
    schema = {
        **input_schema,
        "properties": {k: v for k, v in input_schema.get("properties", {}).items() if k != TOKEN_ARGUMENT},
    }
    schema["required"] = [r for r in input_schema.get("required", []) if r != TOKEN_ARGUMENT]
    missing = [r for r in schema["required"] if arguments.get(r) is None]
    if missing:
        return f"missing required parameter(s): {', '.join(missing)}"
    error = jsonschema.exceptions.best_match(
        jsonschema.Draft202012Validator(schema).iter_errors(normalise(arguments, input_schema))
    )
    if error is None:
        return None
    where = ".".join(str(p) for p in error.absolute_path)
    return f"{where}: {error.message}" if where else error.message


def _result_text(result: CallToolResult) -> str:
    texts = [c.text for c in result.content if isinstance(c, TextContent)]
    if result.structured_content:
        texts.append(json.dumps(result.structured_content, ensure_ascii=False))
    return "\n".join(texts)


def render(result: CallToolResult, *, server: str, untrusted: bool) -> ToolOutcome:
    if result.structured_content is not None and not result.is_error:
        text = json.dumps(
            _prune(result.structured_content), ensure_ascii=False, separators=(",", ":"), default=str
        )
    else:
        parts = [
            c.text if isinstance(c, TextContent) else f"[{c.type} content omitted]" for c in result.content
        ]
        text = "\n".join(parts) or (
            "The tool failed without a message." if result.is_error else "(no output)"
        )
    if untrusted and not result.is_error:
        text = f'<untrusted_content source="{server}">\n{text}\n</untrusted_content>'
    return ToolOutcome(text, is_error=bool(result.is_error))


# For a proposal card: the read-only lookup that shows what a change applies to.
CONTEXT_LOOKUPS = {
    ("calendar", "update_event"): ("get_event", "event_id", "event"),
    ("calendar", "cancel_event"): ("get_event", "event_id", "event"),
}


def _without_token(schema: dict[str, Any]) -> dict[str, Any]:
    schema = normalise_schema(schema)
    properties = {k: v for k, v in schema.get("properties", {}).items() if k != TOKEN_ARGUMENT}
    required = [r for r in schema.get("required", []) if r != TOKEN_ARGUMENT]
    return {**schema, "properties": properties, **({"required": required} if "required" in schema else {})}


# Host-level options added to some approval tools. They shape what Meridian does around the call (such
# as watching for a reply) and are never sent to the MCP server.
AWAIT_REPLY = "await_reply"
HOST_OPTIONS: dict[tuple[str, str], dict[str, Any]] = {
    ("gmail", "send_email"): {
        AWAIT_REPLY: {
            "type": "boolean",
            "default": False,
            "description": (
                "Set true when the email asks the recipient something the owner is waiting on, for example "
                "when it offers meeting times (from calendar find_slots). Meridian then watches the thread "
                "and tells the owner when they reply; if they pick one of the offered times, a booking card "
                "is ready."
            ),
        }
    }
}


class MCPToolBox:
    """The ``ToolBox`` the agents use, backed by an ``MCPHost``.

    Each agent only sees the servers assigned to it. Tools that need the owner's confirmation are offered
    only when an ``ActionSink`` is present, and calling one never reaches the server: the call becomes a
    proposal the owner approves (the executor then makes the real call with an approval token).
    """

    def __init__(
        self, host: MCPHost, assignments: Mapping[str, tuple[str, ...]], *, actions: ActionSink | None = None
    ) -> None:
        self.host = host
        self.assignments = assignments
        self.actions = actions
        # Servers whose third-party content an agent has read during this run.
        self.untrusted_seen: set[str] = set()
        # The latest free slots found in this run, offered as alternatives on the booking card.
        self.last_slots: list[dict[str, Any]] = []
        self.last_slots_people: set[str] = set()
        # Email addresses in tool results, by whether the server's content is trusted.
        self.addresses_trusted: set[str] = set()
        self.addresses_untrusted: set[str] = set()

    def _offered(self, agent: str) -> list[HostedTool]:
        return [
            t
            for server in self.assignments.get(agent, ())
            for t in self.host.tools(server)
            if t.decision == "auto" or self.actions is not None
        ]

    async def tools_for(self, agent: str) -> list[ToolSpec]:
        specs = []
        for t in self._offered(agent):
            description = t.tool.description or t.tool.title or t.tool.name
            if t.decision == "confirm":
                description = (
                    "NEEDS THE OWNER'S APPROVAL: calling this creates a proposal card the owner confirms "
                    "with one click; nothing happens until they do.\n" + description
                )
            schema = _without_token(t.tool.input_schema)
            options = HOST_OPTIONS.get((t.server.name, t.tool.name)) if t.decision == "confirm" else None
            if options:
                schema = {**schema, "properties": {**schema["properties"], **options}}
            specs.append(
                ToolSpec(
                    name=tool_name(t.server.name, t.tool.name), description=description, input_schema=schema
                )
            )
        return specs

    async def call(self, agent: str, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        server, _, tool = name.partition(SEPARATOR)
        hosted = next(
            (t for t in self._offered(agent) if t.server.name == server and t.tool.name == tool), None
        )
        if hosted is None:
            return ToolOutcome(f"Tool {name} is not available to the {agent} agent.", is_error=True)
        arguments = {k: v for k, v in arguments.items() if k != TOKEN_ARGUMENT}
        read_only = hosted.tool.annotations is not None and hosted.tool.annotations.read_only_hint is True
        if hosted.server.no_writes_after_untrusted and not read_only and self.untrusted_seen:
            log.warning("mcp.write_refused_after_untrusted", server=server, tool=tool)
            return ToolOutcome(
                f"{hosted.server.title} can't be changed in a turn that has read content written by others "
                f"({', '.join(sorted(self.untrusted_seen))}). Tell the owner what you would have saved; they "
                "can ask for it directly.",
                is_error=True,
            )
        if hosted.decision == "confirm":
            return await self._propose(agent, hosted, arguments)
        if hosted.server.public_urls_only and isinstance(arguments.get("url"), str):
            try:
                await ensure_public_url(arguments["url"])
            except BlockedURL as blocked:
                log.warning("mcp.url_blocked", server=server, tool=tool)
                return ToolOutcome(str(blocked), is_error=True)
        try:
            result = await self.host.call(server, tool, arguments)
        except TimeoutError:
            return ToolOutcome(f"{name} timed out. Try a narrower request.", is_error=True)
        except Exception as error:
            log.warning("mcp.call_failed", server=server, tool=tool, error=str(error))
            return ToolOutcome(
                f"The {hosted.server.title} server could not be reached: {error}", is_error=True
            )
        if hosted.server.untrusted_content and not result.is_error:
            self.untrusted_seen.add(server)
        if not result.is_error:
            seen = addresses_in(_result_text(result))
            (self.addresses_untrusted if hosted.server.untrusted_content else self.addresses_trusted).update(
                seen
            )
        if (server, tool) == ("calendar", "find_slots") and not result.is_error and result.structured_content:
            self.last_slots = list(result.structured_content.get("slots") or [])
            self.last_slots_people = {str(p).lower() for p in result.structured_content.get("checked") or []}
        if not read_only and self.actions is not None:
            await self.actions.record(
                server=server,
                tool=tool,
                title=f"{hosted.server.title}: {tool.replace('_', ' ')}",
                outcome="failed" if result.is_error else "succeeded",
                detail={"arguments": arguments, "result": result.structured_content},
            )
        return render(result, server=server, untrusted=hosted.server.untrusted_content)

    def _awaits_reply(
        self, which: tuple[str, str], arguments: dict[str, Any], options: dict[str, Any]
    ) -> bool:
        """Explicit await_reply wins. Otherwise, an email to someone the calendar agent just found free
        times with (in this run) is offering those times, so Meridian watches for the answer."""
        if which != ("gmail", "send_email"):
            return False
        if AWAIT_REPLY in options:
            return options[AWAIT_REPLY] is True
        recipients = {str(a).lower() for a in arguments.get("to") or []}
        return bool(self.last_slots and recipients & self.last_slots_people)

    async def _propose(self, agent: str, hosted: HostedTool, arguments: dict[str, Any]) -> ToolOutcome:
        if self.actions is None:  # pragma: no cover - confirm tools are not offered without a sink
            return ToolOutcome(
                "This action needs the owner's approval, which is not available here.", is_error=True
            )
        which = (hosted.server.name, hosted.tool.name)
        options = {k: arguments.pop(k) for k in list(HOST_OPTIONS.get(which, {})) if k in arguments}
        problem = invalid_arguments(arguments, hosted.tool.input_schema)
        if problem:
            # Caught now, while the agent can still fix it, not after the owner has approved.
            return ToolOutcome(
                f"Invalid arguments: {problem}. Fix them and call the tool again.", is_error=True
            )
        context: dict[str, Any] = {}
        lookup = CONTEXT_LOOKUPS.get(which)
        if lookup and isinstance(arguments.get(lookup[1]), str):
            reader, key, label = lookup
            try:
                found = await self.host.call(hosted.server.name, reader, {key: arguments[key]})
            except Exception:
                found = None
            if found is None or found.is_error:
                return ToolOutcome(
                    f"{lookup[1]} {arguments[key]!r} was not found; look it up again before proposing.",
                    is_error=True,
                )
            context[label] = found.structured_content
        if self._awaits_reply(which, arguments, options):
            context[AWAIT_REPLY] = True
        if self.last_slots and (which == ("calendar", "create_event") or context.get(AWAIT_REPLY)):
            context["slots"] = self.last_slots
        proposal = await self.actions.propose(
            NewProposal(
                agent=agent,
                server=hosted.server.name,
                tool=hosted.tool.name,
                arguments=arguments,
                input_schema=hosted.tool.input_schema,
                untrusted_sources=set(self.untrusted_seen),
                context=context,
                known_addresses=set(self.addresses_trusted),
                untrusted_addresses=self.addresses_untrusted - self.addresses_trusted,
            )
        )
        return ToolOutcome(
            f"Ready for the owner's approval (not done yet): {proposal.title}. The owner sees it as a card "
            "and confirms with one click. Do not call this tool again for the same action. In your report, "
            "say what you prepared and that it is waiting for the owner's approval."
        )
