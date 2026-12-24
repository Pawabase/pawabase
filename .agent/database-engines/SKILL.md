---
name: database-engines
description: Postgres and SQLite, how a service reaches its tables on either one, what to watch for in SQL, and how to test both.
---

# Database engines

Every service runs on Postgres (the default) or on SQLite files. The address decides: `postgres://…` or `sqlite:///data/sqlite`.

## How SQLite is laid out

The address names a **folder** with one file per schema: `public.db`, `meta.db`, `idhub.db`, `storage.db`, `flows.db`, `control.db`,
`realtime.db`, `logs.db`. A service opens its own schema's file and attaches the ones it shares. The code is in `packages/gatekit/gatekit/sqlite/`.

- Open a service's tables with `gatekit.database.database(url, generate_schemas=…, schema="idhub", shares=("meta",))`.
- Read the project's tables from another service with `gatekit.data.data_for(url)`.
- SQL a person wrote runs on a confined connection: one file, no `ATTACH`, no settings.

## Writing SQL for both

- Prefer the ORM. For raw SQL, Postgres spelling is translated where it is simple (`$1`, `::type`, `public.x`); see `translate.py`.
- Moments are UTC text on SQLite. Do time arithmetic in Python, or use `gatekit.database.epoch()`.
- Inside a transaction use the transaction's own client for every read. On SQLite another connection of the same process waits for it.
- `LISTEN`, `COPY`, `SKIP LOCKED`, partitions and `pg_*` tables do not exist. A feature that needs one raises `NeedsPostgres` (501, code
  `needs_postgres`), is listed in `tablo/database/engine.py`, and Studio shows it with `apps/studio/src/app/core/engine.js`.

- The logs service talks to Postgres with `asyncpg` directly. On SQLite `apps/logs/logs/store/lite.py` answers the same calls and holds the
  list of spellings it changes; a new kind of expression there needs a line in that list and a test, which runs on both engines.

## Testing

`make test-sqlite`, or `PAWABASE_TEST_ENGINE=sqlite uv run pytest` in one app. Mark a test of something only Postgres has with
`postgres_only`.
