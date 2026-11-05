"""Searching X, through pydantic_ai's X search. An xAI model does the searching; the agent's own model can be any.

What it finds comes from outside, and never passes through one of Pawabase's tools, so the run counts as having read it.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import XSearch

from pawabase_server.ai.agents.tools.base import Context, Offer

#: How many accounts X search can be narrowed to.
MAX_HANDLES = 20


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    model = await ctx.platform.ai.model(
        ctx.env, spec["model"], actor=ctx.caller.user_id, source="agent"
    )
    handles = [h.lstrip("@") for h in (spec.get("handles") or [])][:MAX_HANDLES]
    offer.capabilities.append(
        XSearch(fallback_subagent_model=model, allowed_x_handles=handles or None)
    )
    offer.reads_outside = True
