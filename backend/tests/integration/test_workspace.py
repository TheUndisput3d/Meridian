"""The Inbox, Calendar and Tasks endpoints read through the MCP servers."""

from datetime import date, timedelta

import httpx
import pytest
from pydantic import SecretStr

from meridian.google.fake import FakeGoogle
from meridian.google.models import GoogleError
from meridian.mcp_servers.hub import build_servers

pytestmark = pytest.mark.integration


async def make_client(database, *, mode: str, source=None):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(_env_file=None, environment="test", secret_key=SecretStr("t" * 48), google_mode=mode)
    servers = build_servers(source) if source else None
    app = create_app(settings, database=database, mcp_in_process=servers)
    login_limiter._hits.clear()
    return app


@pytest.fixture
async def demo(clean_database):
    google = FakeGoogle()

    async def source():
        return google

    app = await make_client(clean_database, mode="demo", source=source)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        yield http


async def test_inbox_and_thread(demo) -> None:
    inbox = (await demo.get("/api/workspace/inbox")).json()
    assert inbox["messages"]
    first = inbox["messages"][0]
    thread = (await demo.get(f"/api/workspace/threads/{first['thread_id']}")).json()
    assert thread["messages"][0]["body"]

    dana = (await demo.get("/api/workspace/inbox", params={"q": "from:dana"})).json()["messages"]
    assert all("dana" in m["sender"]["email"] for m in dana)


async def test_events_default_to_this_week(demo) -> None:
    body = (await demo.get("/api/workspace/events")).json()
    assert body["timezone"] == "Europe/London"
    assert body["events"]
    bad = await demo.get("/api/workspace/events", params={"start": "2026-01-10", "end": "2026-01-01"})
    assert bad.status_code == 422
    far = date.today() + timedelta(days=100)
    assert (await demo.get("/api/workspace/events", params={"end": far.isoformat()})).status_code == 422


async def test_tasks(demo) -> None:
    tasks = (await demo.get("/api/workspace/tasks")).json()["tasks"]
    assert tasks
    assert {t["status"] for t in tasks} == {"open"}


async def test_unknown_thread_is_a_clean_error(demo) -> None:
    response = await demo.get("/api/workspace/threads/nope")
    assert response.status_code == 502
    assert response.json()["detail"]


async def test_requires_login(clean_database) -> None:
    app = await make_client(clean_database, mode="demo")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        assert (await http.get("/api/workspace/inbox")).status_code == 401


async def test_real_mode_without_google_says_connect_first(clean_database) -> None:
    app = await make_client(clean_database, mode="real")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        response = await http.get("/api/workspace/tasks")
        assert response.status_code == 409
        assert response.json()["reconnect"] is True


async def test_revoked_grant_surfaces_as_reconnect(clean_database, monkeypatch) -> None:
    async def revoked():
        raise GoogleError("Google rejected Meridian's access", reconnect=True)

    app = await make_client(clean_database, mode="demo", source=revoked)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        response = await http.get("/api/workspace/inbox")
        assert response.status_code == 409


async def test_hub_unreachable_is_503(clean_database) -> None:
    app = await make_client(clean_database, mode="demo")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        assert (await http.get("/api/workspace/inbox")).status_code == 503


def test_in_process_servers_are_refused_outside_tests() -> None:
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(_env_file=None, environment="development", secret_key=SecretStr("t" * 48))
    with pytest.raises(ValueError, match="only allowed in tests"):
        create_app(settings, mcp_in_process={})
