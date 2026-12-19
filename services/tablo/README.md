# Tablo

Tablo is the data service of a Pawabase instance. You define tables as resources; Tablo turns each one into a REST API, keeps the schema in step, and answers SQL, search and imports.

Port **29653**.

## What it does

- Resources, schemas and transformers for an environment
- A generated data API at `/rest/v1` (and `/rest/vN` for a released version): list, get, create, update, delete, with filters, sort, search and vector search
- Policies on each operation, including row-level rules
- Schema plans and migrations: add columns, indexes, and explain drift when a table no longer matches its definition
- Studio's table browser, record editor, import and export
- A SQL console and saved queries
- OpenAPI and TypeScript types for the environment's API
- Database connectors, so a project can use a Postgres of its own

Apps call `/rest/v1/{resource}`. Studio manages definitions under `/platform/v1/envs/{env}/`.

## Run

```bash
uv run uvicorn tablo.app:app --port 29653
```

## Test

```bash
uv run pytest
```
