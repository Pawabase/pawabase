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
- `AIO_WORKERS`: processes per service (default 1).
- `OBJECTS_ENDPOINT`, `OBJECTS_BUCKET`, `OBJECTS_ACCESS_KEY`, `OBJECTS_SECRET_KEY`: keep files in an S3 store instead of `/data/files`.

Everything it keeps is in the `/data` volume: its `.env`, the database, Redis and files. Remove the volume to start over.

## Tags

- `X.Y.Z`: a release (tag `pawabase-vX.Y.Z`). It contains one release of each part, listed in its `release.json`.
- `latest`: the newest stable release.
- Multi-arch: `linux/amd64` and `linux/arm64`. Needs about 2.5 GB of memory.

## Links

- Source and releases: https://github.com/Pawabase/pawabase/releases?q=pawabase-v
- Changelog: https://github.com/Pawabase/pawabase/blob/main/CHANGELOG.md
