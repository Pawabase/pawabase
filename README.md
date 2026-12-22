# Pawabase instance

One Pawabase project's backend, as separate services. Each service is its own package with its own tests, its own database and its
own Dockerfile; they talk only through HTTP contracts, JWTs and events, never by importing each other. Any of them can be rewritten
in another language as long as it keeps the same contracts.

| Service | Job | Port | Owns |
| --- | --- | --- | --- |
| `idhub` | Sign-in, sessions, tokens, API keys, the policy store | 38471 | database `idhub` |
| `tablo` | Every table as a REST API, schema changes with plans | 29653 | database `tablo` (your tables) |
| `realtime` | Realtime: record changes, channels, presence, history | 41827 | Redis keys `realtime:*` |
| `storage_api` | Storage API: rules per bucket, links; files live in object storage | 35219 | database `storage_api` |
| `flowrun` | Flows, jobs, schedules, webhooks in and out | 46093 | database `flowrun` |
| `control` | Central API: activity, health, mail, AI gateway, MCP, settings | 31748 | database `control` |
| `backups` | Instance agent: health, heartbeats to Pawabase Cloud, backups | 27364 | (none) |
| `db` | Postgres 16 + pgvector, one database (`pawabase`): `public` holds the users' tables, `meta` the policies and data definitions, and each service has a schema and a role of its own | 24583 | |
| `cache` | Redis: the event stream, revoked keys, realtime | 22917 | |

`packages/gatekit` is the one shared package every service installs: `gatekit.identity` side (keys, tokens, the gate), `gatekit.policy` (one
condition format, an evaluator and a compiler to SQL; `policy/spec.md` and `tests/policy/vectors/` are the contract an implementation in another
language must pass) and `gatekit.data` (reading the project's tables). Policies, signing keys and stored API keys are read from `meta` in the
project's own database; idhub is asked only to mint a token for a personal or machine key.

## How they fit

- **Identity.** idhub signs every token (people's access tokens and API keys) with Ed25519. Every service checks them itself with
  idhub's public keys at `/.well-known/jwks.json`. A revoked key is in the Redis set `pawabase:revoked_keys`.
- **Rules.** Named policies live in idhub (`/access/v1/policies`); services cache them and refresh when `pawabase:policy_version`
  changes. tablo turns a list rule into a SQL `WHERE`, so a list only ever contains rows the caller may read.
- **Events.** Every service writes CloudEvents to the Redis stream `pawabase:events`. realtime pushes `record.*` to subscribers who
  may read the row, flowrun starts flows and webhook deliveries (consumer group `flowrun`), and control keeps them all as activity.
- **Files** never touch the instance: storage_api streams them to the shared private S3 bucket on AWS (`OBJECTS_*`), under the project's own folder. The instance holds no S3 key: `FILES_TOKEN` is the project's identity token, which AWS swaps (for `FILES_ROLE_ARN`) for a temporary key to that folder, renewed before it lapses, with no call to Cloud. Self-hosted, set `OBJECTS_ACCESS_KEY` and `OBJECTS_SECRET_KEY` for your own store instead.

## Run it

```bash
git clone https://github.com/Pawabase/pawabase-instance && cd pawabase-instance
make up        # writes .env (fresh secrets and keys) if there is none, builds every service, starts the lot and waits until it is healthy
```

That is all: no registry, no release, nothing to download but the base images. `make env` alone only writes `.env`; `make down` stops it
(data stays in the volumes); `python3 deploy/setup.py key service_role` makes another API key.

The `gateway` service is the instance's one way in, and its own gateway: a single container (Traefik with the Pawabase plugin, built from `services/gateway`) that listens on 80 and 443, checks the signed API key, answers CORS preflights, applies the per-key rate limit and passes the caller's role and key id on to the services. For HTTPS with your own certificate (Cloudflare's origin certificate, say) put `origin.pem` and `origin.key` in `deploy/certs`; without them it serves a self-signed one. Its settings (`EDGE_PUBLIC_KEYS`, `ALLOWED_ORIGINS`, `DENIED_KEYS`, `RATE_PER_MINUTE`) come from `.env`. Nothing global sits in front of an instance.

Ports listen on `127.0.0.1`. Set `BIND_ADDRESS=0.0.0.0` in `.env` only when a gateway on another machine must reach them. Postgres is
never opened to other machines. Pawabase Cloud runs exactly this on the server it makes for a project, writing the same `.env` itself and
keeping the signing seed to itself (the instance only holds the public half and verifies).

## Test it

```bash
make test                     # every package's and service's own tests
```

tablo and flowrun test against a throwaway database in the instance's Postgres (`make up` first); the others need nothing running.
