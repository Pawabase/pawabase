"""Handing work to another agent: it runs as a step of this run, with its own tools and limits, and its answer comes back."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic_ai.tools import Tool

from pawabase_server.ai.agents.tools.base import Context, Offer, approval, tool


def agent_tool(spec: dict[str, Any], ask: Callable[[str, str], Awaitable[Any]]) -> Tool[Any]:
    name = spec["agent"]

    async def call(request: str) -> Any:
        return await ask(name, request)

    return tool(
        spec.get("name") or f"ask_{name}",
        spec.get("description") or f"Hand part of the work to the {name} agent and get its answer.",
        {
            "type": "object",
            "properties": {
                "request": {
                    "type": "string",
                    "description": "What you need, with all the context it needs.",
                }
            },
            "required": ["request"],
        },
        call,
        writes=bool(spec.get("writes", True)),
        untrusted=True,
        approval=approval(spec, False),
    )


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.functions.append(agent_tool(spec, ctx.ask))
