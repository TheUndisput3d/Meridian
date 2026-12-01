"""Pure helpers of the bring-your-own MCP integration service."""

import httpx
import pytest

from meridian.integrations.service import IntegrationError, check_url, describe, slug


def test_slugs_are_prefixed_identifiers() -> None:
    assert slug("My Notes!") == "x_my_notes"
    assert slug("2nd brain") == "x_s_2nd_brain"
    assert slug("***") == "x_server"


@pytest.mark.parametrize("url", ["https://a.example/mcp", "http://notes:9000/mcp"])
def test_http_urls_are_accepted(url) -> None:
    assert check_url(f"  {url} ") == url


@pytest.mark.parametrize("url", ["notes:9000/mcp", "file:///etc/passwd", "https://u:p@a.example/mcp"])
def test_other_urls_are_refused(url) -> None:
    with pytest.raises(IntegrationError):
        check_url(url)


def test_errors_are_described_by_their_innermost_cause() -> None:
    request = httpx.Request("POST", "http://notes:9000/mcp")
    response = httpx.Response(421, request=request)
    failure = httpx.HTTPStatusError("421", request=request, response=response)
    assert describe(ExceptionGroup("unhandled errors in a TaskGroup", [failure])) == (
        "the server answered HTTP 421 Misdirected Request"
    )
    assert (
        describe(ExceptionGroup("x", [ConnectionRefusedError("refused")]))
        == "ConnectionRefusedError: refused"
    )
