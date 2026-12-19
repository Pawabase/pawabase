"""The MCP Streamable HTTP endpoint: ``POST /mcp/v1``.

Stateless: one JSON-RPC message per POST, answered with ``application/json``;
notifications get 202. No SSE stream (GET) and no sessions (DELETE), which the
spec allows a server to refuse. Authentication is the management plane's: a
secret API key (its environment and scopes hold every tool call, and every
call is audited under the key). Disable the whole surface with
``NESTO_MCP_ENABLED=false``.
"""

from __future__ import annotations

import json

from gatekit import current_context, require_service
from sillo import HttpContext, Router, SilloApp, accepted
from sillo import json as json_response
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.observe.common import audit
from nesto.observe.mcp.client import ServiceClient
from nesto.observe.mcp.protocol import KNOWN_VERSIONS, PARSE_ERROR, rpc_error
from nesto.observe.mcp.service import make_session, tool_call_details


def mount(app: SilloApp) -> None:
    r = Router(prefix="/mcp/v1", tags=["mcp"])

    @r.post("", summary="Model Context Protocol: tools, resources and prompts", exclude_from_schema=True)
    async def endpoint(ctx: HttpContext):
        n = nesto_of(ctx)
        if not n.settings.mcp_enabled:
            raise HTTPException(status_code=404, detail="MCP is disabled")
        require_service(ctx)
        version = ctx.headers.get("mcp-protocol-version")
        if version and version not in KNOWN_VERSIONS:
            raise HTTPException(status_code=400, detail=f"unsupported MCP protocol version {version!r}")
        if origin := ctx.headers.get("origin"):
            allowed = {
                n.settings.public_url.rstrip("/"),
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
        key = ctx.headers.get("apikey") or n.settings.service_key
        client = ServiceClient(
            n, key=key, env=default_env, authorization=ctx.headers.get("authorization"), app=ctx.base_app,
        )

        async def record(tool: str, env: str, arguments: dict, error: str | None) -> None:
            await audit(ctx, "mcp.tool", env=env, target=tool, details=tool_call_details(arguments, error))
            await n.observe.events.drain()

        try:
            pinned = context if context is not None and len(context.environments) == 1 else None
            session = make_session(client, default_env, context=pinned, record=record)
            response = await session.handle(message)
        finally:
            await client.close()
        if response is None:
            return accepted()
        return json_response(response)

    @r.get("", exclude_from_schema=True)
    async def no_stream(ctx: HttpContext):
        raise HTTPException(status_code=405, detail="this MCP server is stateless: POST JSON-RPC; there is no SSE stream")

    @r.delete("", exclude_from_schema=True)
    async def no_session(ctx: HttpContext):
        raise HTTPException(status_code=405, detail="this MCP server is stateless: there is no session to end")

    app.mount_router(r)
