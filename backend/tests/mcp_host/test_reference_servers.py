"""The official reference servers (time, fetch) over stdio, and the fetch SSRF guard."""

import socket
import sys

import pytest

from meridian.llm.catalog import default_config_dir
from meridian.mcp_host.host import MCPHost
from meridian.mcp_host.registry import load_servers
from meridian.mcp_host.toolbox import MCPToolBox
from meridian.mcp_host.url_guard import BlockedURL, ensure_public_url

ENV = {"MCP_PYTHON": sys.executable}


def reference_servers():
    return [
        s for s in load_servers(default_config_dir() / "mcp_servers.yaml", ENV) if s.name in ("time", "fetch")
    ]


def fake_dns(monkeypatch, answers: dict[str, list[str]]) -> None:
    async def getaddrinfo(self, host, port, **kwargs):
        if host not in answers:
            raise socket.gaierror("unknown host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in answers[host]]

    monkeypatch.setattr("asyncio.unix_events._UnixSelectorEventLoop.getaddrinfo", getaddrinfo, raising=False)
    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/api/internal/google/access-token",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://[::ffff:192.168.1.1]/",
        "file:///etc/passwd",
        "gopher://example.com/",
        "https://user:pw@example.com/",
        "http:///nohost",
    ],
)
async def test_private_and_odd_urls_are_blocked(url) -> None:
    with pytest.raises(BlockedURL):
        await ensure_public_url(url)


async def test_names_are_resolved_before_deciding(monkeypatch) -> None:
    fake_dns(
        monkeypatch,
        {
            "api": ["172.18.0.4"],
            "example.com": ["93.184.215.14"],
            "mixed.example": ["93.184.215.14", "10.1.1.1"],
        },
    )
    with pytest.raises(BlockedURL, match="private or internal"):
        await ensure_public_url("http://api:8000/healthz")
    with pytest.raises(BlockedURL, match="private or internal"):
        await ensure_public_url("https://mixed.example/")
    with pytest.raises(BlockedURL, match="Could not resolve"):
        await ensure_public_url("https://nowhere.invalid/")
    await ensure_public_url("https://example.com/page")


async def test_reference_servers_run_over_stdio() -> None:
    async with MCPHost(reference_servers()) as host:
        assert host.unavailable == {}
        names = {t.tool.name for t in host.tools("time")}
        assert {"get_current_time", "convert_time"} <= names
        assert all(t.decision == "auto" for t in host.tools("time") + host.tools("fetch"))

        toolbox = MCPToolBox(host, {"calendar": ("time",), "research": ("fetch",)})
        now = await toolbox.call("calendar", "time__get_current_time", {"timezone": "Europe/London"})
        assert not now.is_error
        assert '"timezone":"Europe/London"' in now.content

        blocked = await toolbox.call("research", "fetch__fetch", {"url": "http://127.0.0.1:8000/"})
        assert blocked.is_error
        assert "private or internal" in blocked.content
        assert (await toolbox.call("calendar", "fetch__fetch", {"url": "https://example.com"})).is_error
