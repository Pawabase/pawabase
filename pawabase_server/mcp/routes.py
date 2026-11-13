"""The MCP Streamable HTTP endpoint: ``POST /mcp/v1``.

Stateless: one JSON-RPC message per POST, answered with ``application/json``;
notifications get 202. No SSE stream (GET) and no sessions (DELETE), which the
spec allows a server to refuse. Authentication is the management plane's: a
secret API key through the edge (its environment and scopes hold every tool
call, and every call is audited under the key) or a service token in-process.
Disable the whole surface with ``PAWABASE_MCP_ENABLED=false``.
"""

from __future__ import annotations

import json
from typing import Any

from sillo import HttpContext, Router, accepted
from sillo import json as json_response
from sillo.exceptions import HTTPException

from pawabase_server.core.clients import ServiceClient
from pawabase_server.core.context import current_context
from pawabase_server.mcp.protocol import KNOWN_VERSIONS, PARSE_ERROR, rpc_error
from pawabase_server.mcp.service import make_session, tool_call_details
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE_KEYS_OUTSIDE_ENV, audit


def register(app: Any, platform: Platform) -> None:
    r = Router(prefix="/mcp/v1", tags=["mcp"])

    @r.post(
        "",
        auth=MANAGE_KEYS_OUTSIDE_ENV,  # the session holds every tool to the key's own environment
        summary="Model Context Protocol: tools, resources and prompts",
        exclude_from_schema=True,
    )
    async def endpoint(ctx: HttpContext):
        version = ctx.headers.get("mcp-protocol-version")
        if version and version not in KNOWN_VERSIONS:
            raise HTTPException(
                status_code=400, detail=f"unsupported MCP protocol version {version!r}"
            )
        if origin := ctx.headers.get("origin"):
            allowed = {
                platform.settings.public_url.rstrip("/"),
                platform.settings.public_gateway_url.rstrip("/"),
                f"{ctx.scope.get('scheme', 'http')}://{ctx.headers.get('host', '')}",
            }
            if origin.rstrip("/") not in allowed:
                raise HTTPException(status_code=403, detail="MCP origin is not allowed")
        body = await ctx.body
        try:
            message = json.loads(body)
        except ValueError:
            return json_response(rpc_error(None, PARSE_ERROR, "invalid JSON"), status_code=400)
        context = current_context(ctx)
        default_env = context.env if context else "development"
        client = ServiceClient(
            "http://mcp.internal",
            secret=platform.settings.internal_secret,
            issuer="mcp",
            app=platform.app,
        )

        async def record(tool: str, env: str, arguments: dict[str, Any], error: str | None) -> None:
            await audit(
                ctx, "mcp.tool", env=env, target=tool, details=tool_call_details(arguments, error)
            )

        try:
            session = make_session(client, default_env, context=context, record=record)
            response = await session.handle(message)
        finally:
            await client.close()
        if response is None:
            return accepted()
        return json_response(response)

    @r.get("", exclude_from_schema=True)
    async def no_stream(ctx: HttpContext):
        raise HTTPException(
            status_code=405,
            detail="this MCP server is stateless: POST JSON-RPC; there is no SSE stream",
        )

    @r.delete("", exclude_from_schema=True)
    async def no_session(ctx: HttpContext):
        raise HTTPException(
            status_code=405, detail="this MCP server is stateless: there is no session to end"
        )

    app.mount_router(r)
