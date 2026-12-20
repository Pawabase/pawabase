# Pawabase instance

One Pawabase project's backend, as separate services. Each service is its own package with its own tests, its own database and its
own Dockerfile; they talk only through HTTP contracts, JWTs and events, never by importing each other. Any of them can be rewritten
in another language as long as it keeps the same contracts.

| Service | Job | Port | Owns |
| --- | --- | --- | --- |
| `kessi` | Sign-in, sessions, tokens, API keys, the policy store | 38471 | database `kessi` |
| `tablo` | Every table as a REST API, schema changes with plans | 29653 | database `tablo` (your tables) |
| `pingr` | Realtime: record changes, channels, presence, history | 41827 | Redis keys `pingr:*` |
| `binx` | Storage API: rules per bucket, links; files live in object storage | 35219 | database `binx` |
| `hustl` | Flows, jobs, schedules, webhooks in and out | 46093 | database `hustl` |
| `nesto` | Central API: activity, health, mail, AI gateway, MCP, settings | 31748 | database `nesto` |
| `tendo` | Instance agent: health, heartbeats to Pawabase Cloud, backups | 27364 | (none) |
| `db` | Postgres 16 + pgvector, one database and role per service | 24583 | |
| `cache` | Redis: the event stream, revoked keys, realtime | 22917 | |

`packages/vetto` is the policy system: one condition format, an evaluator and a compiler to SQL. Services install it as a package;
`packages/vetto/spec.md` and `vectors/` are the contract an implementation in another language must pass.

## How they fit

- **Identity.** kessi signs every token (people's access tokens and API keys) with Ed25519. Every service checks them itself with
  kessi's public keys at `/.well-known/jwks.json`. A revoked key is in the Redis set `pawabase:revoked_keys`.
- **Rules.** Named policies live in kessi (`/access/v1/policies`); services cache them and refresh when `pawabase:policy_version`
  changes. tablo turns a list rule into a SQL `WHERE`, so a list only ever contains rows the caller may read.
- **Events.** Every service writes CloudEvents to the Redis stream `pawabase:events`. pingr pushes `record.*` to subscribers who
  may read the row, hustl starts flows and webhook deliveries (consumer group `hustl`), and nesto keeps them all as activity.
- **Files** never touch the instance: binx streams them to the S3-compatible store in `OBJECTS_*`. Backups go there too.

## Run it

```bash
cp .env.example .env          # fill in, or generate: see Makefile `make env`
make up                       # db, cache, every service (and a local MinIO for development)
make keys                     # each service's own secret key, and a publishable key for apps, into .env.services
make up                       # again, so services pick up their keys
```

## Self-host it

No registry or release is needed: the compose file builds every service from this repository.

```bash
git clone --depth 1 https://github.com/Pawabase/pawabase-instance && cd pawabase-instance
make env                                  # .env with fresh secrets (never overwrites)
docker compose --env-file .env --env-file .env.services --profile objects up -d --build --wait
```

Images are also published to `ghcr.io/pawabase/<service>` (`.github/workflows/images.yml`) for those who would rather pull than build:
set `PAWABASE_VERSION=<tag>` in `.env` and run `docker compose pull` first.

Ports bind to `127.0.0.1`; set `BIND_ADDRESS=0.0.0.0` only when a gateway on another machine must reach them. Postgres and Redis are
never published to other machines. Pawabase Cloud runs exactly this on the server it makes for a project, and signs the project's API
keys itself (`EDGE_PUBLIC_KEYS` holds the public half, so the instance only verifies).

## Test it

```bash
make test                     # every package's and service's own tests
```

tablo and hustl test against a throwaway database in the instance's Postgres (`make up` first); the others need nothing running.
