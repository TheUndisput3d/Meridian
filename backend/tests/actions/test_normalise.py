from meridian.actions.proposals import describe, normalise

SCHEMA = {
    "properties": {
        "to": {"type": "array", "items": {"type": "string"}},
        "cc": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}], "default": None},
        "subject": {"type": "string"},
        "reply_to_thread_id": {"type": "string", "default": ""},
        "approval_token": {"type": "string", "default": ""},
    }
}


def test_fills_defaults_and_drops_unknown_keys_and_the_token() -> None:
    args = normalise(
        {"to": ["a@b.example"], "subject": "Hi", "bcc": ["x@y.example"], "approval_token": "t"}, SCHEMA
    )
    assert args == {"to": ["a@b.example"], "cc": None, "subject": "Hi", "reply_to_thread_id": ""}


def test_null_for_a_non_nullable_parameter_means_not_given() -> None:
    args = normalise({"to": ["a@b.example"], "subject": "Hi", "reply_to_thread_id": None, "cc": None}, SCHEMA)
    assert args["reply_to_thread_id"] == ""
    assert args["cc"] is None


def test_titles() -> None:
    assert describe("gmail", "send_email", {"to": ["a@b.example"], "subject": "Hi"}) == (
        "email",
        "Email to a@b.example: Hi",
    )
    assert describe("x", "y", {})[0] == "action"


def test_event_titles_show_a_readable_time() -> None:
    kind, title = describe("calendar", "create_event", {"title": "Sync", "start": "2027-01-15T14:00"})
    assert (kind, title) == ("event", "New event: Sync · Fri 15 Jan, 14:00")
