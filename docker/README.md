# docker/

Everything around `compose.yml`: variants you layer on top, tuning presets, and the files the containers mount.

```
docker/
  compose/     overlays, layered with -f on top of ../compose.yml
  env/         tuning presets (worker counts, pool sizes)
  db/          init.sh: creates each service's schema and role on first start; roles.sql: what the roles may do, also run on databases that exist;
               mail.sh: the mail service's role and schema, the same way
  pgbouncer/   entrypoint.sh: writes pgbouncer.ini and userlist from the same passwords
  backup/      backup.sh: used by the backup overlay
  monitoring/  Prometheus and Grafana config for the monitoring overlay
  certs/       put origin.pem and origin.key here for your own HTTPS certificate
  bake.hcl     build every image in parallel with buildx bake
```

## Layering

```bash
docker compose -f compose.yml -f docker/compose/prod.yml -f docker/compose/backup.yml --profile mail --profile studio up -d --build
# the same, shorter:
PAWABASE_STACKS=prod,backup bin/pawabase up
```

Later files win. Overlays are independent unless noted, so combine freely. Relative paths resolve from the repository root.

| Overlay | Use it for | Settings (in `.env` or the shell) |
| --- | --- | --- |
| `dev.yml` | Working on the code: source is bind-mounted, uvicorn reloads on change, PgBouncer is published on 6432. | |
| `prod.yml` | A server that stays up (Mail runs with `--profile mail`): json-file log rotation, memory and CPU limits, `no-new-privileges`, all capabilities dropped, read-only root filesystem with a tmpfs `/tmp`. | `PAWABASE_MEM_<SERVICE>` (for example `PAWABASE_MEM_TABLO=1g`) |
| `scale.yml` | More than one copy of idhub, tablo, storage_api and control. Their host ports are released and the gateway balances across the replicas. | `docker compose ... up -d --scale tablo=3` |
| `s3.yml` | Files in your own S3-compatible store instead of the local volume. | `OBJECTS_ENDPOINT` and `OBJECTS_BUCKET` (both required), `OBJECTS_REGION`, `OBJECTS_ACCESS_KEY`, `OBJECTS_SECRET_KEY` |
| `public.yml` | The gateway reachable from the internet on 80 and 443. Put your certificate in `docker/certs`. | `BIND_ADDRESS`, `GATEWAY_HOST_PORT` |
| `backup.yml` | A sidecar that runs `pg_dump` on a schedule and copies the files volume into the `backups` volume. | see the top of `backup/backup.sh` |
| `monitoring.yml` | cAdvisor, Prometheus and Grafana (provisioned with an instance dashboard). | `GRAFANA_PORT` |
| `without-mail.yml` | A project without Mail: the service is not started, Studio hides it, and everything else keeps working. Sign-in email is not affected. | |
| `without-flowrun.yml` | A project without Flowrun (flows, custom routes): functions do what it did, with less memory. New projects start this way: `PAWABASE_OFF=flowrun` in `.env` picks this overlay by itself. | |
| `without-functions.yml` | A project without Functions. | |
| `ci.yml` | A throwaway instance: database on tmpfs, no restarts. Generate secrets with `bin/setup.py` first. | |

Notes:

- `s3.yml` fails on purpose when `OBJECTS_ENDPOINT` or `OBJECTS_BUCKET` is empty: it would otherwise silently fall back to local files.
- `prod.yml` makes the containers read-only. If an app you changed writes outside `/tmp` and `/data`, mount a volume for it.
- `scale.yml` and `monitoring.yml` have not been exercised under real load. Treat them as a starting point.
- cAdvisor needs a Linux host; on Docker Desktop for Mac some of its container metrics are missing.

## Presets

`env/small.env` (a 1 to 2 GB machine) and `env/large.env` (8 GB and up) set worker counts and pool sizes. Use one as an extra env file:

```bash
docker compose --env-file .env --env-file docker/env/large.env up -d
```

## Building

```bash
docker buildx bake -f docker/bake.hcl          # every image, in parallel
docker buildx bake -f docker/bake.hcl --print  # what it would build
```

## Checking an overlay

```bash
docker compose -f compose.yml -f docker/compose/prod.yml --profile studio config -q && echo valid
```
