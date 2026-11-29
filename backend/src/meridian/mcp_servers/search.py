"""meridian-search: web search for the Research agent.

Backends: Tavily (a search API built for agents, when TAVILY_API_KEY is set) and a self-hosted
SearXNG (no key; queries go only to the engines it fans out to). With both, SearXNG takes over when
Tavily fails (plan limit, rate limit, outage). Paid modes can also use the provider's own search.
Results are other people's text: the host marks them as untrusted data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol
from urllib.parse import urlsplit

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

# Reads the open web: read-only, but results change and come from outside.
WEB_READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
Recency = Literal["", "day", "week", "month", "year"]


class WebResult(BaseModel):
    title: str
    url: str
    snippet: str
    site: str
    published: datetime | None = None


class SearchResults(BaseModel):
    query: str
    results: list[WebResult]


class SearchBackendError(Exception):
    pass


class SearchBackend(Protocol):
    async def search(self, query: str, max_results: int, recency: Recency) -> list[WebResult]: ...


class SearxngBackend:
    def __init__(self, base_url: str, http: httpx.AsyncClient | None = None) -> None:
        self.url = base_url.rstrip("/") + "/search"
        self.http = http or httpx.AsyncClient(timeout=15)

    async def search(self, query: str, max_results: int, recency: Recency) -> list[WebResult]:
        params = {"q": query, "format": "json", "safesearch": "1", "language": "auto"}
        if recency:
            params["time_range"] = recency
        try:
            response = await self.http.get(self.url, params=params)
        except httpx.HTTPError as error:
            raise SearchBackendError(
                f"the search engine could not be reached ({type(error).__name__})"
            ) from error
        if response.status_code != 200:
            raise SearchBackendError(f"the search engine answered HTTP {response.status_code}")
        results: list[WebResult] = []
        seen: set[str] = set()
        for item in response.json().get("results", []):
            url = str(item.get("url") or "")
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            published = None
            if item.get("publishedDate"):
                try:
                    published = datetime.fromisoformat(str(item["publishedDate"]))
                except ValueError:
                    published = None
            results.append(
                WebResult(
                    title=str(item.get("title") or "")[:300],
                    url=url,
                    snippet=" ".join(str(item.get("content") or "").split())[:600],
                    site=urlsplit(url).hostname or "",
                    published=published,
                )
            )
            if len(results) >= max_results:
                break
        return results


TAVILY_URL = "https://api.tavily.com/search"
TAVILY_ERRORS = {
    401: "the Tavily API key is missing or invalid",
    429: "Tavily is rate limiting requests",
    432: "the Tavily plan's usage limit is reached",
    433: "the Tavily pay-as-you-go limit is reached",
}


class TavilyBackend:
    """Tavily Search API (POST /search, Bearer key). Basic depth: 1 credit per search."""

    def __init__(self, api_key: str, http: httpx.AsyncClient | None = None, url: str = TAVILY_URL) -> None:
        self.url = url
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.http = http or httpx.AsyncClient(timeout=20)

    async def search(self, query: str, max_results: int, recency: Recency) -> list[WebResult]:
        body: dict[str, object] = {
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
            "include_published_date": True,
        }
        if recency:
            body["time_range"] = recency
        try:
            response = await self.http.post(self.url, json=body, headers=self.headers)
        except httpx.HTTPError as error:
            raise SearchBackendError(f"Tavily could not be reached ({type(error).__name__})") from error
        if response.status_code != 200:
            reason = TAVILY_ERRORS.get(response.status_code, f"Tavily answered HTTP {response.status_code}")
            raise SearchBackendError(reason)
        results: list[WebResult] = []
        for item in response.json().get("results", []):
            url = str(item.get("url") or "")
            if not url.startswith(("http://", "https://")) or any(r.url == url for r in results):
                continue
            published = None
            if item.get("published_date"):
                try:
                    published = datetime.fromisoformat(str(item["published_date"]))
                except ValueError:
                    published = None
            results.append(
                WebResult(
                    title=str(item.get("title") or "")[:300],
                    url=url,
                    snippet=" ".join(str(item.get("content") or "").split())[:600],
                    site=urlsplit(url).hostname or "",
                    published=published,
                )
            )
        return results[:max_results]


class FallbackBackend:
    """Tries each backend in order; the next one runs only if the previous one failed."""

    def __init__(self, *backends: SearchBackend) -> None:
        self.backends = backends

    async def search(self, query: str, max_results: int, recency: Recency) -> list[WebResult]:
        errors: list[str] = []
        for backend in self.backends:
            try:
                return await backend.search(query, max_results, recency)
            except SearchBackendError as error:
                errors.append(str(error))
        raise SearchBackendError("; ".join(errors) or "no search backend is configured")


def search_backend(tavily_api_key: str = "", searxng_url: str = "") -> SearchBackend | None:
    """Tavily first when it has a key, SearXNG as the keyless fallback; None leaves search out."""
    backends: list[SearchBackend] = []
    if tavily_api_key:
        backends.append(TavilyBackend(tavily_api_key))
    if searxng_url:
        backends.append(SearxngBackend(searxng_url))
    if not backends:
        return None
    return backends[0] if len(backends) == 1 else FallbackBackend(*backends)


def build_search_server(backend: SearchBackend) -> MCPServer:
    server = MCPServer(
        "meridian-search",
        title="Web search",
        instructions=(
            "Search the public web. Snippets are short and can be wrong or out of date: read the most "
            "relevant pages with the fetch tool before relying on them, and cite every source by URL."
        ),
    )

    @server.tool(annotations=WEB_READ)
    async def web_search(query: str, max_results: int = 5, recency: Recency = "") -> SearchResults:
        """Search the web. Returns titles, URLs and snippets, best first.

        query: what to look for, like a search-engine query ("coworking spaces Bristol reviews").
        recency: only results from the last day, week, month or year; empty for any time.
        """
        query = " ".join(query.split())
        if not query:
            raise ToolError("query is empty")
        try:
            results = await backend.search(query[:400], max(1, min(max_results, 10)), recency)
        except SearchBackendError as error:
            raise ToolError(f"Web search failed: {error}. Try again later, or tell the owner.") from error
        return SearchResults(query=query, results=results)

    return server
