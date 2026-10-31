# Connect AI clients with MCP

Pawabase includes a Model Context Protocol (MCP) server for managing a backend with ChatGPT, Codex, Claude, or another MCP client. It can inspect and change environments, definitions, tables, records, users, flows, keys, secrets, SQL, code, jobs, logs, backups, and operational settings.

No extra MCP package or container is required. The same Pawabase image provides both transports:

- **Remote / hosted clients:** Streamable HTTP at `POST /mcp/v1` on the normal public port.
- **Local clients:** newline-delimited JSON-RPC over stdio with `pawabase-server mcp`.

The implementation speaks MCP protocol versions `2024-11-05`, `2025-03-26`, and `2025-06-18`. HTTP is stateless and returns ordinary JSON responses. It does not provide SSE streams, resumable sessions, or the deprecated HTTP+SSE transport; `GET` and `DELETE` return 405.

## 1. Make a credential for remote access

In Studio, open the environment's **API keys** page and create a **secret** key for MCP. A publishable key is deliberately refused. You can also make one through the management API:

```sh
curl -X POST 'https://backend.example.com/platform/v1/envs/development/keys' \
  -H 'apikey: pb_sk_existing_management_key' \
  -H 'content-type: application/json' \
  -d '{"name":"Codex MCP","role":"secret"}'
```

The response's `key` field is shown only once. Store it in the client or an environment variable, never in a committed configuration file or a chat message.

Remote MCP accepts either equivalent header:

```text
apikey: pb_sk_...
Authorization: Bearer pb_sk_...
```

Bearer authentication is enabled only for `/mcp/v1`; it does not change the other Pawabase APIs. The key is pinned to its own environment. It cannot create another environment or use `request_platform` to escape that boundary. Restrict its routes/IP addresses and rotate or revoke it like any other secret key.

For a hosted connector, the server must have a public **HTTPS** URL. Do not expose the internal port 8001.

## 2. Connect a client

### Codex CLI, desktop, or IDE

Set the key in the environment that launches Codex:

```sh
export PAWABASE_API_KEY='pb_sk_...'
```

Add this to `~/.codex/config.toml` (or a trusted project's `.codex/config.toml`):

```toml
[mcp_servers.pawabase]
url = "https://backend.example.com/mcp/v1"
env_http_headers = { apikey = "PAWABASE_API_KEY" }
default_tools_approval_mode = "writes"
startup_timeout_sec = 20
tool_timeout_sec = 60
```

`writes` lets read-only tools run automatically and asks before changes. The tools include read-only/destructive annotations; keep approval enabled for production. To use a Bearer credential instead:

```toml
[mcp_servers.pawabase]
url = "https://backend.example.com/mcp/v1"
bearer_token_env_var = "PAWABASE_API_KEY"
default_tools_approval_mode = "writes"
```

Run `codex mcp list` to inspect the connection, or `/mcp` in the Codex TUI. Codex's shared configuration also works in its desktop app and IDE extension. See [OpenAI's MCP configuration guide](https://developers.openai.com/codex/mcp/).

For a local stdio connection instead:

```toml
[mcp_servers.pawabase]
command = "/absolute/path/to/pawabase/.venv/bin/pawabase-server"
args = ["mcp"]
cwd = "/absolute/path/to/pawabase"
default_tools_approval_mode = "writes"
```

The stdio process reads the normal `PAWABASE_*` settings. Pass its database and secrets in an `env` table if they are not already in its environment.

### ChatGPT

Use the remote MCP/plugin connection flow available in your ChatGPT workspace and provide:

- **Server URL:** `https://backend.example.com/mcp/v1`
- **Authentication:** API key / Bearer token `pb_sk_...`, or a custom `apikey` header when the connector offers it.
- **Write approval:** enabled, especially for production.

ChatGPT's current hosted connection flow may require an administrator-enabled plugin or approved connector. If that flow only offers OAuth, Pawabase's API-key endpoint cannot complete an OAuth login by itself; use Codex/Claude, or place an organization-approved OAuth-to-Pawabase credential proxy in front of it. Do not disable authentication to make a connector work. See [OpenAI's MCP connection guide](https://developers.openai.com/codex/mcp/).

### Claude Desktop — local

Edit `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "pawabase": {
      "command": "/absolute/path/to/pawabase/.venv/bin/pawabase-server",
      "args": ["mcp"],
      "cwd": "/absolute/path/to/pawabase"
    }
  }
}
```

Restart Claude Desktop after changing the file. The process needs the same `PAWABASE_*` configuration as the server.

### Claude Code — remote

```sh
claude mcp add --transport http pawabase \
  'https://backend.example.com/mcp/v1' \
  --header 'apikey: pb_sk_...'
```

Other clients can use the same URL and headers. Select **Streamable HTTP**, not the legacy SSE transport.

## 3. Docker

The normal `serve` container already exposes MCP on its public listener. Pull the new image and recreate it, then connect to `http://localhost:8080/mcp/v1` locally or `https://<host>/mcp/v1` remotely:

```sh
docker compose pull && docker compose up -d pawabase
# Development override:
docker compose -f docker-compose.dev.yml up -d --build pawabase
```

Both Compose files pass `PAWABASE_MCP_ENABLED` (default `true`). To disable remote MCP:

```sh
PAWABASE_MCP_ENABLED=false docker compose up -d pawabase
```

For a local MCP client that launches stdio inside the running production container, use a command configuration equivalent to:

```json
{
  "mcpServers": {
    "pawabase": {
      "command": "docker",
      "args": ["compose", "exec", "-i", "pawabase", "pawabase-server", "mcp"],
      "cwd": "/absolute/path/to/pawabase"
    }
  }
}
```

For the development Compose file, insert `"-f", "docker-compose.dev.yml"` after `"compose"`. Keep `-i`: stdin is the protocol channel. `docker compose exec` without `-T` is intentional; do not allocate a terminal for clients that require clean newline-delimited JSON. A standalone container works too:

```sh
docker run -i --rm --env-file .env ghcr.io/pawabase/pawabase:latest mcp
```

The stdio command has installation authority, like the administrative CLI. Protect the host/container accordingly. `PAWABASE_MCP_ENABLED=false` disables only HTTP, not this explicitly launched local command.

## 4. What the AI can use

There are 27 tools. Each typed tool calls the existing `/platform/v1` management API in-process; it does not bypass validation, migrations, policies, audit entries, events, realtime notifications, or quotas.

| Area | Tools |
|---|---|
| Environments | `list_environments`, `create_environment`, `update_environment`, `delete_environment` |
| Resources and schema | `list_resources`, `get_resource`, `create_resource`, `update_resource`, `delete_resource`, `migrate_resource`, `get_schema_changes` |
| Records | `list_records`, `create_record`, `update_record`, `delete_record`, `import_records` |
| Database | `list_tables`, `describe_table`, `run_sql` |
| Definitions and automation | `manage_definition`, `list_flows`, `run_flow`, `list_policies` |
| Users and credentials | `list_users`, `create_api_key`, `revoke_api_key` |
| Everything else | `request_platform` |

`manage_definition` handles `schemas`, `transformers`, `policies`, `resources`, `routes`, `flows`, `buckets`, `mail-templates`, `subscriptions`, `webhooks`, `inbound-hooks`, and `schedules`, with actions `list`, `get`, `create`, `update`, and `delete`.

`request_platform` is the advanced escape hatch for secrets, mounted code, jobs, logs, metrics, backups, releases, storage operations, firewall settings, and the remaining management endpoints. Its path is relative to `/platform/v1`; use the literal `{env}` placeholder:

```json
{
  "method": "PUT",
  "path": "/envs/{env}/secrets/API_TOKEN",
  "body": {"value": "replace-me"}
}
```

Secret values are write-only: later list calls return metadata and a masked preview, not plaintext. New API keys are the exception—their plaintext is returned once by the create operation.

### Useful prompts

> Create a development resource named `articles` with required title, optional body, and integer views. Enable public list, configure full-text search on title and body, preview the schema changes, then migrate it.

> Add Ada Lovelace and Grace Hopper to articles, then find Ada with `list_records` using q=ada.

> Validate this flow without saving it. If it is valid, create it and run it with this input. Show the trace if it fails.

> Show service health and recent errors for development. Do not change production.

The table workflow is **define → preview/migrate → use records**. `create_resource` validates the definition but does not implicitly drop or retype columns. `migrate_resource` applies safe additions; use `get_schema_changes` to inspect drift.

`list_records` supports `page`, `per_page` (maximum 200), `sort`, `filters`, and full-text `q`. Search requires `operations.list.search.fields` in the resource definition. The management records endpoint uses the same search behavior as the generated REST API, including name columns.

`import_records` accepts up to 2,000 rows and supports insert/upsert, dry-run validation, and optional events. `run_sql` is read-only unless `allow_write: true` is explicit; read results cap at 5,000 rows. Prefer record tools for writes so normal events and realtime side effects fire.

## 5. Verify and troubleshoot

A direct protocol check (replace the URL and key):

```sh
curl 'https://backend.example.com/mcp/v1' \
  -H 'apikey: pb_sk_...' \
  -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

Then list tools by posting:

```json
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
```

- **401/403:** use a valid, unexpired **secret** key; publishable keys cannot manage the backend. Check route/IP restrictions and environment ownership.
- **404:** use `/mcp/v1`, confirm the rebuilt container is running, and check `PAWABASE_MCP_ENABLED=true`.
- **405 on GET:** expected; this stateless server intentionally has no SSE stream. Configure the client for Streamable HTTP POST.
- **400 protocol version:** use one of the three versions listed above and a current MCP client.
- **403 Origin:** browser origins must match the request host, `PAWABASE_PUBLIC_URL`, or `PAWABASE_PUBLIC_GATEWAY_URL`. Hosted server-to-server clients normally send no Origin.
- **`isError: true`:** the management API refused the tool. The text contains its status and validation/permission reason; this is not an MCP transport failure.
- **Changes are not visible:** confirm the client and Studio are using the same environment, and run `migrate_resource` after creating or changing a resource definition.

The transport details follow the [MCP Streamable HTTP specification](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports).
