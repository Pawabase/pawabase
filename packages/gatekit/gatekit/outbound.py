"""Calling an address a person typed in: refused when it is private, and connected to the very address that was checked."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

MAX_BODY = 64 * 1024


class OutboundRefused(ValueError):
    """The target is not allowed: not http(s), or at a private address."""


@dataclass
class Reply:
    status: int
    headers: httpx.Headers
    #: The start of the answer.
    text: str


async def _address(host: str, port: int) -> str:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise OutboundRefused(f"{host} was not found") from exc
    addresses = [ipaddress.ip_address(info[4][0]) for info in found]
    if any(not address.is_global or address.is_multicast for address in addresses):
        raise OutboundRefused(f"{host} is at a private address")
    return str(addresses[0])


async def send(http: httpx.AsyncClient, url: str, *, content: bytes, headers: dict[str, str], timeout: float, allow_private: bool = False) -> Reply:
    """POST *content*. Redirects are not followed: they could lead anywhere."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise OutboundRefused("only http and https addresses are allowed")
    extensions = {}
    if not allow_private:
        # the name could mean something else by the time it is looked up again, so the address that was checked is the one used
        address = await _address(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
        shown = f"[{address}]" if ":" in address else address
        headers = {**headers, "host": parts.hostname + (f":{parts.port}" if parts.port else "")}
        url = parts._replace(netloc=shown + (f":{parts.port}" if parts.port else "")).geturl()
        extensions = {"sni_hostname": parts.hostname}
    body = b""
    async with http.stream("POST", url, content=content, headers=headers, timeout=timeout, extensions=extensions, follow_redirects=False) as reply:
        async for chunk in reply.aiter_bytes():
            body += chunk
            if len(body) >= MAX_BODY:
                break
    return Reply(reply.status_code, reply.headers, body[:MAX_BODY].decode("utf-8", "replace"))
