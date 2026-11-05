"""Any app's MCP server, through pydantic_ai's MCP toolset: GitHub, Linear, Stripe, Zapier, Neon and the rest.

Each of the server's tools comes in under the connection's name. One the server doesn't mark as only reading counts as a change.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.toolsets import AbstractToolset

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.tools.base import (
    Context,
    Offer,
    Rules,
    RunDeps,
    connection_named,
    safe_name,
)


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    connection = await connection_named(ctx.state, spec)
    toolset: AbstractToolset[RunDeps] = connections.mcp_toolset(ctx.platform, ctx.state, connection)
    allowed = spec.get("tools") or ["*"]
    if "*" not in allowed:
        toolset = toolset.filtered(
            lambda run, definition, names=frozenset(allowed): definition.name in names
        )
    offer.apps.append(
        Rules(toolset.prefixed(safe_name(connection.name)), default_approval=spec.get("approval"))
    )
