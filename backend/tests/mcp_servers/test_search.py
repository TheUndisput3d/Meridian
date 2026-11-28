"""The web search MCP server and its SearXNG backend (no network: httpx MockTransport)."""

import httpx
import pytest
from mcp.client.client import Client

from meridian.mcp_servers.search import SearchBackendError, SearxngBackend, WebResult, build_search_server

SEARXNG_REPLY = {
    "results": [
        {
            "url": "https://desk.example/bristol",
            "title": "Desk Co",
            "content": "Hot desks  from £15",
            "engine": "x",
        },
        {"url": "https://desk.example/bristol", "title": "Duplicate", "content": "dup"},
        {"url": "javascript:alert(1)", "title": "Bad scheme", "content": "no"},
        {
            "url": "https://hub.example/",
            "title": "The Hub",
            "content": "Quiet",
            "publishedDate": "2026-11-02T10:00:00",
        },
    ]
}


async def test_searxng_results_are_cleaned_and_deduplicated() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=SEARXNG_REPLY)

    backend = SearxngBackend(
        "http://searxng:8080/", httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    results = await backend.search("coworking bristol", 5, "month")
    assert [r.url for r in results] == ["https://desk.example/bristol", "https://hub.example/"]
    assert results[0].snippet == "Hot desks from £15"
    assert results[0].site == "desk.example"
    assert results[1].published is not None
    params = seen[0].url.params
    assert seen[0].url.path == "/search"
    assert params["format"] == "json"
    assert params["time_range"] == "month"
    assert params["safesearch"] == "1"


async def test_searxng_failures_are_reported() -> None:
    backend = SearxngBackend(
        "http://searxng:8080", httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    )
    with pytest.raises(SearchBackendError, match="429"):
        await backend.search("x", 3, "")


class FakeBackend:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, int, str]] = []

    async def search(self, query, max_results, recency):
        self.calls.append((query, max_results, recency))
        if self.fail:
            raise SearchBackendError("the search engine could not be reached (ConnectError)")
        return [
            WebResult(title="Desk Co", url="https://desk.example/", snippet="Hot desks", site="desk.example")
        ]


async def test_web_search_tool() -> None:
    backend = FakeBackend()
    async with Client(build_search_server(backend)) as client:
        [tool] = (await client.list_tools()).tools
        assert tool.name == "web_search"
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is True
        result = await client.call_tool("web_search", {"query": "  coworking   bristol ", "max_results": 50})
        assert result.structured_content["results"][0]["url"] == "https://desk.example/"
        assert backend.calls == [("coworking bristol", 10, "")]
        empty = await client.call_tool("web_search", {"query": "   "})
        assert empty.is_error


async def test_web_search_errors_tell_the_agent_what_happened() -> None:
    async with Client(build_search_server(FakeBackend(fail=True))) as client:
        result = await client.call_tool("web_search", {"query": "x"})
        assert result.is_error
        assert "Web search failed" in result.content[0].text
