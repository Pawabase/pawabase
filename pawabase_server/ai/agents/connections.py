"""Reaching other services. The web and MCP are pydantic_ai's own tools; this only supplies their keys and addresses.

Notion is the exception: pydantic_ai has no Notion tool, and Notion's hosted MCP server only takes a person signing in through
a browser, which a server can't do. So its REST API is called directly here, and the tools in ``tools.py`` are ordinary
pydantic_ai tools over these functions. Knowledge base sync needs the same calls.
"""

from __future__ import annotations

import base64
import warnings
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from pydantic_ai._warnings import PydanticAIDeprecationWarning
from pydantic_ai.common_tools.duckduckgo import duckduckgo_search_tool
from pydantic_ai.common_tools.exa import ExaToolset
from pydantic_ai.common_tools.tavily import tavily_search_tool
from pydantic_ai.common_tools.web_fetch import web_fetch_tool
from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import Tool

from pawabase_server.infra.outbound import OutboundRefused, check_target, request_with_retries

MAX_PAGE_CHARS = 20_000
NOTION = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
NOTION_BLOCK_LIMIT = 500
SEARCH_PROVIDERS = ("tavily", "exa", "duckduckgo")
#: Providers that work without a key of their own.
KEYLESS_SEARCH = ("duckduckgo",)


class ToolFailure(Exception):
    """A tool could not do what was asked. The message goes back to the model, so it should say what went wrong."""


def _private_allowed(platform: Any) -> bool:
    return platform.settings.app_env in ("local", "testing")


def _trusted_hosts(platform: Any) -> list[str]:
    return [h.strip() for h in platform.settings.outbound_allow_hosts.split(",") if h.strip()]


def secret_of(state: Any, connection: Any) -> str:
    value = state.secret_values.get(connection.secret or "")
    if not value:
        raise ToolFailure(
            f"{connection.name} needs the secret {connection.secret or '(none named)'}, which isn't set"
        )
    return value


# ── the web ──────────────────────────────────────────────────────────────


def search_tools(state: Any, connection: Any) -> list[Tool[Any]]:
    """pydantic_ai's search tools for a connection's provider, holding the connection's key.

    Exa brings four (search, pages like one, a page's contents, and a cited answer); the others one each.
    """
    provider = (connection.config or {}).get("provider")
    if provider == "tavily":
        return [tavily_search_tool(secret_of(state, connection), max_results=5)]
    if provider == "exa":
        # Exa's toolset is deprecated in favour of a separate harness package; it is still pydantic_ai's own and works.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", PydanticAIDeprecationWarning)
            toolset = ExaToolset(
                secret_of(state, connection), num_results=5, max_characters=MAX_PAGE_CHARS
            )
        return list(toolset.tools.values())
    if provider == "duckduckgo":
        return [duckduckgo_search_tool(max_results=5)]
    raise ToolFailure(
        f"{connection.name} has no search provider set; choose one of {', '.join(SEARCH_PROVIDERS)}"
    )


#: A page that hasn't arrived by then won't: better the agent hears so than the run waits out its limit.
FETCH_SECONDS = 15


def fetch_tool(platform: Any, *, allowed_domains: list[str] | None = None) -> Tool[Any]:
    """pydantic_ai's page reader: it refuses private addresses, including through redirects, and returns the page as markdown."""
    return web_fetch_tool(
        max_content_length=MAX_PAGE_CHARS,
        timeout=FETCH_SECONDS,
        allowed_domains=allowed_domains or None,
        allow_local_urls=_private_allowed(platform),
    )


async def read_page(platform: Any, url: str) -> dict[str, Any]:
    """A page's title and text, for adding it to a knowledge base."""
    try:
        return await fetch_tool(platform).function(url)
    except ModelRetry as error:
        raise ToolFailure(str(error)) from error


# ── MCP ──────────────────────────────────────────────────────────────────


#: How a connection's key is sent. Most apps take a bearer token; some want their own header or prefix, and Atlassian an email with it.
MCP_AUTH = ("bearer", "header", "basic", "url")


def auth_headers(state: Any, connection: Any) -> dict[str, str]:
    """The header an app's server expects its key in. A server that needs no key gets none."""
    if not connection.secret:
        return {}
    config = connection.config or {}
    if config.get("auth") == "url":
        return {}  # the key goes in the address instead (see server_address)
    token = secret_of(state, connection)
    header = config.get("header") or "authorization"
    auth = config.get("auth") or ("bearer" if header.lower() == "authorization" else "header")
    if auth == "basic":
        pair = f"{config.get('username') or ''}:{token}".encode()
        return {header: f"Basic {base64.b64encode(pair).decode()}"}
    if auth == "bearer":
        return {header: f"{config.get('scheme') or 'Bearer'} {token}"}
    return {header: token}


def server_address(state: Any, connection: Any) -> str:
    """An app server's address. Some services take their key in the address itself (Bright Data, Make, Browserbase): their
    address holds ``{key}``, and the stored secret goes there only now, so the key never sits in the connection's settings."""
    config = connection.config or {}
    url = config.get("url") or ""
    if config.get("auth") == "url" and "{key}" in url:
        return url.replace("{key}", quote(secret_of(state, connection), safe=""))
    return url


def mcp_toolset(platform: Any, state: Any, connection: Any) -> MCPToolset[Any]:
    """pydantic_ai's toolset for a remote MCP server. Its address has to pass the same outbound rules as everything else."""
    url = server_address(state, connection)
    if not url:
        raise ToolFailure(f"{connection.name} has no server address")
    try:
        check_target(
            url, allow_private=_private_allowed(platform), allow_hosts=_trusted_hosts(platform)
        )
    except OutboundRefused as error:
        raise ToolFailure(str(error)) from error
    headers = auth_headers(state, connection)
    # A tool's own error goes back to the model as a failed call, and doesn't burn the run's retries.
    return MCPToolset(
        url, id=connection.name, headers=headers or None, tool_error_behavior="failed"
    )


# ── Notion ───────────────────────────────────────────────────────────────


async def _notion(
    platform: Any,
    state: Any,
    connection: Any,
    method: str,
    path: str,
    *,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        response = await request_with_retries(
            platform.outbound,
            method,
            f"{NOTION}{path}",
            headers={
                "authorization": f"Bearer {secret_of(state, connection)}",
                "notion-version": NOTION_VERSION,
            },
            json_body=json_body,
            params=params,
            allow_private=_private_allowed(platform),
            allow_hosts=_trusted_hosts(platform),
        )
    except OutboundRefused as error:
        raise ToolFailure(str(error)) from error
    except httpx.HTTPError as error:
        raise ToolFailure(
            f"could not reach {urlparse(NOTION).hostname}: {type(error).__name__}"
        ) from error
    if response["status"] != 200:
        body = response["body"]
        detail = body.get("message") if isinstance(body, dict) else str(body)[:200]
        raise ToolFailure(f"Notion answered {response['status']}: {detail}")
    return response["body"]


def _plain(rich: list[dict[str, Any]] | None) -> str:
    return "".join(part.get("plain_text", "") for part in rich or [])


def page_title(page: dict[str, Any]) -> str:
    for value in (page.get("properties") or {}).values():
        if isinstance(value, dict) and value.get("type") == "title":
            return _plain(value.get("title"))
    return _plain(page.get("title")) or "Untitled"


async def notion_search(
    platform: Any, state: Any, connection: Any, query: str = "", limit: int = 10
) -> list[dict[str, Any]]:
    body = await _notion(
        platform, state, connection, "POST", "/search",
        json_body={"query": query, "page_size": max(1, min(int(limit), 100)), "filter": {"property": "object", "value": "page"}},
    )  # fmt: skip
    return [
        {
            "id": page.get("id"),
            "title": page_title(page),
            "url": page.get("url"),
            "last_edited": page.get("last_edited_time"),
        }
        for page in body.get("results") or []
    ]


async def notion_read(platform: Any, state: Any, connection: Any, page_id: str) -> str:
    """A page's text, following nested blocks a few levels down."""
    lines: list[str] = []
    seen = 0

    async def walk(block_id: str, depth: int) -> None:
        nonlocal seen
        cursor = None
        while seen < NOTION_BLOCK_LIMIT:
            params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            body = await _notion(
                platform, state, connection, "GET", f"/blocks/{block_id}/children", params=params
            )
            for block in body.get("results") or []:
                seen += 1
                kind = block.get("type", "")
                content = block.get(kind)
                text = _plain(content.get("rich_text")) if isinstance(content, dict) else ""
                if text:
                    lines.append(("  " * depth) + text)
                if block.get("has_children") and depth < 3 and kind != "child_page":
                    await walk(block["id"], depth + 1)
            cursor = body.get("next_cursor")
            if not cursor:
                return

    await walk(page_id, 0)
    return "\n\n".join(lines)


def _paragraphs(text: str) -> list[dict[str, Any]]:
    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": part[:2000]}}]},
        }
        for part in text.split("\n\n")
        if part.strip()
    ][:100]


async def notion_create(
    platform: Any, state: Any, connection: Any, parent_page_id: str, title: str, content: str = ""
) -> dict[str, Any]:
    body = await _notion(
        platform, state, connection, "POST", "/pages",
        json_body={
            "parent": {"page_id": parent_page_id},
            "properties": {"title": {"title": [{"type": "text", "text": {"content": title[:2000]}}]}},
            "children": _paragraphs(content),
        },
    )  # fmt: skip
    return {"id": body.get("id"), "url": body.get("url")}


async def notion_append(
    platform: Any, state: Any, connection: Any, page_id: str, content: str
) -> dict[str, Any]:
    body = await _notion(
        platform,
        state,
        connection,
        "PATCH",
        f"/blocks/{page_id}/children",
        json_body={"children": _paragraphs(content)},
    )
    return {"appended": len(body.get("results") or [])}
