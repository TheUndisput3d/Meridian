from meridian.core.logging import REDACTED, redact_sensitive


def test_top_level_sensitive_keys_are_redacted() -> None:
    event = redact_sensitive(None, "info", {"event": "login", "password": "hunter2", "user": "me"})
    assert event == {"event": "login", "password": REDACTED, "user": "me"}


def test_nested_message_content_is_redacted() -> None:
    event = redact_sensitive(
        None, "info", {"event": "sent", "message": {"to": "a@b.c", "body": "secret plans", "headers": []}}
    )
    assert event["message"] == {"to": "a@b.c", "body": REDACTED, "headers": []}


def test_redaction_reaches_dicts_inside_lists() -> None:
    event = redact_sensitive(None, "info", {"event": "batch", "items": [{"refresh_token": "abc"}]})
    assert event["items"] == [{"refresh_token": REDACTED}]
