# Changelog

Notable changes to the instance. The format follows [Keep a Changelog](https://keepachangelog.com).

## Unreleased

- Studio rebuilt on TanStack Start, with a feature-based layout.
- PgBouncer in front of Postgres; the logs service reads its log and samples Postgres, shown in Analytics.
- Files default to a local volume; S3 is opt-in.
- Settings sit in Studio's sidebar; pages that need Pawabase Cloud say so instead of failing when self-hosted.
- `services/` is now `apps/`; `deploy/` was split into `docker/` and `bin/`.
- `bin/pawabase`: one command for setup, up, down, logs, psql, backup, restore, keys, doctor and update.
- `docker/compose/` variants: dev, prod, scale, s3, public, backup, monitoring, ci.
