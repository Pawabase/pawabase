"""``/connect/v1``: where database connectors enroll and keep their tunnel. No API key: a connector proves itself with its own token or key."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, SilloApp, WebSocketContext
from sillo.exceptions import HTTPException

from pawabase_server.connectors import service
from pawabase_server.platform import Platform


class Enroll(BaseModel):
    token: str = Field(
        min_length=10,
        max_length=200,
        description="The one-time enrollment token (pbce_…) Studio showed.",
    )
    os: str | None = Field(
        default=None, max_length=40, description="The connector's operating system."
    )
    arch: str | None = Field(
        default=None, max_length=40, description="The connector's processor architecture."
    )
    hostname: str | None = Field(
        default=None, max_length=120, description="The machine it runs on."
    )
    version: str | None = Field(default=None, max_length=40, description="The connector's version.")


def bearer(headers: Any) -> str:
    value = headers.get("authorization") or ""
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


def register(app: SilloApp, platform: Platform) -> None:
    @app.post(
        "/connect/v1/enroll",
        request_model=Enroll,
        tags=["connectors"],
        summary="Exchange a connector's enrollment token for its key",
    )
    async def enroll(ctx: HttpContext, body: Enroll):
        """Called once by ``pawabase-connector enroll``. The token stops working; the key is returned once and only its hash is kept."""
        try:
            connector, key = await service.enroll(body.token, body.model_dump(exclude={"token"}))
        except service.ConnectorError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        return {"connector": connector.id, "key": key, "name": connector.name}

    @app.ws_route("/connect/v1/tunnel")
    async def tunnel(ws: WebSocketContext):
        """The connector's tunnel: authenticated with ``Authorization: Bearer pbcn_…``, then frames until either side leaves."""
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ws.scope.get("headers", [])
        }
        try:
            connector = await service.authenticate(bearer(headers))
        except service.ConnectorError as exc:
            await ws.close(code=4401, reason=str(exc))
            return
        await ws.accept()
        await platform.connectors.serve(ws, connector)
