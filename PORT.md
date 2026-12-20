# Port map: pawabase_server → instance services

Every module of the old monolith (`pawabase/pawabase_server`, ~108k lines) and where it lives now.
A row is **done** only when its behaviour is ported and covered by the owning service's tests.

## Layout every service follows

```
services/<name>/
  <name>/
    app.py               # builds the SilloApp: config, database, routers, startup
    settings.py          # Config with the service's env prefix
    container.py         # the shared services object every feature receives (settings, signer, events, mail, limits…)
    platform/            # cross-cutting: ids, fields, events, errors, crypto, rate limits, outbound clients
    <domain>/<feature>/  # features grouped by domain (idhub: identity, security, federation, access, credentials, control)
      models.py          # tables the feature owns
      schemas.py         # request/response models
      service.py         # the logic, no HTTP
      routes.py          # the HTTP surface, thin
  tests/<feature>/test_*.py
```

Services never import each other. They talk through HTTP, Ed25519 tokens checked with idhub's JWKS, and the Redis stream
`pawabase:events`. The only shared code is vendored packages in `packages/`.
Who owns which route and how services call each other: `CONTRACTS.md`.

## Map

| Old module | Lines | New home | Status |
| --- | ---: | --- | --- |
| `identity/*`, `routes/identity/*`, `db/models/users.py`, `orgs.py` | 13.7k | **idhub** `identity/ security/ federation/ access/ credentials/ control/` | **done**: 174/174 old routes, 162 old tests ported + 11 new (173 pass), live-checked |
| `policies/*` | 1.0k | **idhub** stores roles/permissions; evaluation → `packages/vetto` + tablo | **done**: the old engine is `vetto.engine`, kept in idhub `access/policies`, checked through gatekit |
| `core/tokens.py`, `principal.py`, `ulid_auth.py` | | **idhub** `platform/tokens`; verify side copied per service | **done** |
| `data/*`, `db/models/definitions.py`, `schema_history.py` | 5.4k | **tablo** `definitions/ rest/ structure/ database/ capture/` | **done** |
| `compiler/*` (routes, OpenAPI scope, typegen) | 1.7k | **tablo** `rest/` | **done** |
| `infra/storage/*`, `routes/data/storage.py` | | **storage_api** | **done** |
| `realtime/*`, `routes/realtime/*` (ws, sse, internal), live queries | 2.7k | **realtime** | **done** |
| `automation/*`, `flows/*`, `routes/data/hooks.py`, `invoke.py` | 5.8k | **flowrun** | **done** |
| `ai/*`, `builder/*` (Pawa), AI/agent routes | 5.8k | **ai** | **done** |
| `connectors/*` (bring-your-own Postgres tunnel) | 0.6k | **tablo** `connectors/` | **done** |
| `observability/*` (traces, metrics, insights, advisor, alarms, geo, audit, status) | 4.4k | **control** observe | **done** |
| `issues/*` | 0.9k | **control** observe | **done** |
| `infra/mail.py`, `sendly*.py`, `outbound.py` | 3.0k | **control** delivery | **done** |
| `mcp/*` | 2.2k | **control** observe | **done** |
| `apidocs/*` (contracts, published docs) | 4.9k | **control** control | **done** |
| `integrations/*` (Bachs, Paystack billing/payments) | 2.9k | **control** delivery | **done** |
| `importer/*` (Supabase, Appwrite) | 4.7k | **control** control (calls idhub/tablo/storage_api) | **done** |
| `environments/*`, versions/promote, `pwa/*` | 5.0k | **control** control | **done** |
| `dashboards/*` | 0.2k | **control** observe | **done** |
| `studio_api/*` | 1.4k | **control** control | **done** |
| `agent/*` (runtime agent), `backup/*` | 5.1k | **backups** | **done** for one instance; multi-project/move/CLI n/a |
| `edge/*` (key resolve, key rules, scopes, client IP), request telemetry | 2.6k | `packages/gatekit`, used by every service | **done** for the instance; Cloud admission limits stay with pawabase_gateway |
| `core/*` (errors, retry, leases, redis, templating, ids…) | 5.3k | each service's `platform/` (copied, not shared) | **done** |
| `plane/*`, `projects/*`, `db/tenancy.py`, `platform_move.py` | 3.7k | not needed: one instance is one project; Cloud owns projects | n/a by design |
