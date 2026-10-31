"""One protocol session, independent of transport."""

from __future__ import annotations

from typing import Any

from pawabase_server.core.clients import ServiceClient
from pawabase_server.mcp.protocol import MCPSession, ToolError
from pawabase_server.mcp.tools import call_tool, tool_views


class ManagementClient:
    """Keep tool paths short while routing every call to the management plane."""

    def __init__(self, client: ServiceClient):
        self.client = client

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        return self.client.request(method, f"/platform/v1{path}", **kwargs)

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
    client: ServiceClient, default_env: str, restrict_env: str | None = None
) -> MCPSession:
    """A session over *client*. *restrict_env* pins a secret key to its own environment."""

    async def run(name: str, arguments: dict[str, Any]) -> Any:
        if restrict_env and arguments.get("env") not in (None, restrict_env):
            raise ToolError(
                f"this API key manages environment {restrict_env!r}, not {arguments['env']!r}"
            )
        if restrict_env and name == "create_environment":
            raise ToolError("an environment API key cannot create another environment")
        if restrict_env and name == "request_platform":
            path = arguments.get("path", "")
            prefix = f"/envs/{restrict_env}"
            if (
                path != "/envs/{env}"
                and not path.startswith("/envs/{env}/")
                and path != prefix
                and not path.startswith(f"{prefix}/")
            ):
                raise ToolError(
                    f"an environment API key can only request paths under {prefix}/; use the '{{env}}' placeholder"
                )
        return await call_tool(ManagementClient(client), default_env, name, arguments)

    return MCPSession(tool_views(), run)
