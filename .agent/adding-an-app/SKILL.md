---
name: adding-an-app
description: Checklist for adding a new service under apps/ and wiring it into compose, the gateway, logs and CI.
---

# Adding an app

1. `apps/<name>/` with its own `pyproject.toml`, tests and `Dockerfile` (copy a small one such as `apps/logs`). Internal path is `/srv/apps/<name>`.
2. Pick a port that does not collide (see the table in `instance-overview`) and keep it out of the common ranges.
3. A schema and a role in `docker/db/init.sh`, a `<NAME>_DB_PASSWORD` in `bin/setup.py` and `.env.example`, the password in `docker/pgbouncer/entrypoint.sh`.
4. A service in `compose.yml` using `*service` (restart policy and healthy deps), a healthcheck, and `DATABASE_URL` through pgbouncer.
5. If clients call it, a route in `apps/gateway` and the contract in the contracts doc (kept outside the repo, in `sillo.build/pawabase-instance-docs/CONTRACTS.md`).
6. Send logs to the logs service like the others; emit CloudEvents to `pawabase:events` for anything functions or realtime should see.
7. Add it to `docker/bake.hcl`, the dev overlay (`docker/compose/dev.yml`), the CI matrix in `.github/workflows/ci.yml` and the README table.
8. Check: `docker compose config -q`, then `bin/pawabase up <name>` and `bin/pawabase doctor`.
