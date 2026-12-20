"""One protocol session, independent of transport.

A session is built for one credential. With a scoped API key, ``tools/list`` shows only the tools those scopes cover,
every management call a tool makes is checked against them again, and every call names the key in the audit log.
"""

from __future__ import annotations

import fnmatch
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from gatekit import PlatformContext

from control.observe.mcp import scopes as key_scopes
from control.observe.mcp.client import ServiceClient
from control.observe.mcp.prompts import Prompts
from control.observe.mcp.protocol import MCPSession, ToolError
from control.observe.mcp.resources import Resources
from control.observe.mcp.tools import BY_NAME, TOOLS, call_tool, tool_views, usable

log = logging.getLogger("pawabase.mcp")

#: Told about each finished tool call: ``(tool, arguments, error or None)``.
Recorder = Callable[[str, str, dict[str, Any], str | None], Awaitable[None]]


def needed_scope(method: str, path: str) -> str:
    """The scope that would let a key make this management call, for the refusal message."""
    kind = "read" if method.upper() in key_scopes.READ_METHODS else "write"
    for family in key_scopes.FAMILIES:
        if family.id != "admin" and any(fnmatch.fnmatchcase(path, p) for p in family.patterns):
            return f"{family.id}:{kind}"
    return "admin:*"


class ManagementClient:
    """Keep tool paths short, hold every call to the key's scopes, and act as that key."""

    def __init__(self, client: ServiceClient, context: PlatformContext | None = None):
        self.client = client
        self.context = context
        self.scopes = context.scopes if context is not None else ()

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        full = f"/platform/v1{path.split('?', 1)[0]}"
        if not key_scopes.allows(self.scopes, method, full):
            raise ToolError(
                f"this API key's scopes don't allow {method.upper()} {full}: it needs "
                f"{needed_scope(method, full)!r}. Ask the user for a key with that scope; don't retry."
            )
        return self.client.request(method, f"/platform/v1{path}", context=self.context, **kwargs)

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> Any:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Any:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Any:
        return self.request("DELETE", path, **kwargs)


def make_session(
    client: ServiceClient,
    context: PlatformContext | None = None,
    record: Recorder | None = None,
) -> MCPSession:
    """A session over *client*. A *context* holds a secret key to its scopes."""
    scopes = context.scopes if context is not None else ()
    management = ManagementClient(client, context)

    def allowed(name: str) -> bool:
        return usable(BY_NAME[name], scopes)

    visible = [item for item in TOOLS if allowed(item.name)]

    async def run(name: str, arguments: dict[str, Any]) -> Any:
        if name not in BY_NAME:
            raise KeyError(name)
        error: str | None = None
        try:
            if not allowed(name):
                item = BY_NAME[name]
                wanted = (
                    needed_scope(item.probe[0], f"/platform/v1{item.probe[1]}")
                    if item.probe
                    else "full access"
                )
                raise ToolError(f"this API key can't use {name}: it needs {wanted!r}")
            return await call_tool(management, name, arguments)
        except ToolError as exc:
            error = str(exc)
            raise
        finally:
            if record is not None:
                try:
                    await record(name, arguments, error)
                except Exception:  # the audit trail must never turn a finished call into a failure
                    log.exception("could not record MCP tool call %s", name)

    resources = Resources(management, lambda path: usable_path(scopes, path))
    return MCPSession(tool_views(visible), run, resources=resources, prompts=Prompts())


def usable_path(scopes: tuple[str, ...], path: str) -> bool:
    """Whether the key may read *path* (relative to ``/platform/v1``)."""
    return key_scopes.allows(scopes, "GET", f"/platform/v1{path}")


def tool_call_details(arguments: dict[str, Any], error: str | None) -> dict[str, Any]:
    """What the audit log keeps about one tool call: never argument values, which may hold rows or secrets."""
    details: dict[str, Any] = {"ok": error is None, "arguments": sorted(arguments)}
    if error is not None:
        details["error"] = error[:300]
    return details
