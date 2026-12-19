# Binx

Binx is the storage API of a Pawabase instance. Files live in object storage. Binx checks every bucket rule, then streams the bytes.

Port **35219**.

## What it does

- Buckets with public or private access, write/update/delete policies, allowed types, size limits and cache age
- Upload, download, list, move and delete objects
- Folders
- Public URLs for public objects
- Signed URLs for a timed upload or download
- Share links that can be revoked
- Studio's file browser for an environment

Apps call `/storage/v1`. Studio manages buckets under `/platform/v1/envs/{env}/buckets`.

## Run

```bash
uv run uvicorn binx.app:app --port 35219
```

## Test

```bash
uv run pytest
```
