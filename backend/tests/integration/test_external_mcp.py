"""The external MCP endpoint: personal access tokens, read-only tools only, real MCP client."""

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr

from .support import KEY

pytestmark = pytest.mark.integration


@asynccontextmanager
async def running(app):
    """The app's lifespan in a task of its own: the MCP session manager's task group must be entered
    and exited in the same task, and pytest fixtures set up and tear down in different ones."""
    started, stop = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    task = asyncio.create_task(run())
    await started.wait()
    try:
        yield
    finally:
        stop.set()
        await task


@pytest.fixture
async def external(clean_database, servers):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(
        _env_file=None,
        environment="test",
        secret_key=SecretStr("t" * 48),
        approval_signing_key=SecretStr(KEY),
        external_mcp_enabled=True,
    )
    app = create_app(settings, database=clean_database, mcp_in_process=servers)
    login_limiter._hits.clear()
    async with (
        running(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        yield app, http


def mcp_client(app, token: str | None) -> Client:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=headers
    )
    return Client(streamable_http_client("http://testserver/api/mcp", http_client=http))


async def test_tokens_are_shown_once_and_only_read_only_tools_are_exposed(external) -> None:
    app, http = external
    listed = (await http.get("/api/tokens")).json()
    assert listed == {"enabled": True, "url": "http://localhost:8080/api/mcp", "tokens": []}
    created = await http.post("/api/tokens", json={"name": "Claude Code"})
    assert created.status_code == 201
    token = created.json()["token"]
    assert token.startswith("mrd_")
    assert "token" not in (await http.get("/api/tokens")).json()["tokens"][0]

    async with mcp_client(app, token) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert {"gmail__search_messages", "calendar__list_events", "memory__recall"} <= names
        assert not {n for n in names if n.endswith(("send_email", "create_event", "remember"))}

        found = await client.call_tool(
            "calendar__list_events", {"start": "2026-12-01T00:00:00Z", "end": "2026-12-20T00:00:00Z"}
        )
        assert not found.is_error, found.content

        refused = await client.call_tool(
            "gmail__send_email", {"to": ["x@y.example"], "subject": "s", "body": "b"}
        )
        assert refused.is_error
        assert "only read-only tools" in refused.content[0].text

    rows = (await http.get("/api/tokens")).json()["tokens"]
    assert rows[0]["last_used_at"] is not None


async def test_missing_unknown_and_revoked_tokens_are_refused(external) -> None:
    app, http = external
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as raw:
        assert (await raw.post("/api/mcp", json={})).status_code == 401
        bad = await raw.post("/api/mcp", json={}, headers={"Authorization": "Bearer mrd_not-a-token"})
        assert bad.status_code == 401

    # The owner's session cookie is not a token.
    assert (await http.post("/api/mcp", json={})).status_code == 401

    created = (await http.post("/api/tokens", json={"name": "old laptop"})).json()
    assert (await http.delete(f"/api/tokens/{created['id']}")).status_code == 204
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as raw:
        revoked = await raw.post("/api/mcp", json={}, headers={"Authorization": f"Bearer {created['token']}"})
        assert revoked.status_code == 401


async def test_the_endpoint_is_off_by_default(api) -> None:
    assert (await api.post("/api/mcp", json={})).status_code in (404, 405)
    assert (await api.get("/api/tokens")).json()["enabled"] is False
