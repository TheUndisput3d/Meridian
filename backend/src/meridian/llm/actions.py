"""Tool use through schema-constrained output, for models whose own tool calling is unreliable.

A small local model asked to "use tools" often drifts into prose at the moment it should act: it
describes the email instead of calling the tool, or says a card exists that it never created. The
cause is the output format, which lets it choose prose at every token.

Here every turn of the model is one JSON object, enforced by the server's grammar-constrained
decoding (``response_format`` json_schema)::

    {"thought": "...", "use": {"tool": "<one of the tools, or owner_chat>", "with": {...}}}

- ``thought`` comes first: a sentence or two on what the owner wants, what is done and what is next.
- ``use`` is exactly one tool, with arguments that match that tool's schema, or ``owner_chat``,
  which ends the agent's turn with its text for the owner.

The closing action is named after where the text goes, not after a verb. A small model picks the
action whose name echoes the request: asked to "reply to Jordan" it chose ``reply_to_owner`` and
wrote the email into the chat, and asked to tick off a finished task it chose ``finish`` and
claimed the task was done.

The order of the keys matters, because the model writes them one after the other: it must reason
before it chooses, choose the tool before it writes the arguments, and write a start time before
the end time that depends on it. Some servers (Ollama) sort a schema's keys before building the
grammar. Measured on Qwen3 4B with one event to fill in: with ``end`` asked for before ``start``
every attempt came out wrong, in declared order every attempt was right. So:

- the step's own key names are chosen to be in alphabetical order (thought, use; tool, with);
- a tool's parameters are numbered in the order the tool declares them (``1_title``, ``2_start``,
  ``3_end``), which is the order they then sort in. ``parse_step`` takes the numbers off again.

So acting and replying are the same kind of decision, made explicitly at every step, and a tool call
can never come out malformed. The agents and the runtime don't know about any of this: the adapter
turns the request's tools into this schema and turns the answer back into ordinary tool calls.
"""

from __future__ import annotations

import contextlib
import json
import re
import uuid
from typing import Any

from meridian.llm.types import Message, ToolCall, ToolSpec

REPLY = "owner_chat"
# With its text, the closing action says whether the agent is waiting for the owner's answer. An
# agent that has asked "which Sam?" knows it has; nobody downstream should have to guess that from
# the wording. Kept on the assistant message under this key.
AWAITING = "awaiting_answer"
# Where an assistant message keeps the exact JSON the model wrote, so it is replayed unchanged.
NATIVE_KEY = "actions"
# A guard against a thought that never ends, not a budget: a thought cut off in the middle loses
# its conclusion (at 240 the router's "…the reminder is a task, so" ended there).
THOUGHT_CHARS = 400

GUIDE = """
# How you act

Every turn you write is one JSON object:
{"thought": "...", "use": {"tool": "<name>", "with": {...}}}

- "thought" is for you alone, one or two sentences: what the owner wants, what has already been done
  in this conversation, and which of your tools does the next step.
- "use" is exactly one tool from the list below, and "with" holds its arguments.
- Only a tool call does something. An email, event or task exists only if you called its tool and
  the result said so.
{closing}
Tools:
"""

CLOSING = """- "owner_chat" is this chat with the owner. Writing there ends your turn, so do the work first:
  use it when your part is done, or when you need the owner's answer before you can go on.
"""

REPLY_TOOL = ToolSpec(
    name=REPLY,
    description=(
        "Write text to the owner in this chat and end your turn. It reaches only the owner and does "
        "nothing else: it sends no email and changes nothing in their accounts."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            AWAITING: {
                "type": "boolean",
                "description": (
                    "true only if the text asks the owner something you need answered before the work "
                    "can go on (which of two people, a missing address); false when it says what was "
                    "done or found"
                ),
            },
        },
        "required": ["text", AWAITING],
    },
)


def _resolve(schema: Any, defs: dict[str, Any]) -> Any:
    """Inline ``$ref``s and drop keys the grammar has no use for."""
    if isinstance(schema, list):
        return [_resolve(item, defs) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[-1]
        return _resolve(defs.get(name, {}), defs)
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("$defs", "title", "default"):
            continue  # annotations of this schema
        if key == "properties" and isinstance(value, dict):
            # Here the keys are argument names (an event's "title"), not annotations: keep them all.
            out[key] = {name: _resolve(sub, defs) for name, sub in value.items()}
        else:
            out[key] = _resolve(value, defs)
    return out


def _numbered(properties: dict[str, Any]) -> dict[str, str]:
    """{declared name: the name it has in a step}. The number keeps the declared order when the
    server sorts the keys; a single parameter needs none."""
    if len(properties) < 2:
        return {name: name for name in properties}
    width = len(str(len(properties)))
    return {name: f"{index:0{width}d}_{name}" for index, name in enumerate(properties, 1)}


def _in_order(schema: Any) -> Any:
    """The schema with every object's properties numbered in declared order (through nested
    objects and array items)."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if isinstance(schema.get("items"), dict):
        out["items"] = _in_order(schema["items"])
    properties = schema.get("properties")
    if isinstance(properties, dict):
        names = _numbered(properties)
        out["properties"] = {names[name]: _in_order(spec) for name, spec in properties.items()}
        if isinstance(schema.get("required"), list):
            out["required"] = [names.get(name, name) for name in schema["required"]]
    return out


def _declared(value: Any, schema: Any) -> Any:
    """Arguments written with numbered names, under the names the tool declares."""
    if not isinstance(schema, dict):
        return value
    if isinstance(value, list):
        return [_declared(item, schema.get("items")) for item in value]
    properties = schema.get("properties")
    if not isinstance(value, dict) or not isinstance(properties, dict):
        return value
    names = {numbered: name for name, numbered in _numbered(properties).items()}
    return {
        names.get(key, key): _declared(item, properties.get(names.get(key, key)))
        for key, item in value.items()
    }


def _as_written(value: Any, schema: Any) -> Any:
    """The reverse of ``_declared``: arguments as a step writes them, in declared order."""
    if not isinstance(schema, dict):
        return value
    if isinstance(value, list):
        return [_as_written(item, schema.get("items")) for item in value]
    properties = schema.get("properties")
    if not isinstance(value, dict) or not isinstance(properties, dict):
        return value
    names = _numbered(properties)
    known = {
        names[name]: _as_written(value[name], spec) for name, spec in properties.items() if name in value
    }
    return known | {key: item for key, item in value.items() if key not in properties}


def declared_schema(tool: ToolSpec) -> dict[str, Any]:
    """The tool's arguments as the tool declares them, ready for a grammar."""
    schema = _resolve(tool.input_schema, tool.input_schema.get("$defs", {}))
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    schema["additionalProperties"] = False
    return dict(schema)


def arguments_schema(tool: ToolSpec) -> dict[str, Any]:
    """The tool's arguments as a step writes them: the parameters numbered in declared order."""
    ordered: dict[str, Any] = _in_order(declared_schema(tool))
    return ordered


def step_schema(tools: list[ToolSpec], *, closing: bool = True) -> dict[str, Any]:
    """The JSON schema of one turn: a thought, then one action out of the tools or a reply.
    Without ``closing`` the reply is not offered: the step must use a tool."""

    def action(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"tool": {"const": name}, "with": arguments},
            "required": ["tool", "with"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "thought": {"type": "string", "maxLength": THOUGHT_CHARS},
            "use": {
                "anyOf": [
                    *(action(t.name, arguments_schema(t)) for t in tools),
                    *([action(REPLY, arguments_schema(REPLY_TOOL))] if closing else []),
                ]
            },
        },
        "required": ["thought", "use"],
        "additionalProperties": False,
    }


def tool_guide(tools: list[ToolSpec], *, closing: bool = True) -> str:
    """The tools, described in the system prompt (the schema enforces them; this explains them)."""
    parts = [GUIDE.replace("{closing}", CLOSING if closing else "").rstrip()]
    for tool in [*tools, *([REPLY_TOOL] if closing else [])]:
        schema = arguments_schema(tool)
        required = set(schema.get("required", []))
        lines = [f"\n## {tool.name}", tool.description.strip()]
        for name, spec in schema.get("properties", {}).items():
            # The description says what a pattern means; the grammar holds the model to it.
            detail = {k: v for k, v in spec.items() if k not in ("description", "pattern")}
            note = f": {spec['description']}" if isinstance(spec, dict) and spec.get("description") else ""
            need = "required" if name in required else "optional"
            lines.append(f"- {name} ({need}, {json.dumps(detail, separators=(',', ':'))}){note}")
        parts.append("\n".join(lines))
    return "\n".join(parts)


def step_text(message: Message, tools: list[ToolSpec] | None = None) -> str:
    """An assistant turn as the JSON step it was (or would have been) written as."""
    raw = message.native.get(NATIVE_KEY)
    if isinstance(raw, str) and raw:
        return raw
    if message.tool_calls:
        call = message.tool_calls[0]
        tool = next((t for t in tools or [] if t.name == call.name), None)
        written = _as_written(call.arguments, declared_schema(tool)) if tool else call.arguments
        return json.dumps({"use": {"tool": call.name, "with": written}}, ensure_ascii=False)
    said = {"text": message.text, AWAITING: bool(message.native.get(AWAITING))}
    written = _as_written(said, declared_schema(REPLY_TOOL))
    return json.dumps({"use": {"tool": REPLY, "with": written}}, ensure_ascii=False)


def api_messages(
    system: str, messages: list[Message], tools: list[ToolSpec], *, closing: bool = True
) -> list[dict[str, Any]]:
    """The conversation as plain chat messages: steps as JSON, tool results as labelled user text."""
    guide = tool_guide(tools, closing=closing)
    out: list[dict[str, Any]] = [{"role": "system", "content": f"{system.rstrip()}\n{guide}"}]
    names: dict[str, str] = {}
    for message in messages:
        if message.role == "assistant":
            names.update({c.id: c.name for c in message.tool_calls})
            out.append({"role": "assistant", "content": step_text(message, tools)})
            continue
        parts = []
        for result in message.tool_results:
            name = names.get(result.call_id, "tool")
            label = f"[{name} failed]" if result.is_error else f"[Result of {name}]"
            parts.append(f"{label}\n{result.content}")
        if message.text:
            parts.append(message.text)
        out.append({"role": "user", "content": "\n\n".join(parts)})
    return out


def parse_step(raw: str, tools: list[ToolSpec] | None = None) -> tuple[str, list[ToolCall], bool]:
    """(reply text, tool calls, whether the reply waits for the owner's answer) from one step, the
    arguments under the names the tool declares. Raises ``ValueError`` if it is not a complete step."""
    step = json.loads(raw)
    action = step["use"]
    name, arguments = str(action["tool"]), action.get("with") or {}
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be an object")
    if name == REPLY:
        said = _declared(arguments, declared_schema(REPLY_TOOL))
        return str(said.get("text", "")), [], said.get(AWAITING) is True
    tool = next((t for t in tools or [] if t.name == name), None)
    if tool is not None:
        arguments = _declared(arguments, declared_schema(tool))
    return "", [ToolCall(id=f"call_{uuid.uuid4().hex[:10]}", name=name, arguments=arguments)], False


_REPLY_START = re.compile(rf'"tool"\s*:\s*"{REPLY}"\s*,\s*"with"\s*:\s*\{{\s*"(?:\d+_)?text"\s*:\s*"')
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


class ReplyStream:
    """Pulls the reply's text out of the JSON while it is still being written, so the owner sees the
    answer appear as it is generated."""

    def __init__(self) -> None:
        self._raw = ""
        self._start: int | None = None
        self._read = 0  # how far into the raw text the reply has been decoded
        self._done = False

    def feed(self, delta: str) -> str:
        self._raw += delta
        if self._done:
            return ""
        if self._start is None:
            found = _REPLY_START.search(self._raw)
            if found is None:
                return ""
            self._start = self._read = found.end()
        out: list[str] = []
        raw, i = self._raw, self._read
        while i < len(raw):
            char = raw[i]
            if char == '"':
                self._done = True
                break
            if char != "\\":
                out.append(char)
                i += 1
                continue
            if i + 1 >= len(raw):
                break  # the escape is not complete yet
            code = raw[i + 1]
            if code == "u":
                if i + 6 > len(raw):
                    break
                with contextlib.suppress(ValueError):
                    out.append(chr(int(raw[i + 2 : i + 6], 16)))
                i += 6
                continue
            out.append(_ESCAPES.get(code, code))
            i += 2
        self._read = i
        return "".join(out)

    @property
    def raw(self) -> str:
        return self._raw
