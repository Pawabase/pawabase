# Recovery

Keeps every change of a project's database, so the project can go back to any minute of the last days. One small container beside the project, only on
projects that have it on. On Pawabase Cloud it comes with the paid plans.

| | Postgres | SQLite |
|---|---|---|
| What reads the changes | `pg_receivewal`, over a replication slot | Litestream |
| What sends them | WAL-G, once a minute | Litestream, once a minute |
| A full copy | once a day | once a day |
| Goes back to | any second | any minute |
| Memory, when idle | about 60 MB | about 25 MB |

The Functions service's own SQLite file is kept either way. Uploaded files and request logs are not part of it.

## Histories

A **history** is one unbroken stretch: a full copy and every change after it. A restore ends the one it was made from and begins another, and so do a move
from SQLite to Postgres, putting a daily backup back on SQLite, and a gap (the store could not be reached until Postgres had 2 GB waiting). Ended ones
are kept for as long as the project's days, which is how a restore is undone: go back to the moment just before it.

## A restore

1. The past is rebuilt beside the running project: the last full copy before the moment, then the changes up to it.
2. The project stops. Its last changes are sent, so this can be undone.
3. The two change places. Only names change on one disk, so it takes as long for 1 GB as for 100.
4. The project starts. If it does not, the old data goes back in place. The same happens when the server restarts anywhere in between.

The disk needs room for a second copy of the database.

## Running it

`docker/vm/recovery.sh` does everything on a Cloud server (`on`, `off`, `status`, `restore <moment>`). The container is set with `RECOVERY_*` variables
(`recovery/settings.py`). It signs in to AWS with the project's identity token, which opens that project's folder only and is renewed by the tools
themselves; `RECOVERY_ENDPOINT`, `RECOVERY_ACCESS_KEY` and `RECOVERY_SECRET_KEY` are for a store of your own.

## Working on it

```sh
cd apps/recovery && uv run pytest                                  # histories, and a swap cut short at every step
docker buildx bake -f docker/bake.hcl recovery --load
apps/recovery/tests/live.sh postgres                               # the real thing against a local store; also: sqlite
```

`docker/check/recovery.py` runs the server scripts on a whole server; CI does it for both databases. Postgres here must be the version in `compose.yml`.
After releasing a new version, set `RECOVERY_VERSION` in `docker/vm/lib.sh`.
