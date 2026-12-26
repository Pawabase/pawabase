# Pawabase

A backend in one program beside Postgres: a data API, sign-in, functions, a queue and schedules, webhooks, realtime and files, with Studio to run it from.

- **One Rust program and Postgres.** No Redis, no workers, no other services. Postgres holds the data, the queue and the events.
- **Policies** are written once as data, and become part of the SQL, so a list is filtered in the database.
- **Functions** run in Spin, in a process of their own that knows no database password and no key. They start for a request, an event, a schedule or a queued job.

## Start

```sh
./setup.sh               # writes .env with new secrets
docker compose up -d
```

Open `http://localhost:8000/studio/` and sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from `.env`. Apps use the same address, with `PUBLISHABLE_KEY`.

On a server, set `PUBLIC_URL`, and either put it behind your own proxy (`TRUSTED_PROXIES=1`), or let it serve HTTPS itself: `TLS_LISTEN=0.0.0.0:8443` with `TLS_DOMAINS=api.example.com`
(a certificate is fetched and renewed; port 443 must reach it), or with `TLS_CERT` and `TLS_KEY`.

## Settings

| Name | What | Unless set |
| --- | --- | --- |
| `DATABASE_URL` | Postgres 16 or later; the role must own the database | needed |
| `PAWABASE_SECRET` | 32 or more characters; seals everything secret in the database. Losing it loses them | needed |
| `PUBLIC_URL` | where people reach it | `http://localhost:8000` |
| `PUBLISHABLE_KEY`, `SECRET_KEY` | the first API keys | made at the first start |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first person in Studio | a code in the log |
| `ALLOWED_ORIGINS` | websites that may call it from a browser | any |
| `TRUSTED_PROXIES` | how many proxies are in front | 0 |
| `RATE_PER_MINUTE` | requests one address may make | no limit |
| `MAX_BODY_MB`, `STATEMENT_TIMEOUT_MS`, `DATABASE_CONNECTIONS` | limits | 10, 15000, 4 for each CPU |
| `FUNCTIONS`, `FUNCTIONS_MEMORY_MB`, `FUNCTIONS_TIMEOUT`, `FUNCTIONS_AT_ONCE`, `FUNCTIONS_PRIVATE_NETWORK` | functions | on, 64, 30 s, 8 for each CPU, off |
| `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_PREFIX` | where files are kept | the `DATA` folder |
| `SMTP_URL`, `MAIL_FROM` | sending sign-in email | none is sent |
| `LOG`, `LOG_FORMAT=json` | what is logged | `info` |

## Work on it

```sh
docs/test-db.sh          # a Postgres for the tests
cargo test --workspace
```

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the parts, and what happens to a request
- [docs/BUILDING.md](docs/BUILDING.md): where code goes, and the rules it keeps to
- [docs/API.md](docs/API.md): every address
