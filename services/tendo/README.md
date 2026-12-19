# Tendo

Tendo is the agent of a Pawabase instance. It reports health and usage, takes backups, restores them, and carries out instructions from the control plane.

Port **27364**.

## What it does

- Health of the host, Postgres and the backup store
- Metrics: requests, errors, jobs, usage, traces
- Definition backups and restore for an environment
- Snapshots of definitions
- Database backups: take, schedule, pin, check, restore
- Archive and resume an instance
- Agent keys and the `/agent/v1` API the control plane calls

Studio manages backups under `/platform/v1/envs/{env}/` (`backup`, `restore`, `snapshots`, `backup-schedule`, `database/backups`).

## Run

```bash
uv run uvicorn tendo.app:app --port 27364
```

## Test

```bash
uv run pytest
```
