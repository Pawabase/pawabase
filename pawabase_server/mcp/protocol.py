"""The Model Context Protocol, served without an SDK dependency.

What an AI client managing a Pawabase environment needs, over JSON-RPC 2.0:
``initialize`` and ``ping``; ``tools/list`` and ``tools/call``;
``resources/list``, ``resources/templates/list`` and ``resources/read``; and
``prompts/list`` and ``prompts/get``. The server is stateless — no session
ids, no SSE streams, no subscriptions — so the Streamable HTTP transport is a
single POST endpoint that answers ``application/json``, and the stdio
transport is newline-delimited JSON-RPC on stdin/stdout. Both transports share
:class:`MCPSession`.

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
Build and run one Pawabase system: tables and their APIs, access policies,
flows, schedules, storage, email, webhooks, secrets, logs and promotion
between environments. Read pawabase://guide once; read
pawabase://{env}/overview to see what an environment holds.

Working on a table is a three-step sequence: create or update the resource
definition, preview the SQL with get_schema_changes, apply it with
migrate_resource, then read and write records. Definitions are validated on
save, so an invalid definition is refused with the reason, never
half-applied. Columns are never dropped or retyped automatically.

Calls that can't be undone (deleting, revoking, replacing a secret, sending
email, writing SQL, promoting for real) refuse to run until they repeat a
value in confirm. When one asks, check with the user, then call again with
exactly the value the message names. Never fill it in on your own.

Prefer record tools over SQL writes: they run the platform's policies, flows
and webhooks. run_sql is read-only unless allow_write is set.

Every tool acts as the API key presented to this server and is held to its
environment and scopes; tools the key can't use are not listed. A refusal
that names a scope is a permission boundary, not a bug: tell the user which
scope is missing instead of retrying. Every call is recorded in the audit log
under the key.
"""

# JSON-RPC error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002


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

    def __init__(
        self,
        tools: Any,
        call_tool: Callable[[str, dict[str, Any]], Awaitable[Any]],
        *,
        resources: Any = None,
        prompts: Any = None,
    ):
        self.tools = tools
        self.call_tool = call_tool
        self.resources = resources
        self.prompts = prompts

    def initialize_result(self, requested: str | None = None) -> dict[str, Any]:
        capabilities: dict[str, Any] = {"tools": {"listChanged": False}}
        if self.resources is not None:
            capabilities["resources"] = {"subscribe": False, "listChanged": False}
        if self.prompts is not None:
            capabilities["prompts"] = {"listChanged": False}
        return {
            "protocolVersion": requested if requested in KNOWN_VERSIONS else PROTOCOL_VERSION,
            "capabilities": capabilities,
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
        if not isinstance(method, str):
            return rpc_error(message_id, INVALID_REQUEST, "a request needs a method")
        if method.startswith("resources/") and self.resources is not None:
            return await self._resources(message_id, method, params)
        if method.startswith("prompts/") and self.prompts is not None:
            return self._prompts(message_id, method, params)
        return rpc_error(message_id, METHOD_NOT_FOUND, f"no method {method!r}")

    async def _resources(
        self, message_id: Any, method: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        if method == "resources/list":
            return _result(message_id, {"resources": self.resources.listing()})
        if method == "resources/templates/list":
            return _result(message_id, {"resourceTemplates": self.resources.templates()})
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str):
                return rpc_error(message_id, INVALID_PARAMS, "resources/read needs a uri")
            try:
                return _result(message_id, await self.resources.read(uri))
            except ToolError as exc:
                return rpc_error(message_id, RESOURCE_NOT_FOUND, str(exc), {"uri": uri})
        return rpc_error(message_id, METHOD_NOT_FOUND, f"no method {method!r}")

    def _prompts(self, message_id: Any, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "prompts/list":
            return _result(message_id, {"prompts": self.prompts.listing()})
        if method == "prompts/get":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return rpc_error(message_id, INVALID_PARAMS, "prompts/get needs a name")
            try:
                return _result(message_id, self.prompts.get(name, arguments))
            except KeyError:
                return rpc_error(message_id, INVALID_PARAMS, f"no prompt {name!r}")
            except ToolError as exc:
                return rpc_error(message_id, INVALID_PARAMS, str(exc))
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
