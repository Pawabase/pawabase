"""Tool search: apps' tools stay out of sight until the agent looks for them, with pydantic_ai's deferred loading.

An app such as Zapier can bring hundreds of tools. Hidden until searched for, they don't crowd every request to the model.
"""

from __future__ import annotations

from typing import Any

from pawabase_server.ai.agents.tools.base import Context, Offer


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.defer_apps = True
