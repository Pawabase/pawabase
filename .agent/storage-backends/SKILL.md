---
name: storage-backends
description: How storage_api chooses between local disk and S3 and where files live.
---

# Storage backends

`apps/storage_api` picks its backend in `resolved_backend()`: `s3` when `s3_endpoint`, `s3_role_arn` or `s3_access_key` is set (or `backend=s3`), otherwise `local`.

- **Local** (default): files under `<local_path>/<prefix>/<bucket>`, `local_path=/data/files`, compose volume `files`.
- **S3**: set `OBJECTS_*` in `.env` and layer `docker/compose/s3.yml`. On Pawabase Cloud, `FILES_ROLE_ARN` + `FILES_TOKEN` swap the project's identity token for a temporary key to the project's folder; no account-wide key sits on the instance.
- Never add MinIO. Never store account-wide S3 keys on an instance.
- Tests: `STORAGE_API_TEST_POSTGRES=postgres://postgres:<pw>@127.0.0.1:<db-port>/postgres uv run pytest` (without it the DB-needing tests error).
