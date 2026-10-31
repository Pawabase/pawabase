"""The Model Context Protocol, served without an SDK dependency.

Only what an AI client managing a Pawabase environment needs: ``initialize``,
``ping``, ``tools/list`` and ``tools/call`` over JSON-RPC 2.0. The server is
stateless — no session ids, no SSE streams, no subscriptions — so the
Streamable HTTP transport is a single POST endpoint that answers
``application/json``, and the stdio transport is newline-delimited JSON-RPC
on stdin/stdout. Both transports share :class:`MCPSession`.

Tool calls do not re-implement the management plane: every tool is one call
to it through an in-process :class:`~pawabase_server.core.clients.ServiceClient`
(the same pattern as the Studio API), so definition validation, schema
migration, side effects and audit records behave exactly as they do when
Studio or the CLI makes the change.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from pawabase_server import __version__

PROTOCOL_VERSION = "2025-06-18"
KNOWN_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}

INSTRUCTIONS = """\
Manage one Pawabase installation: environments, table/resource definitions,
schema migrations, records, read-only SQL, flows, policies and users.

Working on a table is a three-step sequence: create or update the resource
definition, apply it with migrate_resource (or get_schema_changes to preview
the SQL), then read and write records. Definitions are validated on save, so
an invalid definition is refused with the reason, never half-applied. Columns
are never dropped or retyped automatically; a type change is a migration you
make deliberately.

Full-text search is available on list_records with the q argument once the
resource's operations.list.search.fields names text fields. run_sql is
read-only unless allow_write is explicitly set; writes still go through the
platform's normal side effects only when made through record tools, so prefer
them over SQL writes.

Every tool acts with the authority of the credential presented to this
server: a secret API key manages its own environment only. A 403 or an
environment mismatch is a permission boundary, not a bug — say which
permission is missing instead of retrying.
"""

# JSON-RPC error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def rpc_error(message_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": message_id, "error": error}


def _result(message_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


class ToolError(Exception):
    """A tool refused or failed; reported to the client as ``isError`` content."""


class MCPSession:
    """One stateless protocol handler. *call_tool* runs a tool by name."""

    def __init__(self, tools: Any, call_tool: Callable[[str, dict[str, Any]], Awaitable[Any]]):
        self.tools = tools
        self.call_tool = call_tool

    def initialize_result(self, requested: str | None = None) -> dict[str, Any]:
        return {
            "protocolVersion": requested if requested in KNOWN_VERSIONS else PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "pawabase", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    async def handle(self, message: Any) -> dict[str, Any] | None:
        """Answer one decoded JSON-RPC message; ``None`` for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return rpc_error(None, INVALID_REQUEST, "expected one JSON-RPC 2.0 message")
        method = message.get("method")
        message_id = message.get("id")
        if method is None and ("result" in message or "error" in message):
            return None
        if isinstance(method, str) and method.startswith("notifications/"):
            return None
        if message_id is None:
            return rpc_error(None, INVALID_REQUEST, "a request needs an id")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return rpc_error(message_id, INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            return _result(message_id, self.initialize_result(params.get("protocolVersion")))
        if method == "ping":
            return _result(message_id, {})
        if method == "tools/list":
            return _result(message_id, {"tools": self.tools})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return rpc_error(message_id, INVALID_PARAMS, "tools/call needs name and arguments")
            try:
                output = await self.call_tool(name, arguments)
            except ToolError as exc:
                return _result(message_id, _tool_content(str(exc), is_error=True))
            except KeyError:
                return rpc_error(message_id, INVALID_PARAMS, f"no tool {name!r}")
            return _result(message_id, _tool_content(output))
        return rpc_error(message_id, METHOD_NOT_FOUND, f"no method {method!r}")


def _tool_content(output: Any, is_error: bool = False) -> dict[str, Any]:
    """Tool output as text content plus structured content for capable clients."""
    text = output if isinstance(output, str) else json.dumps(output, indent=2, default=str)
    content: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if not isinstance(output, str):
        content["structuredContent"] = output if isinstance(output, dict) else {"result": output}
    if is_error:
        content["isError"] = True
    return content
