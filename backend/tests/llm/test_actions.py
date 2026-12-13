"""Tool use through schema-constrained steps, for models with unreliable tool calling."""

from __future__ import annotations

import json

import pytest

from meridian.llm import actions
from meridian.llm.adapters.base import complete
from meridian.llm.adapters.fake import ScriptedLLM, Step
from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.gateway import Gateway
from meridian.llm.types import ChatRequest, Message, TextDelta, ToolCall, ToolResult, ToolSpec

from .test_openai_compat_adapter import FakeHost, chunk, sse

CREATE_EVENT = ToolSpec(
    "calendar__create_event",
    "Create an event.",
    {
        "type": "object",
        "title": "create_eventArguments",
        "properties": {
            "title": {"type": "string", "title": "Title"},
            "start": {"type": "string", "title": "Start"},
            "guests": {"$ref": "#/$defs/Guests", "default": None},
        },
        "required": ["title", "start"],
        "$defs": {"Guests": {"type": "array", "items": {"type": "string"}, "title": "Guests"}},
    },
)
HAND_OVER = ToolSpec(
    "hand_over",
    "Pass the conversation on.",
    {"type": "object", "properties": {"to": {"type": "string", "enum": ["mail"]}}, "required": ["to"]},
)


def keys_in_order(schema: dict) -> list[str]:
    return list(schema["properties"])


def test_keys_are_in_an_order_that_survives_sorting() -> None:
    """Ollama sorts a schema's keys. The model must think before it picks a tool, and pick the tool
    before it writes the arguments, so the key names have to be in alphabetical order already."""
    schema = actions.step_schema([CREATE_EVENT, HAND_OVER])
    assert keys_in_order(schema) == sorted(keys_in_order(schema)) == ["thought", "use"]
    for option in schema["properties"]["use"]["anyOf"]:
        assert keys_in_order(option) == sorted(keys_in_order(option)) == ["tool", "with"]
    tools = [o["properties"]["tool"]["const"] for o in schema["properties"]["use"]["anyOf"]]
    assert tools == ["calendar__create_event", "hand_over", actions.REPLY]


def test_an_argument_named_title_is_kept_and_refs_are_inlined() -> None:
    arguments = actions.declared_schema(CREATE_EVENT)
    assert set(arguments["properties"]) == {"title", "start", "guests"}
    assert arguments["properties"]["title"] == {"type": "string"}  # the annotation is gone, not the argument
    assert arguments["properties"]["guests"] == {"type": "array", "items": {"type": "string"}}
    assert arguments["additionalProperties"] is False
    assert "$defs" not in arguments
    assert "title" not in arguments
    assert "$ref" not in json.dumps(arguments)


BOOK = ToolSpec(
    "book",
    "Book a room.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "start": {"type": "string", "pattern": "^[0-9]{2}:[0-9]{2}$", "description": "local time"},
            "end": {"type": "string"},
            "rooms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "floor": {"type": "integer"}},
                    "required": ["name"],
                },
            },
        },
        "required": ["title", "start", "end"],
    },
)


def test_parameters_are_written_in_the_order_the_tool_declares() -> None:
    """Ollama sorts keys, so `end` would be asked for before `start` (and came out wrong every time
    on the 4B model). The numbers make sorted order the declared order, at every level."""
    arguments = actions.arguments_schema(BOOK)
    names = list(arguments["properties"])
    assert names == sorted(names) == ["1_title", "2_start", "3_end", "4_rooms"]
    assert arguments["required"] == ["1_title", "2_start", "3_end"]
    room = arguments["properties"]["4_rooms"]["items"]
    assert list(room["properties"]) == ["1_name", "2_floor"]
    assert room["required"] == ["1_name"]
    # One parameter needs no number, and the closing action keeps its plain `text`.
    assert list(actions.arguments_schema(HAND_OVER)["properties"]) == ["to"]
    # Ten or more are padded, so that 10 does not sort before 2.
    many = ToolSpec(
        "m", "", {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(11)}}
    )
    names = list(actions.arguments_schema(many)["properties"])
    assert names == sorted(names)
    assert (names[0], names[-1]) == ("01_p0", "11_p10")


def test_a_step_is_parsed_back_to_the_declared_names_and_replayed_as_written() -> None:
    written = {
        "1_title": "Sync",
        "2_start": "14:00",
        "3_end": "15:00",
        "4_rooms": [{"1_name": "Blue", "2_floor": 2}],
    }
    raw = json.dumps({"thought": "x", "use": {"tool": "book", "with": written}})
    _, [call], _ = actions.parse_step(raw, [BOOK])
    declared = {"title": "Sync", "start": "14:00", "end": "15:00", "rooms": [{"name": "Blue", "floor": 2}]}
    assert call.arguments == declared
    # A call that was not written as a step (another model made it) is replayed in the same form.
    replayed = actions.step_text(
        Message(role="assistant", tool_calls=[ToolCall("c", "book", declared)]), [BOOK]
    )
    assert json.loads(replayed) == {"use": {"tool": "book", "with": written}}
    assert list(json.loads(replayed)["use"]["with"]) == ["1_title", "2_start", "3_end", "4_rooms"]
    # A name the tool doesn't declare is passed through for the tool to refuse.
    odd = json.dumps({"use": {"tool": "book", "with": {"1_title": "S", "colour": "red"}}})
    assert actions.parse_step(odd, [BOOK])[1][0].arguments == {"title": "S", "colour": "red"}


def test_the_router_step_has_no_closing_action() -> None:
    schema = actions.step_schema([HAND_OVER], closing=False)
    assert [o["properties"]["tool"]["const"] for o in schema["properties"]["use"]["anyOf"]] == ["hand_over"]
    guide = actions.tool_guide([HAND_OVER], closing=False)
    assert actions.REPLY not in guide
    assert actions.REPLY in actions.tool_guide([HAND_OVER])


def test_the_guide_lists_every_tool_and_the_reply() -> None:
    guide = actions.tool_guide([CREATE_EVENT, HAND_OVER])
    assert "## calendar__create_event\nCreate an event." in guide
    assert '- 1_title (required, {"type":"string"})' in guide
    assert "- 3_guests (optional" in guide
    # A pattern is the grammar's business; the guide gives the description.
    assert '- 2_start (required, {"type":"string"}): local time' in actions.tool_guide([BOOK])
    assert f"## {actions.REPLY}" in guide
    assert "It reaches only the owner and does nothing else" in guide


def test_history_is_replayed_as_steps_and_labelled_results() -> None:
    written = '{"thought": "Book it.", "use": {"tool": "calendar__create_event", "with": {"title": "Sync"}}}'
    history = [
        Message.user("book a sync"),
        Message(
            role="assistant",
            tool_calls=[ToolCall("c1", "calendar__create_event", {"title": "Sync"})],
            native={actions.NATIVE_KEY: written},
        ),
        Message(role="user", tool_results=[ToolResult("c1", "start is required", is_error=True)]),
        Message(role="assistant", tool_calls=[ToolCall("c2", "hand_over", {"to": "mail"})]),
        Message(role="user", tool_results=[ToolResult("c2", "Handed over.")]),
        Message(role="assistant", text="Done."),
    ]
    out = actions.api_messages("You are Meridian.", history, [HAND_OVER])
    assert out[0]["role"] == "system"
    assert out[0]["content"].startswith("You are Meridian.\n")
    assert "## hand_over" in out[0]["content"]
    assert out[2] == {"role": "assistant", "content": written}  # exactly what the model wrote
    assert out[3] == {"role": "user", "content": "[calendar__create_event failed]\nstart is required"}
    assert json.loads(out[4]["content"]) == {"use": {"tool": "hand_over", "with": {"to": "mail"}}}
    assert out[5]["content"] == "[Result of hand_over]\nHanded over."
    assert json.loads(out[6]["content"]) == {
        "use": {"tool": actions.REPLY, "with": {"1_text": "Done.", "2_awaiting_answer": False}}
    }
    assert all(m["role"] in ("system", "user", "assistant") for m in out)


def test_parse_step() -> None:
    text, calls, waiting = actions.parse_step(
        '{"thought": "x", "use": {"tool": "hand_over", "with": {"to": "mail"}}}'
    )
    assert (text, waiting) == ("", False)
    assert [(c.name, c.arguments) for c in calls] == [("hand_over", {"to": "mail"})]
    said = {"1_text": "Hi there", "2_awaiting_answer": False}
    assert actions.parse_step(json.dumps({"thought": "x", "use": {"tool": actions.REPLY, "with": said}})) == (
        "Hi there",
        [],
        False,
    )


def test_the_closing_step_says_whether_the_agent_waits_for_the_owner() -> None:
    """ "Which Sam?" and "The email is ready" both end an agent's part, and only the agent knows
    which of the two it wrote. It says so, after the text."""
    reply = next(
        o
        for o in actions.step_schema([])["properties"]["use"]["anyOf"]
        if o["properties"]["tool"]["const"] == actions.REPLY
    )
    assert list(reply["properties"]["with"]["properties"]) == ["1_text", "2_awaiting_answer"]
    assert reply["properties"]["with"]["required"] == ["1_text", "2_awaiting_answer"]
    asked = {"1_text": "Which Sam do you mean?", "2_awaiting_answer": True}
    raw = json.dumps({"thought": "Two Sams.", "use": {"tool": actions.REPLY, "with": asked}})
    assert actions.parse_step(raw) == ("Which Sam do you mean?", [], True)
    # Kept on the message, it is replayed as it was written.
    message = Message(role="assistant", text="Which Sam do you mean?", native={actions.AWAITING: True})
    assert json.loads(actions.step_text(message))["use"]["with"] == asked
    guide = actions.tool_guide([])
    assert "- 2_awaiting_answer (required" in guide
    assert "true only if the text asks the owner something" in guide
    for broken in (
        '{"thought": "x", "use": {"tool": "rep',
        '{"thought": "x"}',
        '{"use": {"tool": "t", "with": 3}}',
    ):
        with pytest.raises((ValueError, KeyError, TypeError)):
            actions.parse_step(broken)


@pytest.mark.parametrize("size", [1, 2, 3, 7, 500])
def test_the_reply_is_streamed_out_of_the_json_as_it_arrives(size: int) -> None:
    reply = 'Line one.\nShe said "hi" \\ é ☂ done'
    said = {"1_text": reply, "2_awaiting_answer": False}
    raw = json.dumps({"thought": 'not "this"', "use": {"tool": actions.REPLY, "with": said}})
    stream = actions.ReplyStream()
    shown = "".join(stream.feed(raw[i : i + size]) for i in range(0, len(raw), size))
    assert shown == reply
    assert stream.raw == raw


def test_nothing_is_streamed_for_a_tool_call() -> None:
    stream = actions.ReplyStream()
    raw = '{"thought": "I will finish later", "use": {"tool": "hand_over", "with": {"to": "mail"}}}'
    assert stream.feed(raw) == ""


# ------------------------------------------------------------------------------ through the adapter


def step_stream(step: dict, pieces: int = 4) -> bytes:
    raw = json.dumps(step)
    size = max(len(raw) // pieces, 1)
    chunks = [chunk({"content": raw[i : i + size]}) for i in range(0, len(raw), size)]
    usage = {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}
    return sse([*chunks, chunk({}, finish="stop"), chunk(None, usage=usage)])


def constrained(**overrides) -> ChatRequest:
    base = {
        "model": "qwen3:4b-instruct",
        "system": "sys",
        "messages": [Message.user("book a sync")],
        "tools": [CREATE_EVENT, HAND_OVER],
        "constrained_actions": True,
    }
    return ChatRequest(**(base | overrides))


async def test_a_tool_step_comes_back_as_an_ordinary_tool_call() -> None:
    step = {
        "thought": "Book it.",
        "use": {"tool": "calendar__create_event", "with": {"title": "Sync", "start": "x"}},
    }
    host = FakeHost(step_stream(step))
    response = await complete(host.adapter(), constrained())

    body = host.requests[0]
    assert "tools" not in body  # the model's own tool calling is not used
    assert body["response_format"]["json_schema"]["schema"] == actions.step_schema([CREATE_EVENT, HAND_OVER])
    assert "## calendar__create_event" in body["messages"][0]["content"]
    assert response.text == ""
    assert response.stop_reason == "tool_calls"
    assert [(c.name, c.arguments) for c in response.tool_calls] == [
        ("calendar__create_event", {"title": "Sync", "start": "x"})
    ]
    assert response.usage.input_tokens == 900
    # The step is kept as written, to be replayed unchanged on the next call.
    assert json.loads(response.message.native[actions.NATIVE_KEY]) == step


async def test_a_reply_step_streams_only_its_text() -> None:
    step = {"thought": "Greet.", "use": {"tool": actions.REPLY, "with": {"text": "Hello there, Alex."}}}
    host = FakeHost(step_stream(step, pieces=9))
    deltas = []
    response = None
    async for event in host.adapter().stream(constrained()):
        if isinstance(event, TextDelta):
            deltas.append(event.text)
        else:
            response = event.response
    assert "".join(deltas) == "Hello there, Alex."
    assert response is not None
    assert response.text == "Hello there, Alex."
    assert response.tool_calls == []
    assert response.stop_reason == "end"


async def test_a_step_cut_off_by_the_reply_limit_comes_back_empty() -> None:
    raw = '{"thought": "Greet.", "use": {"tool": "finish", "with": {"text": "Hello the'
    body = sse([chunk({"content": raw}), chunk({}, finish="length")])
    response = await complete(FakeHost(body).adapter(), constrained())
    # Nothing usable: the runtime asks again instead of acting on half a step.
    assert response.text == ""
    assert response.tool_calls == []
    assert response.stop_reason == "max_tokens"
    assert response.message.native == {}


async def test_the_last_step_of_a_turn_has_no_tools_but_keeps_the_format() -> None:
    written = '{"thought": "Look.", "use": {"tool": "hand_over", "with": {"to": "mail"}}}'
    history = [
        Message.user("hi"),
        Message(
            role="assistant",
            tool_calls=[ToolCall("c1", "hand_over", {"to": "mail"})],
            native={actions.NATIVE_KEY: written},
        ),
        Message(role="user", tool_results=[ToolResult("c1", "No more hand-overs.", is_error=True)]),
    ]
    step = {"thought": "Answer.", "use": {"tool": actions.REPLY, "with": {"text": "Sorry."}}}
    host = FakeHost(step_stream(step))
    response = await complete(host.adapter(), constrained(messages=history, tools=[]))
    options = host.requests[0]["response_format"]["json_schema"]["schema"]["properties"]["use"]["anyOf"]
    assert [o["properties"]["tool"]["const"] for o in options] == [actions.REPLY]
    assert response.text == "Sorry."


async def test_plain_chat_and_structured_output_are_not_constrained_steps() -> None:
    plain = sse([chunk({"content": "A summary."}), chunk({}, finish="stop")])
    host = FakeHost(plain, plain)
    summary = await complete(host.adapter(), constrained(tools=[]))
    assert summary.text == "A summary."
    assert "response_format" not in host.requests[0]
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    await complete(host.adapter(), constrained(output_schema=("Out", schema)))
    assert host.requests[1]["response_format"]["json_schema"]["name"] == "Out"
    assert host.requests[1]["tools"][0]["function"]["name"] == "calendar__create_event"


async def test_the_gateway_turns_it_on_only_for_models_with_weak_tool_calling() -> None:
    keys = {"ANTHROPIC_API_KEY": "k"}
    catalog = load_catalog(default_config_dir(), keys)

    async def sent(mode_id: str) -> ChatRequest:
        mode = catalog.mode(mode_id)
        fake = ScriptedLLM([Step(text="ok")])
        provider = mode.roles["specialist"].model.provider.name
        gateway = Gateway(catalog, mode, env=keys, allow_paid=True, adapters={provider: fake})
        await gateway.complete("specialist", ChatRequest(model="", system="s", messages=[Message.user("x")]))
        return fake.requests[0]

    assert (await sent("open-local")).constrained_actions is True
    assert (await sent("claude-balanced")).constrained_actions is False
