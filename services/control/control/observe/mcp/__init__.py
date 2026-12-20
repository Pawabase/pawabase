"""The Pawabase MCP server: AI clients managing an environment.

Two transports, one protocol handler, one tool set:

* **Streamable HTTP** at ``/mcp/v1`` (``mcp.routes``) — for remote clients
  (ChatGPT connectors, Codex, custom agents), authenticated with a secret API
  key that manages its own environment.
* **stdio** (``mcp.stdio``, the ``pawabase-server mcp`` command) — for local
  clients (Claude Desktop, Codex CLI), acting with the installation's own
  authority on the machine it runs on.
"""
