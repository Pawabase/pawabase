# Addresses

`A` = `Admin` (secret key or Studio), `K` = any key, `U` = key and someone signed in, `O` = open. Lists take `page`, `per_page` and answer `{data, page, per_page, total}`.
What apps use follows the TypeScript client exactly (`~/sillo.build/_split/js/src`); below is that in short, and all of `manage`.

## Project (`control`, `tables`)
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
- Terms, questions, tokens: `signup` takes `accepted_terms`, and whoever came in another way has `terms_due: true` in their profile until U `POST /auth/v1/user/terms`; `POST /auth/v1/token-profiles/issue`; A `POST .../manage/token-profiles/preview`
- Devices: U `GET /auth/v1/user/devices`, `DELETE .../user/devices/{id}`; A `GET .../manage/devices`, `GET .../manage/users/{id}/devices`, `DELETE .../users/{id}/devices/{device}`; `token` takes `remember_device`
- Personal keys (`pbu_`): U `GET|POST /auth/v1/user/api-keys`, `DELETE .../api-keys/{id}`; A `GET .../manage/api-keys`, `DELETE .../manage/api-keys/{id}`, `GET .../manage/users/{id}/api-keys`
- Machines (`pbm_`): A `GET|POST /auth/v1/manage/machines`, `GET|PATCH|DELETE .../machines/{id}`, `POST .../machines/{id}/keys`, `DELETE .../machines/{id}/keys/{key}`; `token` takes `client_credentials`
- One person's data: A `POST /auth/v1/manage/users/{id}/export|erase` (`erase` takes `{confirm: their address}`), `GET .../manage/data-requests`
- Bot protection: O `GET /auth/v1/captcha/widget.js`; K `POST /auth/v1/captcha/challenge|redeem`; A `POST .../captcha/siteverify`; answers go in `x-captcha-token`, and what spares the next one in `x-captcha-clearance`; A `GET .../manage/captcha?hours`, `GET .../manage/captcha/keys`, `DELETE .../manage/captcha/blocks/{address}`
- Email domains: U `GET|POST /auth/v1/orgs/{slug}/domains` `{domain, join: off|suggest|join, role}` → `{id, domain, verified, verified_at, join, role, dns_record: {type, name, value}}`, `PATCH|DELETE .../domains/{domain}`, `POST .../domains/{domain}/verify` (permission `org:domains.manage`); U `GET /auth/v1/joinable-orgs`, `POST .../joinable-orgs/{slug}/join`; A the same under `.../manage/orgs/{id}/domains`, where `verified` can be said
- Enterprise sign-in (OpenID Connect): K `POST /auth/v1/sso/lookup` `{email | organization}` → `{connection, type, organization, required, url}` or 404 `no_sso`; where it is the only way in, everything else answers 403 `sso_required` with `details.connection`; A `GET|POST /auth/v1/manage/sso-connections` `{name, organization, settings: {issuer, client_id, client_secret, scopes}, enabled, required, trust_email, default_role, groups_attribute, role_mapping}`, `GET|PATCH|DELETE .../{name}`, `POST .../{name}/test`

## Functions `/functions/v1`, `/webhooks/v1`
- O any method `/functions/v1/{name}` and `/functions/v1/{name}/...` (the function's `access`: `public`, `key`, `signed_in`, or roles)
- A `GET|POST /functions/v1/manage/functions` `{name, source, files, access, admin, sql, timeout, description}`, `GET|PATCH|DELETE .../functions/{name}`, `GET .../{name}/versions`, `POST .../{name}/versions/{version}/restore`, `POST .../functions/check` `{source, files}` → `{ok, errors, packages, size}`, `POST .../{name}/try` `{method, path, headers, body, as_user?}` → `{status, headers, body, logs, ms}`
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

## Mail `/mail/v1`
- `POST /mail/v1/send` sends an email; `POST /mail/v1/hooks/sendly` and `.../sendly/own` hear from Sendly what became of one
- A `GET /mail/v1/manage/mail/config`, `GET|PUT|DELETE .../mail/provider`, `POST .../mail/connection` (tries the provider), `POST .../mail/test`, `POST .../mail/send`
- A `GET .../mail/log`, `GET .../mail/log/{id}`, `POST .../mail/log/{id}/retry|cancel`, `GET .../mail/insights`
- A `GET|POST .../mail-templates`, `GET|PUT|DELETE .../mail-templates/{name}`, `POST .../{name}/publish|rename`, `GET .../{name}/versions`, `GET .../versions/{number}`,
  `POST .../versions/{number}/restore`; `POST .../mail/render` (a preview), `GET|PUT .../mail/kit` (colours and logo), `GET .../mail/templates/usage`

## What Studio reads and sends, beyond the above
Names that are not spelled out above, as `studio/src/api` uses them.
- Project: a key in the list is `{id, name, kind, shown, created_at, created_by}`; settings are `{name, allowed_origins, public_url}` (`public_url` is read only, no origins means any website); a log line also has `request` and `agent`, `level` is `warning` or `error`, `status` also takes `4xx`; the audit is `{id, at, actor, action, target, details, ip}` and `action` also takes the first part (`table`, `policy`, `function`)
- Tablo: `PATCH .../columns/{column}` `{rename | name, type, nullable, default, unique, references, comment}`; an index is `{name, columns, unique, primary, kind, bytes, used}`, made with `{columns, unique}`; SQL answers `columns: [{name, type}]` and `more` when rows were left out; saved queries `POST .../sql/saved` `{id?, name, sql}`, `DELETE .../sql/saved/{id}`; the `caller` of a try is `{authenticated, user_id, email, roles, permissions, org_id, org_role}`; the name of a policy does not change
- Studio's own people: `POST .../manage/admins` `{email, password, name?}`, `PATCH|DELETE .../admins/{id}`; `studio/first` answers like `studio/token`; A `POST /auth/v1/studio/logout`
- A user also has `identities: [{id, provider, email, last_sign_in_at}]`, `has_password`, `mfa_enabled`; `DELETE .../users/{id}/mfa` takes the second step away; an organisation has `members` (how many) and, on its own, `people: [{user_id, email, name, role, joined_at}]`
- Auth settings: `signup_enabled`, `email_verification_required` (null: when email can be sent), `methods: {password, magic_link, email_code, anonymous, passkeys}`, `password_policy: {min_length, upper, lower, digit, symbol}`, `access_token_seconds`, `session_days`, `site_url`, `redirect_urls`, `mfa: {enabled, email, required}`, `hooks`; read only: `email_ready`
- Providers: `{name, enabled, configured, client_id, has_secret, scopes, callback_url}`, with `tenant` (Microsoft), `team_id` and `key_id` (Apple), `issuer` (any other); `DELETE .../providers/{name}`
- Emails: `GET .../manage/templates`; one is `{name, subject, text, html, changed, variables}`; `PUT` takes `{subject, text, html}`; `DELETE .../templates/{name}` brings the original back; `POST .../manage/email/test` `{to}`
- Functions: `try` also takes `source` and `files` (code not deployed yet) and answers `error`; an error of a check is `{message, file?, line?, column?}`, where no `file` means `source`; `files` is `{path: code}` beside `source` (see below), and a `PATCH` that sends it replaces them all, one that does not keeps them; a version is `{version, created_at, created_by, size, live}`; a trigger is `{id, function, kind, event, cron, every, timezone, enabled, next_at, last_run: {id, state, at}}`; `PUT .../manage/values` `{NAME: value}`, `DELETE .../values/{name}`; stats are `{waiting, running, done_today, failed_today}`; `replay-failed` answers `{count}`
- A run is `{id, kind: call|job|mail|webhook, target, state, started_by, attempts, max_attempts, duration_ms, error, created_at, due_at, started_at, finished_at}`; a call keeps no payload and cannot run again
- Webhooks: a delivery on its own has `payload`, `response` and `tries`; `rotate` answers `{secret, old_until}`; `GET /webhooks/v1/manage/received/{id}` has the `headers` and `body` the list leaves out
- Realtime: a rule also has `keep` (messages), `keep_seconds` and `description`; `presence` and `history` may be null (whoever may subscribe) or false (nobody); changes to a table come on the channel `resource:{table}`
- Files: `GET /storage/v1/list/{bucket}?prefix&cursor&limit` → `{files: [{key, size, content_type, modified}], prefixes, cursor}`; `POST /storage/v1/sign/{bucket}/{key}` `{method, expires_in}` → `{url, expires_at}`; a bucket in the list has `files` and `bytes`
