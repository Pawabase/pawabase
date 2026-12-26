# pawabase — Pawabase in one container

The whole of [Pawabase](https://github.com/Pawabase/pawabase) in a single image: Postgres (with pgvector), Redis, sign-in, the data API, files, realtime, flows, the control API, logs, the gateway and Studio. It is for trying Pawabase, local development and demos. A real instance runs each part as its own container (see the repository's `compose.yml`), so each part can be updated on its own.

## Run it

```sh
docker run -d --name pawabase \
  -p 80:80 -p 43519:43519 \
  -v pawabase:/data \
  pawabase/pawabase
```

The first start makes this instance's secrets, signing keys and database in `/data` (about a minute). Then:

| Port  | What |
|-------|------|
| 80    | The API: every Pawabase service behind one address (`http://localhost`) |
| 443   | The same over HTTPS, with a self-signed certificate |
| 43519 | Studio: `http://localhost:43519` |

Sign in to Studio with `ADMIN_PASSWORD` if you set it; otherwise the generated one: `docker exec pawabase grep ^ADMIN_TOKEN= /data/.env`.

Make an API key: `docker exec pawabase /srv/apps/control/.venv/bin/python /aio/bin/setup.py key service_role` (also `anon`, `authenticated`).

## Settings (environment variables)

- `PUBLIC_URL_OVERRIDE`: the address people reach it at, if not `http://localhost` (for example `-e PUBLIC_URL_OVERRIDE=http://localhost:8080` with `-p 8080:80`).
- `ADMIN_PASSWORD`: the Studio password you choose (otherwise a generated one is kept in `/data/.env`).
- `AUTH_SMTP_HOST`, `AUTH_SMTP_PORT` (587), `AUTH_SMTP_USERNAME`, `AUTH_SMTP_PASSWORD`, or `AUTH_SENDLY_KEY`: what sign-in email is sent with, from `AUTH_MAIL_FROM`. `AUTH_MAIL_PER_HOUR` and `AUTH_MAIL_PER_MONTH` limit it. It can also be set in Studio, under Users & sign-in, Email.
- `PAWABASE_PROFILE`: `tiny`, `small` or `standard`. Normally left out: see Sizes.
- `PAWABASE_DB`: `postgres` (the default) or `sqlite`: see On SQLite.
- `PAWABASE_OFF`: optional parts to leave out, from `studio`, `realtime`, `logs`, `functions`, `flowrun` and `mail` (for example `studio,realtime`). A new project starts without `flowrun` (flows and custom routes); functions have events, schedules and webhooks of their own.
- `PAWABASE_ON`: parts to run although they are left out (`-e PAWABASE_ON=flowrun`). Without `mail` your apps and flows cannot send email; sign-in email still works.
- `MAIL_SMTP_HOST`, `MAIL_SMTP_PORT` (587), `MAIL_SMTP_USERNAME`, `MAIL_SMTP_PASSWORD`, or `MAIL_SENDLY_KEY` with `MAIL_SENDLY_FROM`: what your apps' email is sent with, from `MAIL_SENDER`. It can also be set in Studio, under Mail, Setup.
- `PAWABASE_SHARED`: how many processes run all the services together, or `0` to give each service its own. Up to 4 CPUs it starts with one per CPU (fewer if memory is short), above that with `0`. If a service stops, the others in its process restart with it; with two or more processes the rest keep answering meanwhile. On SQLite it is always one.
- `AIO_WORKERS`: processes per service when each has its own, instead of the profile's number.
- `OBJECTS_ENDPOINT`, `OBJECTS_BUCKET`, `OBJECTS_ACCESS_KEY`, `OBJECTS_SECRET_KEY`: keep files in an S3 store instead of `/data/files`.

Everything it keeps is in the `/data` volume: its `.env`, the database, Redis and files. Remove the volume to start over.

## Sizes

It reads the container's own CPU and memory limits when it starts and sizes itself to them. The log's `profile` line says what it chose. After resizing the container, restart it. If your platform hides the limits, set `PAWABASE_CPUS` and `PAWABASE_MEM_MB`.

| Profile | Chosen for | What it does |
|---------|------------|--------------|
| `tiny` | up to 1.5 GB of memory, or less than 1 CPU | one process for all services and background jobs, a 64 MB Postgres cache |
| `small` | up to 3.5 GB | one process per CPU, each running all services, a 128 MB Postgres cache |
| `standard` | more | up to 4 CPUs the same, with a fifth of the memory for the Postgres cache. Above that each service gets its own processes: a data API process for every 2 CPUs, one for every 4 for sign-in, realtime and flows |

1 CPU with 1 GB is the smallest we recommend: it uses about 400 MB and starts in about 15 seconds. It also runs on half a CPU, slowly: requests take one to two seconds when busy. Any single setting can be given and then wins, such as `PG_SHARED_BUFFERS=128MB` or `FLOWRUN_WORKER_CONCURRENCY=8`.

## On SQLite

```sh
docker run -d --name pawabase -p 80:80 -p 43519:43519 -v pawabase:/data -e PAWABASE_DB=sqlite pawabase/pawabase
```

`PAWABASE_DB=sqlite` keeps the whole project in SQLite files under `/data/sqlite`, one per schema (`public.db` holds your tables, `idhub.db` your users, and so on), and starts no Postgres. A volume made on SQLite starts on Postgres only by moving it: see Moving to Postgres. The other way is not possible.

It suits a small project. Tables, the REST API, policies, sign-in, files, realtime, flows, logs and analytics work as they do on Postgres. Single requests and log lines are kept for a day and up to 200 MB, totals by the hour for a month; `LOGS_DAYS`, `LOGS_MAX_MB` and `LOGS_HOUR_DAYS` change that. What needs Postgres, and is marked so in Studio:

- vector fields and search by meaning
- announcing changes made to tables outside the API
- the figures of the Postgres server itself in Analytics (connections, cache, PgBouncer)
- ranked text search, and index types other than B-tree
- connecting to the database from outside with a connection string

Only one write happens at a time in each file, so a project with many writes at once belongs on Postgres. To back it up, stop the container and copy `/data`.

### Moving to Postgres

Give the container 2 GB of memory or more and free disk space of about three times `/data/sqlite`. First see whether anything is in the way, with the project running:

```sh
docker exec -w /srv/apps/tablo pawabase .venv/bin/python -m tablo.database.move check --from /data/sqlite
```

It names any value Postgres would refuse (SQLite takes text in a number column) and what does not come along: views and triggers, which are SQL written for SQLite. Then make the container again on the same volume with two variables:

```sh
docker rm -f pawabase
docker run -d --name pawabase -p 80:80 -p 43519:43519 -v pawabase:/data -e PAWABASE_DB=postgres -e PAWABASE_MOVE=yes pawabase/pawabase
```

It copies everything (tables, users and passwords, files, flows, logs), compares both sides, and starts on Postgres. Addresses and keys stay the same. A small project takes about 20 seconds. If anything fails it starts on SQLite as before and says why in its log and in `/data/move.json`. The SQLite files are kept as `/data/sqlite.before-<date>`; delete them when you are sure.

## Tags

- `X.Y.Z`: a release (tag `pawabase-vX.Y.Z`). It contains one release of each part, listed in its `release.json`.
- `latest`: the newest stable release.
- Multi-arch: `linux/amd64` and `linux/arm64`. Needs 1 GB of memory.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=pawabase-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
