"""The stdio transport: ``pawabase-server mcp``.

Newline-delimited JSON-RPC 2.0 on stdin/stdout, for local MCP clients
(Claude Desktop, Codex CLI, ``mcp dev``). The session runs inside the full
application, started and stopped with it, and acts with the installation's
own authority on this machine — the same trust as the CLI. Logs go to stderr;
stdout carries protocol messages only.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from pawabase_server.core.clients import ServiceClient
from pawabase_server.db.models import AuditEntry
from pawabase_server.mcp.protocol import PARSE_ERROR, rpc_error
from pawabase_server.mcp.service import make_session, tool_call_details
from pawabase_server.settings import Settings


async def run(settings: Settings) -> int:
    from pawabase_server.app import create_app

    app = create_app(settings)
    await app._startup()
    client = ServiceClient(
        "http://mcp.stdio", secret=settings.internal_secret, issuer="mcp", app=app
    )

    async def record(tool: str, env: str, arguments: dict[str, Any], error: str | None) -> None:
        await AuditEntry.create(
            env=env,
            actor="mcp:stdio",
            action="mcp.tool",
            target=tool,
            details=tool_call_details(arguments, error),
        )

    session = make_session(client, "development", record=record)
    loop = asyncio.get_running_loop()
    try:
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break  # the client closed stdin: the session is over
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                response = rpc_error(None, PARSE_ERROR, "invalid JSON")
            else:
                response = await session.handle(message)
            if response is not None:
                sys.stdout.write(json.dumps(response, default=str) + "\n")
                sys.stdout.flush()
    finally:
        await client.close()
        await app._shutdown()
    return 0
