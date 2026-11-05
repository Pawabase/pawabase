"""Putting a run's tools together: each entry in an agent's ``tools`` goes to its kind's file, and the rules go around the lot."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic_ai.toolsets import FunctionToolset

from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.tools import (
    agent,
    code,
    flow,
    image,
    knowledge,
    mcp,
    notion,
    table,
    tool_search,
    web,
    x_search,
)
from pawabase_server.ai.agents.tools.base import Caller, Context, Offer, Rules
from pawabase_server.policies import PolicyError

#: Each kind of tool, and what makes it.
ADDERS: dict[str, Callable[[Context, dict[str, Any], Offer], Awaitable[None]]] = {
    "table": table.add,
    "flow": flow.add,
    "web_fetch": web.add_fetch,
    "web_search": web.add_search,
    "notion": notion.add,
    "mcp": mcp.add,
    "agent": agent.add,
    "code": code.add,
    "image": image.add,
    "x_search": x_search.add,
    "tool_search": tool_search.add,
}
KINDS = tuple(ADDERS)


async def build(
    platform: Any,
    state: Any,
    agent: Any,
    caller: Caller,
    *,
    ask: Callable[[str, str], Awaitable[Any]],
) -> Offer:
    """Everything this agent may call for this caller. A tool whose policy refuses them isn't offered at all."""
    effective = caller if agent.run_as == "caller" else caller.as_service()
    ctx = Context(platform=platform, state=state, agent=agent, caller=effective, ask=ask)
    offer = Offer()
    for spec in agent.tools or []:
        if spec.get("policy") is not None and not effective.is_service:
            try:
                if not await state.engine.check(spec["policy"], effective.context(ctx.env)):
                    continue
            except PolicyError:
                continue
        adder = ADDERS.get(spec.get("kind"))
        if adder is None:
            raise ToolFailure(f"unknown tool kind {spec.get('kind')!r}")
        await adder(ctx, spec, offer)
    await knowledge.add(ctx, list(agent.knowledge or []), offer)
    if offer.functions:
        offer.toolsets.append(Rules(FunctionToolset(offer.functions, max_retries=2)))
    offer.toolsets += [app.defer_loading() if offer.defer_apps else app for app in offer.apps]
    return offer
