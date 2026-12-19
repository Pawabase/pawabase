"""Studio's realtime console: a genuine client of the realtime socket protocol, relayed for the browser.

The browser opens one WebSocket here and this handler relays it to the server's ``/realtime/v1/socket`` (its internal listener), signed
with a *service* platform context. A service credential bypasses every channel policy, so the console can watch, subscribe to presence on, and publish to any
channel in the environment: a developer's tool, the same way an Ably control-plane key can see every channel.

A WebSocket handshake cannot carry Studio's CSRF header, so the browser first fetches a short-lived, signed **ticket** over a normal HTTP
call, then presents it as the socket opens. A ticket works once: it is remembered until it would have expired anyway, so a copy taken from
a log or a browser history opens nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from typing import Any

import websockets
from sillo import HttpContext, SilloApp, WebSocketContext
from sillo.responses import JSONResponse

logger = logging.getLogger("nesto.studio.console")

TICKET = "studio-console-ticket"
TICKET_TTL = 20
CLOSE_BAD_TICKET = 4001
MAX_FRAME = 2**20
IDLE_SECONDS = 900


class TicketBook:
    """Remembers which tickets were spent, so each can be used once. Entries are dropped when they would have expired anyway."""

    def __init__(self, ttl: float = TICKET_TTL, clock=time.monotonic) -> None:
        self._ttl = ttl
        self._clock = clock
        self._spent: dict[str, float] = {}

    def spend(self, nonce: str) -> bool:
        """Mark *nonce* spent. Returns ``False`` when it already was."""
        now = self._clock()
        for old in [n for n, at in self._spent.items() if now - at > self._ttl * 2]:
            del self._spent[old]
        if nonce in self._spent:
            return False
        self._spent[nonce] = now
        return True


def _b64(raw: bytes) -> str:
    return urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_ticket(secret: str, *, env: str, nonce: str, ttl: int = TICKET_TTL) -> str:
    payload = {"env": env, "key_id": TICKET, "nonce": nonce, "exp": int(time.time()) + ttl}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_ticket(secret: str, ticket: str) -> dict[str, Any] | None:
    try:
        body, sig = ticket.split(".", 1)
        expected = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(payload.get("exp") or 0) < time.time() or payload.get("key_id") != TICKET:
        return None
    return payload


def nonce_of(payload: dict[str, Any]) -> str | None:
    nonce = payload.get("nonce")
    return str(nonce) if nonce else None


def websocket_url(server_url: str) -> str:
    return (
        server_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1).rstrip("/")
        + "/realtime/v1/socket"
    )


async def relay(browser: WebSocketContext, remote) -> None:
    """Carry frames both ways until either side ends or the console has been idle too long."""
    last = time.monotonic()

    async def to_remote() -> None:
        nonlocal last
        while True:
            message = await browser.receive()
            last = time.monotonic()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") is not None:
                await remote.send(message["text"])
            elif message.get("bytes") is not None:
                await remote.send(message["bytes"])

    async def to_browser() -> None:
        nonlocal last
        try:
            async for data in remote:
                last = time.monotonic()
                await (
                    browser.send_bytes(data) if isinstance(data, bytes) else browser.send_text(data)
                )
        finally:
            with contextlib.suppress(Exception):
                await browser.close()

    async def watchdog() -> None:
        while time.monotonic() - last < IDLE_SECONDS:
            await asyncio.sleep(min(30, IDLE_SECONDS))

    tasks = [asyncio.create_task(c()) for c in (to_remote, to_browser, watchdog)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(BaseException):
                await task
        with contextlib.suppress(Exception):
            await remote.close()


def register(app: SilloApp, *, secret: str, server_url: str, prefix: str = "") -> None:
    """Add the ticket route (under *prefix*) and the relay. *server_url* is the internal listener, *secret* the internal secret."""
    url = websocket_url(server_url)
    book = TicketBook()

    @app.get(prefix + "/envs/{env}/realtime/ticket", exclude_from_schema=True)
    async def ticket(ctx: HttpContext, env: str):
        return JSONResponse(
            {"ticket": issue_ticket(secret, env=env, nonce=secrets.token_hex(8))},
            headers={"Cache-Control": "no-store"},
        )

    @app.ws_route("/studio/ws/realtime")
    async def console(ws: WebSocketContext):
        payload = read_ticket(secret, ws.query_params.get("ticket") or "")
        if payload is None:
            await ws.close(code=CLOSE_BAD_TICKET, reason="invalid ticket")
            return
        nonce = nonce_of(payload)
        if nonce is None or not book.spend(nonce):
            await ws.close(code=CLOSE_BAD_TICKET, reason="invalid ticket")
            return
        await ws.accept()
        try:
            remote = await websockets.connect(
                url,
                additional_headers={"x-environment": str(payload.get("env") or ""), "x-pawabase-console": "studio"},
                open_timeout=10,
                max_size=MAX_FRAME,
            )
        except Exception:
            logger.warning("the server could not be reached for the console", exc_info=True)
            await ws.close(code=1011, reason="could not reach the server")
            return
        await relay(ws, remote)
