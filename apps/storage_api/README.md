# StorageApi

StorageApi is the storage API of a Pawabase instance. Files live in object storage. StorageApi checks every bucket rule, then streams the bytes.

Port **35219**.

## What it does

- Buckets with public or private access, write/update/delete policies, allowed types, size limits and cache age
- Upload, download, list, move and delete objects
- Folders
- Public URLs for public objects
- Signed URLs for a timed upload or download
- Share links that can be revoked
- Studio's file browser

Apps call `/storage/v1`. Studio manages buckets under `/storage/v1/manage/buckets`.

## Run

```bash
uv run uvicorn storage_api.app:app --port 35219
```

## Test

```bash
uv run pytest
```
