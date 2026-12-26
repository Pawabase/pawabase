---
name: instance-overview
description: What one Pawabase instance is made of, ports, database schemas and the rules every app follows. Read first.
---

# Instance overview

One instance = one project = one environment. No `{env}` in any path. Nothing is shared between instances.

## Apps (`apps/`)

| App | Port | Job |
| --- | --- | --- |
| idhub | 38471 | sign-in, tokens, API keys, policy store |
| tablo | 29653 | REST API for every table, schema plans |
| storage_api | 35219 | buckets, rules, links; files local or S3 |
| realtime | 41827 | record changes, channels, presence |
| flowrun | 46093 | flows and custom routes. Optional, and off in new projects (`PAWABASE_OFF=flowrun`): nothing may need it |
| functions | 37619 | your own JavaScript and TypeScript, sandboxed, with events, schedules, retries and webhooks. Optional; keeps its data in one SQLite file |
| mail | 33917 | `/mail/v1`: sending, templates, the mail log. Optional: nothing may need it |
| control | 31748 | `/ops/v1`, secrets, domains, integrations, `/studio/v1`, `/status`, AI gateway, MCP |
| logs | 44219 | logs and metrics, reads Postgres and PgBouncer |
| gateway | 80/443 | Traefik plus a Go plugin: key check, CORS, rate limit |
| studio | 43519 | dashboard (TanStack Start) |

Up to 4 CPUs the all-in-one image runs the nine Python services together (`apps/together`), one process per CPU, each service on its own port and in
its own context. So a service must not keep per-service state in `gatekit` or a library's module globals: key it by `gatekit.together.current_service()`.
Module globals inside the service's own package are fine. A service's new dependency also goes in `apps/together/pyproject.toml`; a test checks it.

Infrastructure: `db` Postgres 16 + pgvector on 24583, `pgbouncer` 6432, `cache` Redis 22917. `packages/gatekit` is the only shared code.

## Database

One database `pawabase` with schemas `public` (users' tables), `meta`, `idhub`, `storage`, `flows`, `control`, `mail`, `realtime`, `logs`, and one
role per app. Apps reach it through PgBouncer in transaction mode. Two exceptions go straight to `db`: tablo's LISTEN/NOTIFY schema watcher
and the logs leader lock.

## Rules

- Apps never import each other. Contracts: the contracts doc (outside the repo: `sillo.build/pawabase-instance-docs/CONTRACTS.md`) (HTTP, JWTs, events on the Redis stream `pawabase:events`).
- Postgres only. Do not read from another app over HTTP when the database can be read directly.
- Never store account-wide S3 keys on an instance.
- Imports at module level. No back-compat shims: this is built from scratch.
- Secrets live in `.env` (written by `bin/setup.py`); never print or commit them.
