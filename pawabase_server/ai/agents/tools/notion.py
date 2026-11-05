"""Notion through its REST API: find, read, create and add to pages, with the connection's key.

Notion's own hosted MCP server signs in through a browser, which a server can't do for you, so these talk to the API directly.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.tools import Tool

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.tools.base import Context, Offer, approval, connection_named, tool
from pawabase_server.db.models import Connection

NOTION_ACTIONS = ("search", "read", "create", "append")


def notion_tools(
    platform: Any, state: Any, spec: dict[str, Any], connection: Connection
) -> list[Tool[Any]]:
    async def search(query: str = "", limit: int = 10) -> Any:
        return {
            "pages": await connections.notion_search(platform, state, connection, query, int(limit))
        }

    async def read(page_id: str) -> Any:
        return {"text": await connections.notion_read(platform, state, connection, page_id)}

    async def create(parent_page_id: str, title: str, content: str = "") -> Any:
        return await connections.notion_create(
            platform, state, connection, parent_page_id, title, content
        )

    async def append(page_id: str, content: str) -> Any:
        return await connections.notion_append(platform, state, connection, page_id, content)

    page = {"page_id": {"type": "string"}}
    shapes = {
        "search": (
            "Find pages in Notion by title.",
            {"query": {"type": "string"}, "limit": {"type": "integer"}},
            [],
            search,
            False,
        ),
        "read": ("Read a Notion page's text.", page, ["page_id"], read, False),
        "create": (
            "Create a Notion page under another page.",
            {
                "parent_page_id": {"type": "string"},
                "title": {"type": "string"},
                "content": {"type": "string"},
            },
            ["parent_page_id", "title"],
            create,
            True,
        ),
        "append": (
            "Add text to the end of a Notion page.",
            {**page, "content": {"type": "string"}},
            ["page_id", "content"],
            append,
            True,
        ),
    }
    out = []
    for action in spec.get("actions") or ["search", "read"]:
        if action in shapes:
            description, properties, required, function, writes = shapes[action]
            out.append(
                tool(
                    f"notion_{action}",
                    description,
                    {"type": "object", "properties": properties, "required": required},
                    function,
                    writes=writes,
                    untrusted=not writes,
                    approval=approval(spec, writes),
                )
            )
    return out


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    offer.functions += notion_tools(
        ctx.platform, ctx.state, spec, await connection_named(ctx.state, spec)
    )
