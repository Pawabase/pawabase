"""The WebSocket endpoint: authenticates a connection, admits it, and runs its conversation until it ends."""

from __future__ import annotations

import contextlib
import logging

from gatekit import Unavailable, client_ip, current_context
from gatekit.request import Request
from sillo import SilloApp, WebSocketContext, WebSocketDisconnect
from sillo_wire import Peer

from pingr.connections.connection import Connection
from pingr.connections.errors import CapacityError
from pingr.connections.identity import TokenInvalid
from pingr.connections.protocol import codes
from pingr.connections.protocol.session import Closing, Session
from pingr.hub import Realtime

logger = logging.getLogger("pawabase.realtime.socket")


def register(app: SilloApp, realtime: Realtime) -> None:
    @app.ws_route("/realtime/v1/socket")
    async def socket(ws: WebSocketContext):
        context = current_context(ws)
        if context is None:
            await ws.close(code=codes.CLOSE_NO_KEY, reason="an API key is required")
            return
        if realtime.draining:
            await ws.close(code=codes.CLOSE_GOING_AWAY, reason="this instance is shutting down")
            return
        try:
            who = await realtime.identify(ws.query_params.get("token"), context.env)
        except TokenInvalid:
            await ws.close(code=codes.CLOSE_BAD_TOKEN, reason="invalid access token")
            return
        except Unavailable:
            await ws.close(code=codes.CLOSE_UNAVAILABLE, reason="try again shortly")
            return
        await ws.accept()
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in ws.scope.get("headers", [])}
        peer = Peer(ws, identity=who.user_id, idle_timeout=realtime.settings.idle_timeout)
        connection = realtime.new_connection(
            Connection(
                peer=peer,
                env=context.env,
                user_id=who.user_id,
                role=context.role,
                auth=who.auth,
                credential={
                    "is_service": context.is_service,
                    "role": context.role,
                    "scopes": list(context.scopes),
                },
                api_key=Request.of(ws.scope, "").api_key() or "",
                token=ws.query_params.get("token") or None,
                ip=client_ip(ws),
                user_agent=headers.get("user-agent"),
                token_exp=who.expires_at,
            )
        )
        try:
            await realtime.admit(connection)
        except CapacityError as exc:
            await ws.close(code=codes.CLOSE_CAPACITY, reason=str(exc))
            return
        peer.start()
        session = Session(realtime, connection)
        try:
            await peer.send(
                {"type": "welcome", "connection_id": connection.id, "user_id": who.user_id}
            )
            while True:
                await session.receive(await ws.receive_text())
        except WebSocketDisconnect:
            pass
        except Closing as closing:
            with contextlib.suppress(Exception):
                await ws.close(code=closing.code, reason=closing.reason)
        except Exception:
            logger.exception("socket for %s ended with an error", connection.id)
        finally:
            await realtime.disconnect(connection)
