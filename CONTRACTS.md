# Contracts between the services

A service owns its routes, its database and its Redis keys. Others reach a capability through HTTP only when that service owns it.
Rows, definitions and vector search live in Postgres: hustl, mindr, pingr and nesto read and write them there. Redis carries events,
revocations and realtime fan-out. Tablo is the data API for applications. Change this file in the same edit as the code; if you need
something from another service that is not here, add it under **Asked for** at the bottom.

## Every request

- `apikey: pb_pk_…|pb_sk_…`, `x-environment: <env>` (none: the default), optionally `Authorization: Bearer <token>`. `gatekit` resolves
  all three. Never read another header for identity.
- A service calling another uses its own secret key (`<SVC>_SERVICE_KEY`) and names the environment. To act for a person it forwards
  their `Authorization` header too. A secret key bypasses policies, so decide yourself whether the person may.
- Old paths, methods, bodies, status codes and error shapes stay as they were in `pawabase_server`.
- `/platform/v1/envs/{env}/…` is management: the handler starts with `manage(ctx, env)`.
- The old `environment` foreign key is an `env` column holding the environment's name. Table names stay (`pb_*`).

## Who owns which routes

| Service | Prefixes | Under `/platform/v1/envs/{env}/` |
| --- | --- | --- |
| kessi 38471 | `/auth/v1` `/admin/v1` `/access/v1` `/internal/v1/keys` `/internal/v1/tokens` | (the registry itself: `/platform/v1/envs`, `/envs/{env}`), `keys` `policies` `auth/*`; `/platform/v1/key-scopes` |
| tablo 29653 | `/rest/v1` (and `/rest/vN`) `/schemas/v1` | `schemas` `transformers` `resources/*` `schema/*` `database/*` `types` `openapi` (the data API's own document) |
| binx 35219 | `/storage/v1` | `buckets/*` |
| pingr 41827 | `/realtime/v1` `/internal/v1/publish` `/internal/v1/realtime` `/push/v1` if the old server had it | `realtime-channels` (the old path), push |
| hustl 46093 | `/flows/v1` `/hooks/v1` and the custom routes | `routes` `flows` `flow-runs` `subscriptions` `webhooks` `webhook-deliveries` `inbound-hooks` `inbound-calls` `schedules` `events` `events-graph` `jobs` `failed-jobs` `queues`; `/platform/v1/{retry-policies,blocks,flows/validate,workers}` |
| mindr 52861 | `/ai/v1`, `/agents`, `/agent-runs`, `/knowledge` (old prefixes) | `ai/*` `agents` `agent-tools` `agent-runs` `connections` `knowledge-bases` `builder/*` (old paths) |
| nesto 31748, observe | `/ops/v1` `/mcp/v1` `/dashboards/v1` `/status` `/v1/status` `/health` | `requests` `observability/*` `metrics` `metric-*` `logs` `alarms` `alarm-events` `issues` `issue-settings` `audit` `mcp/activity` `overview` `advisor` `analytics` `configuration` `service-health` `plan-usage` `status-page` `incidents` `dashboards` `cache/*`; `/platform/v1/{audit,capacity,overview,cache}` |
| nesto, delivery | `/mail/v1` `/env/v1/secrets`, `/hooks/v1/sendly` served as `/mail/v1/hooks/sendly` | `mail/*` `mail-templates` `secrets` `integrations/*` `domains`; `/platform/v1/integrations` |
| nesto, control | `/docs/v1` `/studio` | `previews` `promote` `versions` `code/*` `imports` `api-docs/*`; `/platform/v1/{runtime,usage,code/*}` |
| tendo 27364 | `/agent` `/healthz` | `backup` `restore` `snapshots` `backup-schedule` `database/backups` (old db-backups path) |

Where an old handler mixed two owners, the owner of the path serves it and calls the other.

## Calls between services

| To | Call | Answer |
| --- | --- | --- |
| kessi | `POST /internal/v1/keys/resolve`, `POST /internal/v1/tokens/exchange`, `GET /access/v1/policies?env=`, `/.well-known/jwks.json` | used by `gatekit`; don't call them yourself |
| kessi | `GET /platform/v1/envs`, `GET|PATCH /platform/v1/envs/{env}` | the registry: `{name, is_default, project_name, settings, auth}` |
| kessi | `GET /admin/v1/envs/{env}/users/{id}` and the rest of `/admin/v1` | people |
| tablo | `/rest/v1/{resource}[/{id}]` | the data API applications call. Other services read and write the same tables in Postgres |
| Postgres | tablo's database, schema `pb_<hash of env>` | definitions in `pb_resources` / `pb_schemas`; rows, SQL and pgvector search |
| binx | `POST /storage/v1/admin/buckets/ensure {name, public, write_policy, update_policy, delete_policy, accepts, max_bytes, cache_max_age}` | makes the bucket if missing |
| binx | `PUT|GET|DELETE /storage/v1/object/{bucket}/{key}` | `PUT` answers `{"url", …}`; public files are at `/storage/v1/object/public/{env}/{bucket}/{key}` as well as the old URL |
| pingr | `POST /internal/v1/publish {"env", "channel", "event", "payload"}` | publish past the rules |
| hustl | `POST /flows/v1/{name}` with a secret key; `POST /internal/v1/jobs {"env", "kind", "payload", "run_at"?, "dedupe_key"?, "callback"}` | a durable job: hustl POSTs `{"kind", "payload", "attempt"}` to `callback` (a URL on the instance) until it answers 2xx |
| mindr | `POST /ai/v1/chat/completions`, `/ai/v1/embeddings` | OpenAI's shapes |
| mindr | `POST /agents/{name}/runs` (the old body) | a run; used by flows' agent block |
| nesto | `POST /mail/v1/send {env?, to: str|list, subject?, text?, html?, template?, data?, source?, attachments?}` | `201 {"id", "status"}`, queued |
| nesto | `GET /mail/v1/templates/{name}` | `{"name", "status", "subject", "html", "text"}` or 404 |
| nesto | `GET /env/v1/secrets/{name}/value` | `{"value"}`; resolving `secret://NAME` |
| nesto | `GET /ops/v1/requests?user=&limit=&since=&before=` | `{"total", "data"}` |
| nesto | `POST /ops/v1/privacy/erase {user_id, email}` | `{"requests", "emails"}` (the mail log is delivery's, so observe calls delivery's function) |

## Redis

| Key | Written by | What |
| --- | --- | --- |
| stream `pawabase:events` | everyone, `EventBus.emit` | CloudEvents with `env` and `actor`. Read with `gatekit.consume` under your own group; handlers are idempotent on `event["id"]` |
| stream `pawabase:requests` | `gatekit.wire` | one record per request; nesto reads it |
| set `pawabase:revoked_keys`, `pawabase:policy_version`, hash `pawabase:environments` | kessi | `environments` maps name to `{"default", "settings"}` |
| `<service>:*` | that service | its own business |

Event types keep their old names. A record's change is `<resource>.created|updated|deleted` with data
`{"resource", "change", "record", …}`: tablo emits it when the definition has `events` or `realtime` on, with `"events"` and
`"realtime"` booleans in the data so hustl (flows, subscriptions, webhooks: only `events`) and pingr (channel `resource:<name>`: only
`realtime`) each know whether it is for them. Other names: `user.*`, `organization.*`, `environment.created|updated|deleted`, `file.*`
(the old storage names), `flow.*`, `<kind>.created|updated|deleted` for definitions. `audit.recorded` comes from `EventBus.audit`; every
management change calls it. On `environment.deleted` each service removes that environment's rows.

## Asked for

(what a service needs from another that does not exist yet: who asks, what, why)
- nesto (control) asks tablo: `POST /internal/v1/schema/plan {"env", "resources": [definition…]}` -> `{"data": [{"resource", "changes": [the change views of resources/{name}/schema]}], "problems": [text]}`: what definitions **not stored there** need of `env`'s tables (`detect_renames` off; `problems`: definitions that don't compile). For promote and versions.
- nesto (control) asks tablo: `POST /internal/v1/schema/apply {"env", "resource": definition, "changes": [ids], "origin", "actor"}` -> `{"migration": {"id", "number"} | null}`, 422 when refused. Same use.
- nesto (control) asks tablo and hustl: serve `/rest/vN` (N > 1) from `GET nesto /internal/v1/versions/{name}?env=` (secret key) -> `{"name", "status": "active"|"retired", "definitions": {"resources": […], "routes", "flows", "schemas", "policies", …}}`, 404 unknown; `retired` answers 410. Events `version.released|retired|restored` say when to drop a cached one.
- nesto (control) asks hustl: `GET /internal/v1/hook-secrets?env=` (secret key) -> `{"webhooks": {name: secret}, "inbound_hooks": {slug: secret}}`, so promoting or copying an environment keeps signing secrets.
- tendo asks tablo: a call with the header `x-pawabase-origin: restore` (secret key only) puts a backup back: `resources` accepts `id_type: integer` and the knowledge tables, `GET …/resources` lists those too, and `POST …/resources/{name}/import` (`mode: upsert`) writes each row exactly as given (ids, nulls, timestamps; no validation, defaults or events). Without it nulls come back as defaults.
- tendo asks hustl: the same header on `webhooks`/`inbound-hooks` bodies with `secret` keeps that secret; and `GET /internal/v1/hook-secrets?env=` as nesto asks for it, for backups.
- tendo asks nesto (control): `GET /internal/v1/code-files?env=` -> `{"data": [{"name", "description", "source"}]}` and `PUT` with the same body plus `"replace": bool`, so backups hold the stored .pwa files.
- tendo asks nesto (observe), installation-wide numbers for the agent's metrics: `GET /internal/v1/metrics/requests?minutes=&env=` -> `{"environments": {env: {"requests", "server_errors", "client_errors", "error_rate", "avg_ms"}}, "top_failing_routes": […], "recent": […]}`; `GET /internal/v1/metrics/usage` -> this month's `{"requests", "bandwidth_bytes", "users", "flow_runs", "emails", "realtime_messages", "file_bytes", "builder_extra"}`; `GET /internal/v1/traces/failures|top|{ref}` (the old `observability/traces.py` answers, 404 unknown).
- tendo asks hustl: `GET /internal/v1/metrics/jobs?minutes=` -> `{"jobs", "failed_jobs_stored", "flows", "webhooks", "workers"}` as the old agent's `/metrics/jobs`, plus `"failed_by_env": {env: n}`.
- tendo tells everyone: after a database restore it emits `database.restored` (data `{"environment", "backup_id"}`) for each environment: drop every cached definition, setting and key.
- hustl asks tablo: `POST /internal/v1/transaction {"env", "operations": [{"op": "create|update|delete|increment", "resource", "id", "data"}], "actor"}` -> `{"results": [...]}`, so a flow's transaction and increment blocks write atomically.
- nesto (observe) asks binx: `GET /internal/v1/storage/usage` (secret key, `x-environment`) -> `{"driver", "bytes", "truncated"}`, so capacity can report an environment's stored bytes.
