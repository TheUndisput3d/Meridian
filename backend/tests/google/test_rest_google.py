"""RestGoogle against simulated Google REST responses (httpx.MockTransport; no network)."""

import base64
import json
from datetime import UTC, date, datetime

import httpx
import pytest

from meridian.google.models import GoogleError, NotFoundError
from meridian.google.rest import RestGoogle, body_text, html_to_text
from meridian.mcp_servers.hub import ApiTokenProvider


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def meta(mid: str, sender: str, subject: str, labels: list[str]) -> dict:
    return {
        "id": mid,
        "threadId": f"t-{mid}",
        "labelIds": labels,
        "snippet": "Hi Alex &amp; team",
        "internalDate": "1765353600000",
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": "Alex <alex@gmail.example>, bob@x.example"},
                {"name": "Subject", "value": subject},
                {"name": "Message-ID", "value": f"<{mid}@mail.example>"},
            ]
        },
    }


class Google:
    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.status: int | None = None
        self.error_message = ""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["authorization"] == "Bearer tok"
        if self.status:
            return httpx.Response(self.status, json={"error": {"message": self.error_message}})
        path = request.url.path
        q = request.url.params
        if path.endswith("/messages"):
            assert q["q"] == "from:dana"
            return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})
        if "/messages/" in path:
            mid = path.rsplit("/", 1)[1]
            assert q["format"] == "metadata"
            return httpx.Response(
                200, json=meta(mid, '"Dana Reyes" <dana@acme.example>', f"S {mid}", ["INBOX", "UNREAD"])
            )
        if "/threads/" in path:
            message = meta("m1", "dana@acme.example", "Renewal", ["INBOX"])
            message["payload"] |= {
                "mimeType": "multipart/alternative",
                "parts": [
                    {
                        "mimeType": "text/html",
                        "body": {"data": b64("<p>Hello <b>Alex</b></p><script>x()</script>")},
                    },
                    {"mimeType": "application/pdf", "filename": "a.pdf", "body": {"attachmentId": "a"}},
                ],
            }
            return httpx.Response(200, json={"messages": [message]})
        if path.endswith("/calendars/primary/events"):
            assert q["singleEvents"] == "true"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "e1",
                            "summary": "Design review",
                            "start": {"dateTime": "2026-12-11T14:00:00+00:00"},
                            "end": {"dateTime": "2026-12-11T15:00:00+00:00"},
                            "hangoutLink": "https://meet.google.com/abc",
                            "attendees": [
                                {"email": "alex@gmail.example", "self": True, "responseStatus": "accepted"},
                                {"email": "sam@x.example", "displayName": "Sam"},
                                {"resource": True},
                            ],
                        },
                        {"id": "e2", "start": {"date": "2026-12-12"}, "end": {"date": "2026-12-13"}},
                        {
                            "id": "e3",
                            "status": "cancelled",
                            "start": {"date": "2026-12-12"},
                            "end": {"date": "2026-12-13"},
                        },
                    ]
                },
            )
        if path.endswith("/freeBusy"):
            body = json.loads(request.content)
            assert [i["id"] for i in body["items"]] == ["sam@x.example", "nobody@x.example"]
            return httpx.Response(
                200,
                json={
                    "calendars": {
                        "sam@x.example": {
                            "busy": [{"start": "2026-12-11T10:00:00Z", "end": "2026-12-11T11:00:00Z"}]
                        }
                    }
                },
            )
        if path.endswith("people:searchContacts"):
            if not q["query"]:
                return httpx.Response(200, json={})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "person": {
                                "names": [{"displayName": "Dana Reyes"}],
                                "emailAddresses": [{"value": "dana@acme.example"}],
                                "organizations": [{"name": "Acme"}],
                            }
                        }
                    ]
                },
            )
        if path.endswith("otherContacts:search"):
            if not q["query"]:
                return httpx.Response(200, json={})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"person": {"emailAddresses": [{"value": "dana.k@else.example"}]}},
                        {"person": {"names": [{"displayName": "No email"}]}},
                    ]
                },
            )
        if path.endswith("/users/@me/lists"):
            return httpx.Response(200, json={"items": [{"id": "L1", "title": "My Tasks"}]})
        if path.endswith("/lists/L1/tasks"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "k1", "title": "No date", "status": "needsAction"},
                        {
                            "id": "k2",
                            "title": "Later",
                            "due": "2026-12-20T00:00:00.000Z",
                            "status": "needsAction",
                        },
                        {
                            "id": "k3",
                            "title": "Soon",
                            "due": "2026-12-12T00:00:00.000Z",
                            "status": "needsAction",
                        },
                    ]
                },
            )
        if path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "alex@gmail.example"})
        if path.endswith("/settings/timezone"):
            return httpx.Response(200, json={"value": "Europe/London"})
        return httpx.Response(404, json={"error": {"message": "not found"}})


@pytest.fixture
def google() -> Google:
    return Google()


@pytest.fixture
def client(google: Google) -> RestGoogle:
    async def token() -> str:
        return "tok"

    return RestGoogle(token, httpx.AsyncClient(transport=httpx.MockTransport(google)))


async def test_search_messages_reads_metadata(client) -> None:
    found = await client.search_messages("from:dana", 5)
    assert [m.id for m in found] == ["m1", "m2"]
    first = found[0]
    assert first.sender.name == "Dana Reyes"
    assert first.sender.email == "dana@acme.example"
    assert [p.email for p in first.to] == ["alex@gmail.example", "bob@x.example"]
    assert first.unread is True
    assert first.snippet == "Hi Alex & team"
    assert first.date == datetime(2025, 12, 10, 8, 0, tzinfo=UTC)


async def test_thread_body_falls_back_to_stripped_html_and_skips_attachments(client) -> None:
    thread = await client.get_thread("t-m1")
    message = thread.messages[0]
    assert message.body == "Hello Alex"
    assert message.rfc822_message_id == "<m1@mail.example>"


def test_body_prefers_plain_text_and_html_is_cleaned() -> None:
    payload = {
        "parts": [
            {"mimeType": "text/plain", "body": {"data": b64("plain one")}},
            {"mimeType": "text/html", "body": {"data": b64("<p>rich</p>")}},
        ]
    }
    assert body_text(payload) == "plain one"
    assert html_to_text("<style>a{}</style>A<br>B &lt;3") == "A\nB <3"


async def test_events_skip_cancelled_and_parse_all_day_and_meet(client) -> None:
    events = await client.list_events(datetime(2026, 12, 11, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC))
    assert [e.id for e in events] == ["e1", "e2"]
    review, all_day = events
    assert review.meet_link == "https://meet.google.com/abc"
    assert [a.email for a in review.attendees] == ["alex@gmail.example", "sam@x.example"]
    assert review.attendees[0].is_self
    assert review.attendees[0].response == "accepted"
    assert all_day.all_day
    assert all_day.title == "(no title)"


async def test_freebusy_returns_every_requested_email(client) -> None:
    busy = await client.freebusy(
        datetime(2026, 12, 11, tzinfo=UTC),
        datetime(2026, 12, 12, tzinfo=UTC),
        ["sam@x.example", "nobody@x.example"],
    )
    assert len(busy["sam@x.example"]) == 1
    assert busy["nobody@x.example"] == []


async def test_contacts_warm_up_once_and_merge_sources(client, google) -> None:
    found = await client.search_contacts("dana")
    assert [(c.name, c.source) for c in found] == [
        ("Dana Reyes", "contacts"),
        ("dana.k@else.example", "other_contacts"),
    ]
    assert found[0].organization == "Acme"
    await client.search_contacts("dana")
    warmups = [r for r in google.seen if "query" in r.url.params and r.url.params["query"] == ""]
    assert len(warmups) == 2  # one per endpoint, first search only


async def test_tasks_sorted_by_due_date_with_undated_last(client) -> None:
    tasks = await client.list_tasks()
    assert [t.title for t in tasks] == ["Soon", "Later", "No date"]
    assert tasks[0].due == date(2026, 12, 12)


async def test_profile_combines_gmail_and_calendar_timezone(client) -> None:
    profile = await client.profile()
    assert (profile.email, profile.timezone) == ("alex@gmail.example", "Europe/London")


@pytest.mark.parametrize(
    ("status", "message", "reconnect", "kind"),
    [
        (401, "", True, GoogleError),
        (403, "Request had insufficient authentication scopes.", True, GoogleError),
        (403, "Rate limit exceeded", False, GoogleError),
        (404, "", False, NotFoundError),
        (429, "", False, GoogleError),
    ],
)
async def test_errors_map_to_actionable_google_errors(
    client, google, status, message, reconnect, kind
) -> None:
    google.status, google.error_message = status, message
    with pytest.raises(kind) as caught:
        await client.list_task_lists()
    assert caught.value.reconnect is reconnect


async def test_token_provider_caches_and_reports_reconnect() -> None:
    calls = []
    state = {"status": 200}

    def api(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        if state["status"] == 409:
            return httpx.Response(
                409, json={"title": "Google unavailable", "detail": "Google needs to be reconnected"}
            )
        return httpx.Response(200, json={"access_token": "tok", "expires_at": 4102444800})

    provider = ApiTokenProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(api)), "http://api:8000/", "s" * 40
    )
    assert await provider() == "tok"
    assert await provider() == "tok"
    assert len(calls) == 1
    assert str(calls[0].url) == "http://api:8000/api/internal/google/access-token"

    provider._cached = None
    state["status"] = 409
    with pytest.raises(GoogleError) as caught:
        await provider()
    assert caught.value.reconnect
    assert "reconnected" in str(caught.value)
