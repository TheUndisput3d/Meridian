"""The web search MCP server and its Tavily and SearXNG backends (no network: httpx MockTransport)."""

import json

import httpx
import pytest
from mcp.client.client import Client

from meridian.mcp_servers.search import (
    FallbackBackend,
    SearchBackendError,
    SearxngBackend,
    TavilyBackend,
    WebResult,
    build_search_server,
    search_backend,
)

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


TAVILY_REPLY = {
    "query": "coworking bristol",
    "results": [
        {
            "title": "Desk Co",
            "url": "https://desk.example/",
            "content": "Hot  desks",
            "score": 0.9,
            "published_date": "2026-11-02T10:00:00",
        },
        {"title": "Dup", "url": "https://desk.example/", "content": "dup", "score": 0.5},
        {"title": "Hub", "url": "https://hub.example/", "content": "Quiet", "score": 0.4},
    ],
    "response_time": 1.2,
}


async def test_tavily_request_and_results() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=TAVILY_REPLY)

    backend = TavilyBackend("tvly-test", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    results = await backend.search("coworking bristol", 5, "week")
    assert [r.url for r in results] == ["https://desk.example/", "https://hub.example/"]
    assert results[0].snippet == "Hot desks"
    assert results[0].published is not None
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.tavily.com/search"
    assert request.headers["authorization"] == "Bearer tvly-test"
    body = json.loads(request.content)
    assert body == {
        "query": "coworking bristol",
        "max_results": 5,
        "search_depth": "basic",
        "include_published_date": True,
        "time_range": "week",
    }


@pytest.mark.parametrize(("status", "reason"), [(401, "invalid"), (432, "usage limit"), (500, "HTTP 500")])
async def test_tavily_errors_say_what_happened(status, reason) -> None:
    backend = TavilyBackend(
        "k", httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={})))
    )
    with pytest.raises(SearchBackendError, match=reason):
        await backend.search("x", 3, "")


async def test_searxng_takes_over_when_tavily_fails() -> None:
    working = FakeBackend()
    backend = FallbackBackend(FakeBackend(fail=True), working)
    assert (await backend.search("x", 3, ""))[0].url == "https://desk.example/"
    assert working.calls == [("x", 3, "")]
    with pytest.raises(SearchBackendError, match=r"could not be reached.*; .*could not be reached"):
        await FallbackBackend(FakeBackend(fail=True), FakeBackend(fail=True)).search("x", 3, "")


def test_backend_selection() -> None:
    assert search_backend() is None
    assert isinstance(search_backend(searxng_url="http://searxng:8080"), SearxngBackend)
    assert isinstance(search_backend(tavily_api_key="k"), TavilyBackend)
    both = search_backend("k", "http://searxng:8080")
    assert isinstance(both, FallbackBackend)
    assert [type(b) for b in both.backends] == [TavilyBackend, SearxngBackend]
