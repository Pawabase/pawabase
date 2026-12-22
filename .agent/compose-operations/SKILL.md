---
name: compose-operations
description: Running and inspecting the instance with bin/pawabase and the compose overlays in docker/compose.
---

# Compose operations

- Everything goes through `bin/pawabase` (`help` lists commands). `make` wraps it.
- Variants: `PAWABASE_STACKS=prod,backup bin/pawabase up`. Overlays are in `docker/compose/`; see `docker/README.md`.
- Another instance on the same machine: `PAWABASE_PROJECT=other PAWABASE_ENV_FILE=/path/other.env bin/pawabase up` (change the `*_HOST_PORT`s in that env file).
- Validate any compose change: `docker compose -f compose.yml -f docker/compose/<x>.yml --env-file .env --profile studio config -q`.
- Rebuild one app: `bin/pawabase up --build <service>` (it already builds); logs: `bin/pawabase logs <service>`.
- Backup and restore: `bin/pawabase backup`, `bin/pawabase restore backups/db-....dump`.
- Never run `bin/pawabase clean` or `down -v` on an instance with data you care about; it deletes the volumes.
- Under a loaded Docker VM, builds and healthchecks can be slow: wait before assuming a failure.
