# Addresses

`A` = `Admin` (secret key or Studio), `K` = any key, `U` = key and someone signed in, `O` = open. Lists take `page`, `per_page` and answer `{data, page, per_page, total}`.
What apps use follows the TypeScript client exactly (`~/sillo.build/_split/js/src`); below is that in short, and all of `manage`.

## Project (`pawabase`, `tablo`)
- O `GET /status` → `{status, version}`; O `GET /healthz`
- A `GET /control/v1/overview` → `{version, database: {bytes, connections, tables}, users, functions, files: {count, bytes}, jobs: {waiting, running, failed_today}, requests: [{minute, count, errors, ms}] (last 60)}`
- A `GET /control/v1/logs?level&service&status&method&q&since&before&limit` → `{data: [{id, at, method, path, status, ms, ip, actor, error, service}], next}`
- A `GET /control/v1/keys`, `POST {name, kind}` → `{id, name, kind, key}` once, `DELETE /control/v1/keys/{id}`; A `GET /control/v1/audit?action&actor&page`
- A `GET /control/v1/settings`, `PATCH`; A `GET /control/v1/events?type&page` (what happened)

## Tablo `/rest/v1`
- K `GET|POST /rest/v1/{table}`, `GET|PATCH|DELETE /rest/v1/{table}/{id}`; `filter[f]=op.value`, `sort=-a,b`, `select`, `expand`, `q`, `page`, `per_page`, `count`, `cursor`; A or K `POST /rest/v1/{table}` with a list writes all or none
- K `POST /rest/v1/batch` `[{method, table, id?, data?}]` all or none
- A `GET /rest/v1/manage/tables` (every table, columns, links, rows, bytes, exposed, settings), `POST {name, columns: [{name, type, nullable, default, unique, references: {table, column, on_delete}}], settings}`, `GET|PATCH|DELETE .../tables/{name}` (PATCH `{rename?, settings?, exposed?}`),
  `POST .../tables/{name}/columns`, `PATCH|DELETE .../columns/{column}`, `GET|POST .../tables/{name}/indexes`, `DELETE .../indexes/{index}`
- A `GET|POST /rest/v1/manage/policies` `{name, condition, description}`, `PATCH|DELETE .../policies/{name}` (`used_by` in the answer; one in use cannot be deleted), `POST .../policies/try` `{policy, table?, record?, caller}` → `{allowed, sql?, params?}`
- A `POST /rest/v1/manage/sql` `{sql, write?: bool}` → `{columns, rows, count, ms}`; `GET|POST|DELETE .../sql/saved`
- A `GET /rest/v1/manage/openapi`, `GET /rest/v1/manage/types` (TypeScript)

## Auth `/auth/v1`
- As `auth.ts` (signup, token, user, sessions, recover, verify, magic-link, email-code, mfa, passkeys, identities, orgs, settings, authorize/{provider}, callback/{provider}, token-keys/jwks)
- O `POST /auth/v1/studio/token` `{email, password}` → `{access_token, expires_in, admin}`; A `POST .../studio/refresh`; O `GET /auth/v1/studio/state` → `{ready: bool}`; O `POST .../studio/first` `{code, email, password}` (the code is printed in the server's log, once, when there is no admin); A `GET|POST|DELETE .../manage/admins`
- A `GET /auth/v1/manage/users?q&role&provider&blocked&page`, `POST`, `GET|PATCH|DELETE .../users/{id}` (`{email, password, name, roles, app_metadata, user_metadata, blocked, email_verified}`), `POST .../users/{id}/sign-out`, `GET .../users/{id}/sessions`
- A `GET|POST /auth/v1/manage/roles`, `PATCH|DELETE .../roles/{key}` `{key, name, permissions}`; A `GET|PATCH /auth/v1/manage/settings` (signup, methods, password policy, token and session lengths, verification, redirect addresses, hooks `{before_signup, before_token}`: names of functions)
- A `GET /auth/v1/manage/providers`, `PUT .../providers/{name}` `{client_id, client_secret, enabled, scopes}`; A `GET /auth/v1/manage/history?user&kind&success&page`; A `GET|PUT .../manage/templates/{name}`; A `POST .../manage/email/test`
- A `GET /auth/v1/manage/orgs`, `GET|PATCH|DELETE .../orgs/{id}`

## Functions `/functions/v1`, `/webhooks/v1`
- O any method `/functions/v1/{name}` and `/functions/v1/{name}/...` (the function's `access`: `public`, `key`, `signed_in`, or roles)
- A `GET|POST /functions/v1/manage/functions` `{name, source, access, admin, sql, timeout, description}`, `GET|PATCH|DELETE .../functions/{name}`, `GET .../{name}/versions`, `POST .../{name}/versions/{version}/restore`, `POST .../functions/check` `{source}` → `{ok, errors, packages, size}`, `POST .../{name}/try` `{method, path, headers, body, as_user?}` → `{status, headers, body, logs, ms}`
- A `GET|POST .../{name}/triggers` `{kind: "event", event}` or `{kind: "schedule", cron|every, timezone}`, `PATCH|DELETE .../triggers/{id}`, `POST .../triggers/{id}/run`; A `GET .../manage/schedules` (all, with `next_at`, `last_run`)
- A `GET|PUT|DELETE .../manage/values` (names only come back)
- A `GET .../manage/runs?function&state&started_by&since&page` (calls and jobs, newest first), `GET .../runs/{id}` (payload, result, logs, error, attempts), `POST .../runs/{id}/replay`, `POST .../runs/{id}/cancel`, `POST .../runs/replay-failed` `{function?, since?}`
- K `POST /functions/v1/{name}` with `x-pawabase-queue: 1` (or `?queue=1&delay=60&key=..`) queues it → 202 `{id}`; A `GET /functions/v1/manage/stats`
- O `POST /webhooks/v1/{name}` (from others); A `GET|POST /webhooks/v1/manage/incoming` `{name, kind: none|standard|stripe|github|paystack|shopify|slack, secret, function?}`, `PATCH|DELETE .../{name}`, `GET .../manage/received?source&page`, `POST .../received/{id}/replay`
- A `GET|POST /webhooks/v1/manage/outgoing` `{url, events: ["orders.*"], description, enabled}` (secret shown once), `GET|PATCH|DELETE .../{id}`, `POST .../{id}/test`, `POST .../{id}/rotate`, `GET .../manage/deliveries?endpoint&state&page`, `GET|POST .../deliveries/{id}` / `/replay`

## Realtime `/realtime/v1`
- K WebSocket `/realtime/v1/socket` and `GET /realtime/v1/sse` as `realtime.ts`; `POST /realtime/v1/publish`, `GET /realtime/v1/channels/{channel}/history|presence`
- A `GET /realtime/v1/manage/channels` (rules: `{pattern, subscribe, publish, presence, history}`), `PUT|DELETE .../channels/{pattern}`, `GET .../manage/stats` (`connections, channels, messages`)

## Files `/storage/v1`
- As `files.ts`; A `GET|POST /storage/v1/manage/buckets` `{name, public, policies: {read, write, delete, list}, max_size, types}`, `PATCH|DELETE .../buckets/{name}`, `GET .../buckets/{name}/objects?prefix&page`, `GET .../manage/stats`
