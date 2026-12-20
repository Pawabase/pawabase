# Contracts between the services

A service owns its routes, its database and its Redis keys. Others reach a capability through HTTP only when that service owns it.
Rows, definitions and vector search live in Postgres: flowrun, ai, realtime and control read and write them there. Redis carries events,
revocations and realtime fan-out. Tablo is the data API for applications. Change this file in the same edit as the code; if you need
something from another service that is not here, add it under **Asked for** at the bottom.

## Every request

- `apikey: pb_pk_…|pb_sk_…`, optionally `Authorization: Bearer <token>`. `gatekit` resolves both. Never read another header for identity.
- A service calling another uses its own secret key (`<SVC>_SERVICE_KEY`). To act for a person it forwards
  their `Authorization` header too. A secret key bypasses policies, so decide yourself whether the person may.
- There is no environment anywhere: no `{env}` in a path, no `env` field, no `x-environment` header. One instance is one project; an environment is a separate deployment chosen at the edge (pawabase_gateway).
- Every service keeps its management API under its own prefix (table below); the handler starts with `manage(ctx)`. Installation-wide idhub routes stay at `/platform/v1/{keys,key-scopes,policies,settings}`.
- No table has an `env` column. Table names stay (`pb_*`), rows live in the one schema `pb`.

## Who owns which routes

| Service | Prefixes | Management |
| --- | --- | --- |
| idhub 38471 | `/auth/v1` `/admin/v1` `/access/v1` `/internal/v1/keys` `/internal/v1/tokens` | `/admin/v1/…` and `/auth/v1/manage/…`; `/platform/v1/{keys,policies,settings,key-scopes}` |
| tablo 29653 | `/rest/v1` (and `/rest/vN`) `/schemas/v1` | `/rest/v1/manage/` + `schemas` `transformers` `resources/*` `schema/*` `database/*` `types` `openapi` (the data API's own document) |
| storage_api 35219 | `/storage/v1` | `/storage/v1/manage/buckets/*` |
| realtime 41827 | `/realtime/v1` `/internal/v1/publish` `/internal/v1/realtime` `/push/v1` if the old server had it | `/realtime/v1/manage/` + `realtime-channels`, push |
| flowrun 46093 | `/flows/v1` `/hooks/v1` and the custom routes | `/flows/v1/manage/` + `routes` `flows` `flow-runs` `subscriptions` `webhooks` `webhook-deliveries` `inbound-hooks` `inbound-calls` `schedules` `events` `events-graph` `jobs` `failed-jobs` `queues` `retry-policies` `blocks` `flows/validate` `workers` |
| ai 52861 | `/ai/v1`, `/agents`, `/agent-runs`, `/knowledge` (old prefixes) | `/ai/v1/manage/` + `ai/*` `agents` `agent-tools` `agent-runs` `connections` `knowledge-bases` `builder/*` |
| control 31748, observe | `/ops/v1` `/mcp/v1` `/dashboards/v1` `/status` `/v1/status` `/health` | `/ops/v1/manage/` + `requests` `observability/*` `metrics` `metric-*` `logs` `alarms` `alarm-events` `issues` `issue-settings` `audit` `mcp/activity` `overview` `advisor` `analytics` `configuration` `service-health` `plan-usage` `status-page` `incidents` `dashboards` `cache/*` `capacity` |
| control, delivery | `/mail/v1` `/env/v1/secrets/{name}/value`, `/hooks/v1/{sendly,sendly/own,bachs}` | `/mail/v1/manage/` + `mail/*` `mail-templates` `secrets` `integrations/*` `domains` |
| control, control | `/docs/v1` `/studio` | `/studio/v1/manage/` + `code/*` `imports` `api-docs/*` `runtime` `usage`; Studio bridge `/studio/api/{platform,auth,realtime,telemetry,gateway,object,avatar,document,explorer,project}` |
| backups 27364 | `/agent` `/healthz` | `/agent/manage/` + `backup` `restore` `snapshots` `backup-schedule` `database-backups` |

Where an old handler mixed two owners, the owner of the path serves it and calls the other.

## Calls between services

| To | Call | Answer |
| --- | --- | --- |
| idhub | `POST /internal/v1/keys/resolve {"key"}`, `POST /internal/v1/tokens/exchange {"token", "ip"}`, `GET /access/v1/policies`, `/.well-known/jwks.json` | used by `gatekit`; don't call them yourself |
| idhub | `GET|PATCH /platform/v1/settings` | `{project_name, settings, auth}`: the instance's own settings (one row) |
| idhub | `GET /admin/v1/users/{id}` and the rest of `/admin/v1` (also `/auth/v1/manage/…`) | people |
| tablo | `/rest/v1/{resource}[/{id}]` | the data API applications call. Other services read and write the same tables in Postgres |
| Postgres | tablo's database, schema `pb` | definitions in `pb_resources` / `pb_schemas`; rows, SQL and pgvector search |
| storage_api | `POST /storage/v1/admin/buckets/ensure {name, public, write_policy, update_policy, delete_policy, accepts, max_bytes, cache_max_age}` | makes the bucket if missing |
| storage_api | `PUT|GET|DELETE /storage/v1/object/{bucket}/{key}` | `PUT` answers `{"url", …}`; public files are at `/storage/v1/object/public/{bucket}/{key}` as well as the old URL |
| realtime | `POST /internal/v1/publish {"channel", "event", "payload"}` | publish past the rules |
| flowrun | `POST /flows/v1/{name}` with a secret key; `POST /internal/v1/jobs {"kind", "payload", "run_at"?, "dedupe_key"?, "callback"}` | a durable job: flowrun POSTs `{"kind", "payload", "attempt"}` to `callback` (a URL on the instance) until it answers 2xx |
| ai | `POST /ai/v1/chat/completions`, `/ai/v1/embeddings` | OpenAI's shapes |
| ai | `POST /agents/{name}/runs` (the old body) | a run; used by flows' agent block |
| control | `POST /mail/v1/send {to: str|list, subject?, text?, html?, template?, data?, source?, attachments?}` | `201 {"id", "status"}`, queued |
| control | `GET /mail/v1/templates/{name}` | `{"name", "status", "subject", "html", "text"}` or 404 |
| control | `GET /env/v1/secrets/{name}/value` | `{"value"}`; resolving `secret://NAME` |
| control | `GET /ops/v1/requests?user=&limit=&since=&before=` | `{"total", "data"}` |
| control | `POST /ops/v1/privacy/erase {user_id, email}` | `{"requests", "emails"}` (the mail log is delivery's, so observe calls delivery's function) |

## Redis

| Key | Written by | What |
| --- | --- | --- |
| stream `pawabase:events` | everyone, `EventBus.emit` | CloudEvents with `actor` and no `env` field. Read with `gatekit.consume` under your own group; handlers are idempotent on `event["id"]` |
| stream `pawabase:requests` | `gatekit.wire` | one record per request; control reads it |
| set `pawabase:revoked_keys`, `pawabase:policy_version` | idhub | revoked key ids; a bump of the policy version drops cached engines |
| `<service>:*` | that service | its own business |

Event types keep their old names. A record's change is `<resource>.created|updated|deleted` with data
`{"resource", "change", "record", …}`: tablo emits it when the definition has `events` or `realtime` on, with `"events"` and
`"realtime"` booleans in the data so flowrun (flows, subscriptions, webhooks: only `events`) and realtime (channel `resource:<name>`: only
`realtime`) each know whether it is for them. Other names: `user.*`, `organization.*`, `file.*`
(the old storage names), `flow.*`, `<kind>.created|updated|deleted` for definitions. `audit.recorded` comes from `EventBus.audit`; every
management change calls it.

## Asked for

(what a service needs from another that does not exist yet: who asks, what, why)
- control (control) asks tablo: `POST /internal/v1/schema/plan {"resources": [definition…]}` -> `{"data": [{"resource", "changes": […]}], "problems": [text]}`: what definitions not stored there need of the tables. Used by `.pwa` deploys.
- control (control) asks tablo: `POST /internal/v1/schema/apply {"resource": definition, "changes": [ids], "origin", "actor"}` -> `{"migration": {"id", "number"} | null}`, 422 when refused. Same use.
- control (control) asks flowrun: `GET /internal/v1/hook-secrets` (secret key) -> `{"webhooks": {name: secret}, "inbound_hooks": {slug: secret}}`, so a backup keeps signing secrets.
- backups asks tablo: a call with the header `x-pawabase-origin: restore` (secret key only) puts a backup back: `resources` accepts `id_type: integer` and the knowledge tables, `GET …/resources` lists those too, and `POST …/resources/{name}/import` (`mode: upsert`) writes each row exactly as given (ids, nulls, timestamps; no validation, defaults or events). Without it nulls come back as defaults.
- backups asks flowrun: the same header on `webhooks`/`inbound-hooks` bodies with `secret` keeps that secret; and `GET /internal/v1/hook-secrets` as control asks for it, for backups.
- backups asks control (control): `GET /internal/v1/code-files` -> `{"data": [{"name", "description", "source"}]}` and `PUT` with the same body plus `"replace": bool`, so backups hold the stored .pwa files.
- backups asks control (observe), numbers for the agent's metrics: `GET /internal/v1/metrics/requests?minutes=` -> `{"requests", "server_errors", "client_errors", "error_rate", "avg_ms", "top_failing_routes": […], "recent": […]}` (flat, one project); `GET /internal/v1/metrics/usage` -> this month's `{"requests", "bandwidth_bytes", "users", "flow_runs", "emails", "realtime_messages", "file_bytes", "builder_extra"}`; `GET /internal/v1/traces/failures|top|{ref}` (404 unknown).
- backups asks flowrun: `GET /internal/v1/metrics/jobs?minutes=` -> `{"jobs", "failed_jobs_stored", "flows", "webhooks", "workers"}` as the old agent's `/metrics/jobs`.
- backups tells everyone: after a database restore it emits `database.restored` (data `{"backup_id"}`): drop every cached definition, setting and key.
- flowrun asks tablo: `POST /internal/v1/transaction {"operations": [{"op": "create|update|delete|increment", "resource", "id", "data"}], "actor"}` -> `{"results": [...]}`, so a flow's transaction and increment blocks write atomically.
- control (observe) asks storage_api: `GET /internal/v1/storage/usage` (secret key) -> `{"driver", "bytes", "truncated"}`, so capacity can report the project's stored bytes.
- realtime reads rows through `packages/rows` with no `env` argument and one schema.
- realtime tells callers of `POST /internal/v1/publish`: body is `{"channel", "event", "payload"}` with no `env`. Management is `/realtime/v1/manage/realtime-channels`. Inspection is `/internal/v1/realtime/…` with no `{env}` in the path.
