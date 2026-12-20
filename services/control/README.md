# Control

Control is the central API of a Pawabase instance. It is the dashboard's door, and it holds what the other services leave behind: requests, mail, secrets, docs, and the shape of an environment as a whole.

Port **31748**.

## What it does

**Observe.** Request logs, traces, metrics, alarms, issues, audit, activity, analytics, dashboards, status pages, incidents, the advisor, plan usage, and an MCP server for AI clients.

**Delivery.** Send mail, mail templates, environment secrets, custom domains, and integrations such as Bachs payments.

**Control.** Studio, previews, promote, API versions, Pawabase as code (`.pwa`), published API docs, and imports from Supabase or Appwrite.

Apps and operators use `/ops/v1`, `/mail/v1`, `/env/v1/secrets`, `/docs/v1`, `/studio`, `/mcp/v1`, `/dashboards/v1` and `/status`. Studio's environment pages live under `/platform/v1`.

## Run

```bash
uv run uvicorn control.app:app --port 31748
```

## Test

```bash
uv run pytest
```
