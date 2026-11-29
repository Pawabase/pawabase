"""Live tunnels from database connectors, in this server process.

While a connector is connected, the process holding its WebSocket listens on a local port. Every connection Pawabase opens to that port
(an asyncpg connection from an environment's pool) becomes a stream on the WebSocket; the connector answers it as a Postgres server.
The port and a per-session secret are written on the connector's row, so every process on this host reaches the database the same
way, and the project's environments are rebuilt whenever the tunnel comes or goes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import socket
from typing import Any

from sillo import WebSocketContext, WebSocketDisconnect

from pawabase_server.connectors import protocol, service
from pawabase_server.core.crypto import SecretBox
from pawabase_server.core.ids import new_ulid
from pawabase_server.db.models import DatabaseConnector

logger = logging.getLogger("pawabase.connectors")

#: Seconds between pings, and how long the connector has to answer ``hello``.
PING_SECONDS = 20.0
READY_SECONDS = 30.0
#: Where the local listener binds. Only this host's processes reach it, and each connection must give the session's secret.
LISTEN_HOST = "127.0.0.1"


class Tunnel:
    """One connected connector: its WebSocket, its local listener, and the streams running through it."""

    def __init__(self, ws: WebSocketContext, connector: DatabaseConnector, box: SecretBox) -> None:
        self.ws = ws
        self.connector = connector
        self.box = box
        self.session = new_ulid()
        self.secret = secrets.token_urlsafe(32)
        self.server: asyncio.base_events.Server | None = None
        self.port: int | None = None
        self.streams: dict[int, asyncio.StreamWriter] = {}
        self.next_stream = 1
        self.send_lock = asyncio.Lock()
        self.ready = asyncio.Event()
        self.closed = False

    # ── the WebSocket ──────────────────────────────────────────────────────

    async def send_frame(self, kind: int, stream: int, payload: bytes = b"") -> None:
        async with self.send_lock:
            await self.ws.send_bytes(protocol.frame(kind, stream, payload))

    async def send_control(self, message: dict[str, Any]) -> None:
        async with self.send_lock:
            await self.ws.send_text(json.dumps(message))

    # ── the local listener ─────────────────────────────────────────────────

    async def listen(self) -> int:
        self.server = await asyncio.start_server(self._accept, LISTEN_HOST, 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """A local client (asyncpg) connected: give it a stream and copy its bytes to the connector until either side ends."""
        if self.closed or not self.ready.is_set():
            writer.close()
            return
        stream = self.next_stream
        self.next_stream += 1
        self.streams[stream] = writer
        try:
            await self.send_frame(protocol.OPEN, stream)
            while not self.closed:
                chunk = await reader.read(protocol.CHUNK)
                if not chunk:
                    break
                await self.send_frame(protocol.DATA, stream, chunk)
        except (ConnectionError, WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if self.streams.pop(stream, None) is not None and not self.closed:
                with contextlib.suppress(Exception):
                    await self.send_frame(protocol.CLOSE, stream)
            writer.close()

    async def _deliver(self, kind: int, stream: int, payload: bytes) -> None:
        writer = self.streams.get(stream)
        if writer is None:
            return
        if kind == protocol.DATA:
            writer.write(payload)
            try:
                await writer.drain()
            except ConnectionError:
                self.streams.pop(stream, None)
        elif kind == protocol.CLOSE:
            self.streams.pop(stream, None)
            writer.close()

    # ── the conversation ───────────────────────────────────────────────────

    async def run(self) -> None:
        """Say hello, wait for ``ready``, then carry frames until the connector goes away or is revoked."""
        await self.send_control(
            {
                "type": "hello",
                "protocol": protocol.PROTOCOL,
                "connector": self.connector.id,
                "secret": self.secret,
            }
        )
        pinger = asyncio.create_task(self._ping())
        try:
            while True:
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                if message.get("bytes") is not None:
                    try:
                        kind, stream, payload = protocol.unframe(message["bytes"])
                    except protocol.FrameError as exc:
                        logger.warning("connector %s sent a bad frame: %s", self.connector.id, exc)
                        return
                    await self._deliver(kind, stream, payload)
                elif message.get("text") is not None:
                    await self._control(json.loads(message["text"]))
        except WebSocketDisconnect:
            return
        finally:
            pinger.cancel()

    async def _control(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "ping":
            await self.send_control({"type": "pong"})
        elif kind == "ready":
            info = service.clean_info(message)
            self.connector.version = str(message.get("version") or "")[:40] or None
            self.connector.info = {**(self.connector.info or {}), **info}
            self.connector.last_error = None
            await self._online()
            self.ready.set()
        elif kind == "error":
            self.connector.last_error = str(
                message.get("message") or "the connector reported an error"
            )[:500]
            await self.connector.save(update_fields=["last_error", "updated_at"])

    async def _ping(self) -> None:
        """Keep the tunnel warm, record that it is alive, and close it if the connector was revoked meanwhile."""
        while not self.closed:
            await asyncio.sleep(PING_SECONDS)
            row = await DatabaseConnector.get_or_none(id=self.connector.id)
            if (
                row is None
                or row.status == "revoked"
                or (row.session and row.session != self.session and self.ready.is_set())
            ):
                await self.close(code=4401 if row is None or row.status == "revoked" else 4409)
                return
            await DatabaseConnector.filter(id=self.connector.id, session=self.session).update(
                last_seen_at=service.now()
            )
            with contextlib.suppress(Exception):
                await self.send_control({"type": "ping"})

    async def _online(self) -> None:
        now = service.now()
        self.connector.status = "online"
        self.connector.local_host = LISTEN_HOST
        self.connector.local_port = self.port
        self.connector.local_secret = self.box.seal(self.secret)
        self.connector.instance = f"{socket.gethostname()}:{os.getpid()}"[:120]
        self.connector.session = self.session
        self.connector.connected_at = now
        self.connector.last_seen_at = now
        await self.connector.save()
        if await service.in_use(self.connector.project) == self.connector.id:  # type: ignore[arg-type]
            await service.invalidate(self.connector.project_id)  # type: ignore[attr-defined]

    async def close(self, code: int = 1000) -> None:
        if self.closed:
            return
        self.closed = True
        for writer in list(self.streams.values()):
            writer.close()
        self.streams.clear()
        if self.server is not None:
            self.server.close()
        with contextlib.suppress(Exception):
            await self.ws.close(code=code)


class ConnectorHub:
    """Every tunnel this process holds, by connector id."""

    def __init__(self, box: SecretBox, sources: Any = None) -> None:
        self.box = box
        self.sources = sources
        self.tunnels: dict[str, Tunnel] = {}

    async def serve(self, ws: WebSocketContext, connector: DatabaseConnector) -> None:
        """Run one connector's tunnel until it ends. A second connection from the same connector replaces the first."""
        old = self.tunnels.get(connector.id)
        if old is not None:
            await old.close(code=4409)
        await connector.fetch_related("project")
        tunnel = Tunnel(ws, connector, self.box)
        self.tunnels[connector.id] = tunnel
        await tunnel.listen()
        try:
            await tunnel.run()
        finally:
            await tunnel.close()
            if self.tunnels.get(connector.id) is tunnel:
                del self.tunnels[connector.id]
            await self._offline(tunnel)

    async def _offline(self, tunnel: Tunnel) -> None:
        """The tunnel ended: if this session was the connector's current one, it is offline now, and its environments are rebuilt."""
        changed = (
            await DatabaseConnector.filter(id=tunnel.connector.id, session=tunnel.session)
            .exclude(status="revoked")
            .update(
                status="offline",
                local_port=None,
                local_secret=None,
                instance=None,
                session=None,
                last_seen_at=service.now(),
            )
        )
        if self.sources is not None and tunnel.port is not None:
            await self.sources.forget(f"@{LISTEN_HOST}:{tunnel.port}/")
        if changed and await service.in_use(tunnel.connector.project) == tunnel.connector.id:  # type: ignore[arg-type]
            await service.invalidate(tunnel.connector.project_id)  # type: ignore[attr-defined]

    async def close(self) -> None:
        for tunnel in list(self.tunnels.values()):
            await tunnel.close(code=1001)
        self.tunnels.clear()
