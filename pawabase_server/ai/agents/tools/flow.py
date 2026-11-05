"""A flow as a tool: the agent runs one of your flows with the input the flow asks for."""

from __future__ import annotations

from typing import Any

from pydantic_ai.tools import Tool

from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.tools.base import ANY, Caller, Context, Offer, approval, tool
from pawabase_server.flows.engine import FlowError
from pawabase_server.flows.execution import run_flow


def flow_tool(platform: Any, state: Any, spec: dict[str, Any], caller: Caller) -> Tool[Any]:
    name = spec["flow"]
    if name not in state.flows:
        raise ToolFailure(f"no flow {name!r}")

    async def call(**args: Any) -> Any:
        try:
            run = await run_flow(
                platform,
                state,
                name,
                args,
                trigger="agent",
                auth=caller.auth,
                credential={"is_service": True, "role": "service"},
            )
        except FlowError as error:
            raise ToolFailure(error.message) from error
        return run.result()

    writes = bool(spec.get("writes", True))
    return tool(
        spec.get("name") or name,
        spec.get("description") or state.flows[name].description or f"Run the {name} flow.",
        spec.get("input") or ANY,
        call,
        writes=writes,
        untrusted=bool(spec.get("untrusted", False)),
        approval=approval(spec, writes),
    )


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.functions.append(flow_tool(ctx.platform, ctx.state, spec, ctx.caller))
