"""The project's app connections (Notion, Jira, Linear, GitHub, Stripe…), offered to Pawa as tools.

They are the connections set up under AI → Connections, the same ones agents use: Pawa reaches each with its stored key. What
the mode allows decides which of their tools Pawa gets and whether it must ask first:

* Plan: only the tools that read.
* Ask: everything; a tool that writes waits for the person's yes, like a change to a definition does.
* Auto: everything, as it goes.

An app that can't be reached when a run starts (a wrong key, the service down) is left out of that run and named, so one broken
connection never stops Pawa from working.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.tools.base import labels, safe_name
from pawabase_server.ai.agents.tools.notion import NOTION_ACTIONS, notion_tools
from pawabase_server.db.models import Connection

logger = logging.getLogger("pawabase.builder.apps")

#: How long an app's server has to answer before a run starts without it.
REACH_SECONDS = 8.0


@dataclass
class Apps:
    toolsets: list[AbstractToolset[Any]] = field(default_factory=list)
    #: ``name (what it is)`` for each app Pawa can use in this run.
    ready: list[str] = field(default_factory=list)
    #: ``name: why`` for each app it couldn't reach.
    missing: list[str] = field(default_factory=list)

    def note(self) -> str:
        """What Pawa is told about its apps at the start of a run."""
        if not self.ready and not self.missing:
            return ""
        lines = []
        if self.ready:
            lines.append(
                "Apps you can use in this run, through tools named after each (for example `notion_search`): "
                + "; ".join(self.ready)
                + ". Use them when the person asks for something in one of these services."
            )
        if self.missing:
            lines.append("Apps that couldn't be reached just now, so leave them out: " + "; ".join(self.missing) + ".")
        return "\n".join(lines)


def _for_mode(toolset: AbstractToolset[Any], mode: str) -> AbstractToolset[Any]:
    if mode == "plan":
        return toolset.filtered(lambda _ctx, definition: not labels(definition)["writes"])
    if mode == "ask":
        return toolset.approval_required(lambda _ctx, definition, _args: bool(labels(definition)["writes"]))
    return toolset


async def _reachable(toolset: Any) -> None:
    """Open an MCP server's session and list its tools: a wrong key or an unreachable address fails here, not mid-run."""
    async with toolset:
        await toolset.list_tools()


async def gather(platform: Any, env: str, mode: str) -> Apps:
    """Every switched-on connection of the environment, as toolsets for this run."""
    apps = Apps()
    state = await platform.state(env)
    for connection in await Connection.filter(environment_id=state.environment.id, enabled=True).order_by("name"):
        try:
            if connection.kind == "mcp":
                toolset: AbstractToolset[Any] = connections.mcp_toolset(platform, state, connection)
                await asyncio.wait_for(_reachable(toolset), REACH_SECONDS)
                what = (connection.config or {}).get("url", "an app")
            elif connection.kind == "notion":
                spec = {"connection": connection.name, "actions": list(NOTION_ACTIONS)}
                toolset = FunctionToolset(notion_tools(platform, state, spec, connection))
                what = "Notion"
            elif connection.kind == "web_search":
                found = connections.search_tools(state, connection)
                for tool in found:
                    tool.metadata = {**(tool.metadata or {}), "writes": False}
                toolset = FunctionToolset(found)
                what = "web search"
            else:
                continue
        except Exception as error:  # noqa: BLE001 - one app that can't be reached never stops the run
            reason = "it didn't answer in time" if isinstance(error, TimeoutError) else str(error)[:160] or type(error).__name__
            logger.info("Pawa left out %s in %s: %s", connection.name, env, reason)
            apps.missing.append(f"{connection.name}: {reason}")
            continue
        apps.toolsets.append(_for_mode(toolset.prefixed(safe_name(connection.name)), mode))
        apps.ready.append(f"{connection.name} ({what})")
    return apps
