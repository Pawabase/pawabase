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
- `PAWABASE_PROFILE`: `tiny`, `small` or `standard`. Normally left out: see Sizes.
- `PAWABASE_OFF`: optional parts to leave out, from `studio`, `realtime`, `logs` and `flowrun` (for example `studio,realtime`). Without `flowrun` there are no flows, events, schedules, webhooks or custom routes.
- `PAWABASE_ONE_PROCESS`: `1` runs all services in one process, `0` gives each its own. The `tiny` profile starts with `1`, the others with `0`. One process uses about 300 MB less and starts in half the time; if one service stops, all of them restart, which takes about ten seconds.
- `AIO_WORKERS`: processes per service, instead of the profile's number.
- `OBJECTS_ENDPOINT`, `OBJECTS_BUCKET`, `OBJECTS_ACCESS_KEY`, `OBJECTS_SECRET_KEY`: keep files in an S3 store instead of `/data/files`.

Everything it keeps is in the `/data` volume: its `.env`, the database, Redis and files. Remove the volume to start over.

## Sizes

It reads the container's own CPU and memory limits when it starts and sizes itself to them. The log's `profile` line says what it chose. After resizing the container, restart it. If your platform hides the limits, set `PAWABASE_CPUS` and `PAWABASE_MEM_MB`.

| Profile | Chosen for | What it does |
|---------|------------|--------------|
| `tiny` | up to 1.5 GB of memory, or less than 1 CPU | all services in one process, background jobs included, a 64 MB Postgres cache |
| `small` | up to 3.5 GB | one process per service, background jobs in their own process, a 128 MB Postgres cache |
| `standard` | more | grows with the machine: a data API process for every 2 CPUs, one for every 4 for sign-in, realtime and flows, and a fifth of the memory for the Postgres cache |

1 CPU with 1 GB is the smallest we recommend: it uses about 400 MB and starts in about 15 seconds. It also runs on half a CPU, slowly: requests take one to two seconds when busy. Any single setting can be given and then wins, such as `PG_SHARED_BUFFERS=128MB` or `FLOWRUN_WORKER_CONCURRENCY=8`.

## Tags

- `X.Y.Z`: a release (tag `pawabase-vX.Y.Z`). It contains one release of each part, listed in its `release.json`.
- `latest`: the newest stable release.
- Multi-arch: `linux/amd64` and `linux/arm64`. Needs 1 GB of memory.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=pawabase-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
