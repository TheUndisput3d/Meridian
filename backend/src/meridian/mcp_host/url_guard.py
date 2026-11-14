"""Keeps URL-taking tools (web fetch) on the public internet.

A prompt-injected page or email could otherwise make the agent fetch internal services on the compose
network (the API, the MCP hub, Ollama) or cloud metadata endpoints. The check resolves the host and
refuses any non-public address. A DNS answer could still change between this check and the fetch;
the containers' network policy is the second line of defence.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class BlockedURL(ValueError):
    pass


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def ensure_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedURL("Only http and https URLs can be fetched.")
    host = parts.hostname
    if not host:
        raise BlockedURL("The URL has no host.")
    if parts.username or parts.password:
        raise BlockedURL("URLs with credentials are not fetched.")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, parts.port or None, type=socket.SOCK_STREAM
        )
    except (socket.gaierror, UnicodeError) as error:
        raise BlockedURL(f"Could not resolve {host}.") from error
    addresses = {str(info[4][0]) for info in infos}
    if not addresses or not all(_public(a) for a in addresses):
        raise BlockedURL(f"{host} is a private or internal address; only public websites can be fetched.")
