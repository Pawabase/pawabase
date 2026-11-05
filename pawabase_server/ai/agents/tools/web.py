"""The web: reading pages, and searching with DuckDuckGo, Tavily, Exa or the model's own search. All pydantic_ai's own tools."""

from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import WebSearch
from pydantic_ai.toolsets import FunctionToolset

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.tools.base import Context, Offer, Rules, connection_named, labelled


async def add_fetch(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    """Open an address and read it, refusing private addresses even through redirects."""
    offer.functions.append(
        labelled(
            connections.fetch_tool(ctx.platform, allowed_domains=spec.get("allow_hosts")), spec
        )
    )


async def add_search(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    if spec.get("provider") == "model":
        # The model searches for itself, so its results never pass through a tool: treat the run as having read them.
        offer.capabilities.append(WebSearch(local="duckduckgo"))
        offer.reads_outside = True
        return
    if spec.get("provider") == "duckduckgo":
        offer.functions.append(labelled(connections.duckduckgo_search_tool(max_results=5), spec))
        return
    connection = await connection_named(ctx.state, spec)
    found = [labelled(made, spec) for made in connections.search_tools(ctx.state, connection)]
    if len(found) == 1:
        offer.functions += found
    else:
        # Exa's four tools are a toolset of their own, which tool search can keep out of sight.
        offer.apps.append(Rules(FunctionToolset(found, max_retries=2)))
