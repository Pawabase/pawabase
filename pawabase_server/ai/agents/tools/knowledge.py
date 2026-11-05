"""Searching the agent's knowledge bases. Documents kept private to someone else never turn up for anyone but them."""

from __future__ import annotations

from typing import Any

from pydantic_ai.tools import Tool

from pawabase_server.ai.agents import knowledge as store
from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.tools.base import Caller, Context, Offer, tool
from pawabase_server.db.models import KnowledgeBase


def knowledge_tool(
    platform: Any, state: Any, bases: list[KnowledgeBase], caller: Caller
) -> Tool[Any]:
    owner = None if caller.is_service else caller.user_id
    names = {base.name: base for base in bases}

    async def search(query: str = "", base: str | None = None, limit: int = 5) -> Any:
        chosen = names.get(base or next(iter(names)))
        if chosen is None:
            raise ToolFailure(f"choose a knowledge base: {', '.join(names)}")
        return {
            "results": await store.search(
                platform, state.env_name, chosen, query, limit=int(limit), owner=owner
            )
        }

    about = "; ".join(
        f"{base.name}: {base.description}" if base.description else base.name for base in bases
    )
    return tool(
        "search_knowledge",
        f"Search the documents you've been given: {about}. Use it before answering from memory, and say which document an answer came from.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for, in plain words."},
                "base": {"type": "string", "enum": list(names)},
                "limit": {"type": "integer", "maximum": 20},
            },
            "required": ["query"],
        },
        search,
        # Documents someone typed in are yours; pages pulled from elsewhere are not.
        untrusted=lambda result: any(
            r.get("origin") in ("url", "notion", "upload")
            for r in (result or {}).get("results", [])
        ),
    )


async def add(ctx: Context, names: list[str], offer: Offer) -> None:
    """The knowledge bases this caller may search, as one tool. Bases whose policy refuses them aren't offered."""
    if not names:
        return
    bases = [
        base
        for base in await KnowledgeBase.filter(
            environment_id=ctx.state.environment.id, name__in=names
        )
        if ctx.caller.is_service
        or await ctx.state.engine.check(base.policy or "service", ctx.caller.context(ctx.env))
    ]
    if bases:
        offer.functions.append(knowledge_tool(ctx.platform, ctx.state, bases, ctx.caller))
