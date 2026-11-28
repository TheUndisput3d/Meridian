"""Fixtures for integration tests that run the MCP servers in-process against FakeGoogle."""

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from pydantic import SecretStr

from meridian.actions.sink import DbActionSink
from meridian.agents.tools import RunScope
from meridian.conversations.models import Conversation
from meridian.google.fake import FakeGoogle
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import ServerConfig
from meridian.mcp_host.toolbox import MCPToolBox
from meridian.mcp_servers.approval import ApprovalVerifier
from meridian.mcp_servers.hub import build_servers

from .support import ASSIGNMENTS, KEY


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
    async def open_box(review=None):
        events: list[tuple[str, dict]] = []

        async def emit(kind, data):
            events.append((kind, data))

        configs = [
            ServerConfig(
                name=n, title=n.title(), transport="http", untrusted_content=n in ("gmail", "calendar")
            )
            for n in servers
        ]
        scope = RunScope(run_id=uuid.uuid4(), conversation_id=conversation, emit=emit, review=review)
        async with MCPHost(configs, in_process=servers) as host:
            toolbox = MCPToolBox(host, ASSIGNMENTS, actions=DbActionSink(clean_database, scope))
            toolbox.events = events  # type: ignore[attr-defined]
            yield toolbox

    return open_box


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
