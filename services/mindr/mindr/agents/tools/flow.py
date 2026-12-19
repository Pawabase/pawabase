"""A flow as a tool: the agent runs one of your flows with the input the flow asks for."""

from __future__ import annotations

from typing import Any

from pydantic_ai.tools import Tool

from mindr.agents.tools.base import ANY, Caller, Context, Offer, approval, tool
from mindr.connections.reach import ToolFailure
from mindr.platform.services import ServiceError, segment


def flow_tool(platform: Any, state: Any, spec: dict[str, Any], caller: Caller, flows: dict[str, Any]) -> Tool[Any]:
    name = spec["flow"]
    if name not in flows:
        raise ToolFailure(f"no flow {name!r}")

    async def call(**args: Any) -> Any:
        # hustl runs it with mindr's secret key (the old credential was the service), as the person when their token is here.
        try:
            return await platform.services.request(
                "POST", f"/flows/v1/{segment(name)}", env=state.env_name, token=caller.token, json=args, service="hustl"
            )
        except ServiceError as error:
            raise ToolFailure(error.message) from error

    writes = bool(spec.get("writes", True))
    return tool(
        spec.get("name") or name,
        spec.get("description") or flows[name].description or f"Run the {name} flow.",
        spec.get("input") or ANY,
        call,
        writes=writes,
        untrusted=bool(spec.get("untrusted", False)),
        approval=approval(spec, writes),
    )


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.functions.append(flow_tool(ctx.platform, ctx.state, spec, ctx.caller, await ctx.state.flows()))
