"""A resource's table against its definition: what is not applied yet, the history of changes, and undoing them."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from pawabase_server.data import cdc, drift, schema
from pawabase_server.db.models import Resource, SchemaMigration
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE, actor, audit, changed, get_environment


class ApplyBody(BaseModel):
    #: Change ids from the plan (``add_column:title``). Omitted: every change that only adds.
    changes: list[str] | None = None
    #: The resource's name, required when a change retires or rewrites values.
    confirm: str | None = None


class DropIndexBody(BaseModel):
    #: The resource's name, to confirm.
    confirm: str = Field(min_length=1)
    #: Drop it even though it could not be rebuilt by a rollback.
    irreversible: bool = False


class AcknowledgeBody(BaseModel):
    #: Why the baseline is being taken, for the history (``"Imported from an existing table"``).
    note: str | None = Field(default=None, max_length=200)


class PurgeBody(BaseModel):
    confirm: str = Field(min_length=1)


class DropTableBody(BaseModel):
    #: The physical table name, required because this permanently removes rows.
    confirm: str = Field(min_length=1)


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}"

    @r.get(
        f"{base}/schema",
        auth=MANAGE,
        tags=["schema"],
        summary="Every resource's table against its definition",
    )
    async def overview(ctx: HttpContext, env: str):
        state = await platform.state(env)
        source = await state.source()
        resources = []
        for name in sorted(state.specs):
            store = await state.store(name)
            report = await schema.status(env, source, store.spec)
            last = (
                await SchemaMigration.filter(env=env, resource=name, kind="apply", status="applied")
                .order_by("-number")
                .first()
            )
            report["last_applied"] = (
                {
                    "number": last.number,
                    "summary": last.summary,
                    "at": last.created_at.isoformat() if last.created_at else None,
                    "actor": last.actor,
                }
                if last
                else None
            )
            resources.append(report)
        return {
            "resources": resources,
            "pending": sum(
                1 for item in resources if item["state"] in ("pending", "no_table", "review")
            ),
            "external": sum(1 for item in resources if item["state"] == "external"),
            "total": len(resources),
        }

    @r.get(
        f"{base}/schema/drift",
        auth=MANAGE,
        tags=["schema"],
        summary="Which tables no longer match their definitions",
    )
    async def drifted(ctx: HttpContext, env: str):
        return await drift.scan(platform, env, fresh=ctx.query_params.get("fresh") == "1")

    @r.get(
        f"{base}/schema/migrations",
        auth=MANAGE,
        tags=["schema"],
        summary="Every resource schema migration in the environment",
    )
    async def all_migrations(ctx: HttpContext, env: str):
        """The one chronological migration feed used by Data → History.

        Per-resource history remains the authority for rollback availability;
        this feed is deliberately read-only so it can show every resource in
        one place without making an action look safe out of context.
        """
        state = await platform.state(env)
        source = await state.source()
        rows = await SchemaMigration.filter(env=env).order_by("-created_at", "-id").all()
        pending = []
        for name in sorted(state.specs):
            store = await state.store(name)
            report = await schema.status(env, source, store.spec)
            for change in report["changes"]:
                pending.append(
                    {
                        "id": f"pending:{name}:{change['id']}",
                        "resource": name,
                        "table": store.spec.table,
                        "number": None,
                        "kind": "pending",
                        "status": "pending",
                        "source": None,
                        "summary": change["detail"],
                        "changes": [change],
                        "up": change["sql"],
                        "down": [],
                        "error": None,
                        "actor": None,
                        "created_at": None,
                    }
                )
        return {
            "data": [
                {
                    "id": row.id,
                    "resource": row.resource,
                    "table": row.table_name,
                    "number": row.number,
                    "kind": row.kind,
                    "status": row.status,
                    "source": row.source,
                    "summary": row.summary,
                    "changes": row.changes,
                    "up": row.up,
                    "down": row.down,
                    "error": row.error,
                    "actor": row.actor,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ],
            "pending": pending,
        }

    @r.get(
        f"{base}/resources/{{name}}/schema",
        auth=MANAGE,
        tags=["schema"],
        summary="What applying the definition would change",
    )
    async def plan(ctx: HttpContext, env: str, name: str):
        state = await platform.state(env)
        store = await state.store(name)
        return await schema.status(env, store.source, store.spec)

    @r.get(
        f"{base}/resources/{{name}}/indexes",
        auth=MANAGE,
        tags=["schema"],
        summary="A table's indexes: declared, field, hand-made and system",
    )
    async def indexes(ctx: HttpContext, env: str, name: str):
        state = await platform.state(env)
        store = await state.store(name)
        report = await schema.status(env, store.source, store.spec)
        return {
            "data": report["indexes"],
            "capabilities": report["index_capabilities"],
            "pending": [
                c
                for c in report["changes"]
                if c["op"] in ("add_index", "replace_index", "drop_index")
            ],
            "table_exists": report["exists"],
        }

    @r.post(
        f"{base}/resources/{{name}}/indexes/{{index}}/drop",
        auth=MANAGE,
        tags=["schema"],
        request_model=DropIndexBody,
        summary="Drop an index made outside Pawabase",
    )
    async def drop_index(ctx: HttpContext, env: str, name: str, index: str, body: DropIndexBody):
        if body.confirm != name:
            raise HTTPException(status_code=422, detail=f"send confirm: {name!r} to drop an index")
        state = await platform.state(env)
        store = await state.store(name)
        try:
            migration = await schema.drop_external(
                env,
                store.source,
                store.spec,
                index,
                actor=actor(ctx),
                irreversible=body.irreversible,
            )
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(
            ctx,
            "resource.index_dropped",
            env=env,
            target=name,
            details={"index": index, "migration": migration.number},
        )
        return {"dropped": index, "migration": {"id": migration.id, "number": migration.number}}

    @r.post(
        f"{base}/resources/{{name}}/schema/apply",
        auth=MANAGE,
        tags=["schema"],
        request_model=ApplyBody,
        summary="Apply the definition to the table",
    )
    async def apply(ctx: HttpContext, env: str, name: str, body: ApplyBody):
        state = await platform.state(env)
        store = await state.store(name)
        if body.changes is not None:
            preview = await schema.status(env, store.source, store.spec)
            wanted = set(body.changes)
            risky = [c for c in preview["changes"] if c["id"] in wanted and not c["safe"]]
            if risky and body.confirm != name:
                raise HTTPException(
                    status_code=422,
                    detail=f"these changes retire or rewrite values; send confirm: {name!r} to apply them",
                )
        try:
            migration = await schema.apply(
                env,
                store.source,
                store.spec,
                select=body.changes,
                allow_destructive=body.confirm == name,
                actor=actor(ctx),
                origin="studio",
            )
        except schema.SchemaError as exc:
            if exc.migration is not None:
                await audit(
                    ctx,
                    "resource.migration_failed",
                    env=env,
                    target=name,
                    details={"error": str(exc)},
                )
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # The table may have just changed shape or appeared: capture triggers read its columns, so they are laid down again.
        await cdc.apply(platform, env)
        if migration is None:
            return {
                "applied": False,
                "message": "The table already matches the definition.",
                "migration": None,
            }
        await audit(
            ctx,
            "resource.migrated",
            env=env,
            target=name,
            details={"migration": migration.number, "statements": migration.up},
        )
        return {
            "applied": True,
            "migration": {
                "id": migration.id,
                "number": migration.number,
                "summary": migration.summary,
            },
            "statements": migration.up,
        }

    @r.post(
        f"{base}/resources/{{name}}/schema/drop",
        auth=MANAGE,
        tags=["schema"],
        request_model=DropTableBody,
        summary="Drop a resource table and record an empty-schema rollback",
    )
    async def drop_resource_table(ctx: HttpContext, env: str, name: str, body: DropTableBody):
        state = await platform.state(env)
        store = await state.store(name)
        if body.confirm != store.spec.table:
            raise HTTPException(
                status_code=422, detail=f"send confirm: {store.spec.table!r} to drop the table"
            )
        try:
            migration = await schema.drop_table(env, store.source, store.spec, actor=actor(ctx))
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await cdc.apply(platform, env)
        await audit(
            ctx,
            "resource.table_dropped",
            env=env,
            target=name,
            details={"migration": migration.id, "table": store.spec.table},
        )
        return {
            "dropped": store.spec.table,
            "migration": {"id": migration.id, "number": migration.number},
        }

    @r.get(
        f"{base}/resources/{{name}}/migrations",
        auth=MANAGE,
        tags=["schema"],
        summary="The history of changes to the table",
    )
    async def migrations(ctx: HttpContext, env: str, name: str):
        state = await platform.state(env)
        store = await state.store(name)
        return {"data": await schema.history(env, name, store.source, store.spec)}

    @r.post(
        f"{base}/resources/{{name}}/migrations/{{migration_id}}/rollback",
        auth=MANAGE,
        tags=["schema"],
        summary="Undo a migration",
    )
    async def roll_back(ctx: HttpContext, env: str, name: str, migration_id: str):
        state = await platform.state(env)
        store = await state.store(name)
        try:
            entry = await schema.roll_back(
                env, store.source, store.spec, migration_id, actor=actor(ctx)
            )
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(
            ctx,
            "resource.rolled_back",
            env=env,
            target=name,
            details={"migration": migration_id, "statements": entry.up},
        )
        return {"rolled_back": migration_id, "migration": {"id": entry.id, "number": entry.number}}

    @r.post(
        f"{base}/resources/{{name}}/migrations/{{migration_id}}/restore",
        auth=MANAGE,
        tags=["schema"],
        summary="Restore a table kept by rolling back its creation",
    )
    async def restore(ctx: HttpContext, env: str, name: str, migration_id: str):
        state = await platform.state(env)
        store = await state.store(name)
        try:
            entry = await schema.restore(
                env, store.source, store.spec, migration_id, actor=actor(ctx)
            )
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(
            ctx,
            "resource.restored",
            env=env,
            target=name,
            details={"migration": migration_id, "statements": entry.up},
        )
        return {"restored": migration_id, "migration": {"id": entry.id, "number": entry.number}}

    DEFINITION_FIELDS = (
        "name", "description", "table", "primary_key", "id_type", "fields_", "operations", "relations", "transformer", "cache_ttl",
        "rate_limit", "events", "realtime", "capture", "timestamps", "owner_field", "indexes", "tags",
    )  # fmt: skip

    @r.post(
        f"{base}/resources/{{name}}/delete",
        auth=MANAGE,
        tags=["schema"],
        request_model=DropTableBody,
        summary="Delete a table and its definition, keeping both so they can be restored",
    )
    async def delete_resource_table(ctx: HttpContext, env: str, name: str, body: DropTableBody):
        state = await platform.state(env)
        store = await state.store(name)
        if body.confirm != store.spec.table:
            raise HTTPException(
                status_code=422, detail=f"send confirm: {store.spec.table!r} to delete the table"
            )
        environment = await get_environment(env)
        item = await Resource.get_or_none(environment=environment, name=name)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no table {name!r}")
        definition = {field: getattr(item, field) for field in DEFINITION_FIELDS}
        try:
            migration = await schema.delete_table(
                env, store.source, store.spec, definition, actor=actor(ctx)
            )
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await item.delete()
        await cdc.apply(platform, env, removed=[store.spec.table])
        await changed(
            ctx,
            environment,
            "resources.deleted",
            name,
            {"migration": migration.id, "table": store.spec.table},
        )
        return {
            "deleted": store.spec.table,
            "migration": {"id": migration.id, "number": migration.number},
        }

    @r.get(
        f"{base}/schema/deleted",
        auth=MANAGE,
        tags=["schema"],
        summary="Tables deleted from this environment that can still be restored",
    )
    async def deleted(ctx: HttpContext, env: str):
        state = await platform.state(env)
        source = await state.source()
        return {"data": await schema.deleted_tables(env, source)}

    @r.post(
        f"{base}/schema/deleted/{{migration_id}}/restore",
        auth=MANAGE,
        tags=["schema"],
        summary="Bring a deleted table back with its rows and definition",
    )
    async def restore_deleted(ctx: HttpContext, env: str, migration_id: str):
        state = await platform.state(env)
        source = await state.source()
        environment = await get_environment(env)
        taken = {item.name for item in await Resource.filter(environment=environment)}
        try:
            entry, definition = await schema.restore_deleted(
                env, source, migration_id, taken=taken, actor=actor(ctx)
            )
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await Resource.create(environment=environment, **definition)
        await cdc.apply(platform, env)
        await changed(
            ctx, environment, "resources.restored", definition["name"], {"migration": entry.id}
        )
        return {
            "restored": definition["name"],
            "migration": {"id": entry.id, "number": entry.number},
        }

    @r.delete(
        f"{base}/schema/deleted/{{migration_id}}",
        auth=MANAGE,
        tags=["schema"],
        summary="Delete a deleted table's rows for good",
    )
    async def purge_deleted(ctx: HttpContext, env: str, migration_id: str):
        state = await platform.state(env)
        source = await state.source()
        try:
            table = await schema.purge_deleted(env, source, migration_id)
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(
            ctx, "resource.purged", env=env, target=table, details={"migration": migration_id}
        )
        return {"removed": table}

    @r.post(
        f"{base}/resources/{{name}}/schema/purge",
        auth=MANAGE,
        tags=["schema"],
        request_model=PurgeBody,
        summary="Remove what migrations kept for a rollback",
    )
    async def purge(ctx: HttpContext, env: str, name: str, body: PurgeBody):
        if body.confirm != name:
            raise HTTPException(
                status_code=422, detail=f"send confirm: {name!r} to remove the kept data for good"
            )
        state = await platform.state(env)
        store = await state.store(name)
        try:
            removed = await schema.purge(store.source, store.spec)
        except schema.SchemaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(ctx, "resource.purged", env=env, target=name, details={"removed": removed})
        return {"removed": removed}

    @r.get(
        f"{base}/schema/tables",
        auth=MANAGE,
        tags=["schema"],
        summary="Tables in the database that no resource is defined for",
    )
    async def tables(ctx: HttpContext, env: str):
        state = await platform.state(env)
        source = await state.source()
        found = await schema.unclaimed_tables(source, list(state.specs.values()))
        out = []
        for table in found:
            try:
                definition, skipped = schema.definition_from_table(table, source.dialect)
            except schema.SchemaError as exc:
                out.append({**table, "definition": None, "problem": str(exc), "skipped": []})
                continue
            out.append({**table, "definition": definition, "problem": None, "skipped": skipped})
        return {"data": out}

    @r.post(
        f"{base}/resources/{{name}}/schema/acknowledge",
        auth=MANAGE,
        tags=["schema"],
        request_model=AcknowledgeBody,
        summary="Take the table as it is now as the starting point, and put what changed on the record",
    )
    async def acknowledge(ctx: HttpContext, env: str, name: str, body: AcknowledgeBody):
        state = await platform.state(env)
        store = await state.store(name)
        report = await schema.status(env, store.source, store.spec)
        if not report["exists"]:
            raise HTTPException(status_code=422, detail="the table does not exist yet")
        entry = await schema.record_external(
            env,
            store.source,
            store.spec,
            report["external"],
            actor=actor(ctx),
            origin="import" if body.note else "external",
            summary=body.note,
        )
        await audit(
            ctx, "resource.acknowledged", env=env, target=name, details={"migration": entry.number}
        )
        return {"migration": {"id": entry.id, "number": entry.number}}
