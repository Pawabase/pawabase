"""Moving a project's platform data into its own database, and back (``db.tenancy`` explains the layout).

``move_in(project_id)``:

1. the ``pawabase`` schema is made in the project's database (every platform table, with the migration history recorded as applied, so
   later upgrades migrate it like the installation's own);
2. the project's row and every row that belongs to it (its environments and everything filed under them: definitions, keys, users,
   activity) are copied, ids kept, parents before children;
3. each table's count is compared; any difference stops here, nothing switched;
4. the project is marked ``ready`` (requests use its database from now on) and its rows are removed from the installation's database.

``move_out(project_id)`` does the reverse. Both are for an operator (``pawabase-server platform move-in|move-out``) and expect the project
to be quiet: run them with the project paused or in maintenance, since writes made during the copy would be lost.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from tortoise import connections
from tortoise.models import Model
from tortoise.utils import generate_schema_for_client, get_schema_sql

from pawabase_server.db import tenancy
from pawabase_server.db.models import (
    ApiKey,
    AuthUser,
    Environment,
    Machine,
    Project,
    ProjectPlatform,
    Team,
    WebhookEndpoint,
)
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.platform.move")

SCHEMA = "pawabase"


class MoveError(RuntimeError):
    pass


def _models() -> list[type[Model]]:
    from tortoise import Tortoise
    from tortoise.context import get_current_context

    ctx = get_current_context()
    apps = ctx.apps if ctx is not None and ctx.apps is not None else Tortoise.apps
    return [m for m in apps.get_models_iterable() if m.__name__ not in tenancy.REGISTRY_MODELS]


def _order(models: list[type[Model]]) -> list[type[Model]]:
    """Parents before children (by foreign key), so every row's parent is there when it is inserted."""
    ordered: list[type[Model]] = []
    pending = {m.__name__: m for m in models}
    while pending:
        progressed = False
        for name, model in list(pending.items()):
            parents = {model._meta.fields_map[f].related_model.__name__ for f in model._meta.fk_fields}
            parents |= {model._meta.fields_map[f].related_model.__name__ for f in model._meta.o2o_fields}
            if not (parents - {name}) & set(pending):
                ordered.append(model)
                pending.pop(name)
                progressed = True
        if not progressed:  # a cycle: take the rest as they are
            ordered.extend(pending.values())
            break
    return ordered


#: Tables shared by every application user of the installation (the permission framework's definitions): copied whole.
SHARED = {"Permission", "Group", "GroupPermission"}


def _selector(model: type[Model], project: Project, names: list[str], env_ids: list[Any],
              ids: dict[str, set[Any]]) -> Callable[[], Any] | None:
    """The query for the rows of *model* that belong to the project, or ``None`` when the model holds none of it."""
    fields = model._meta.fields_map
    name = model.__name__
    if name == "Project":
        return lambda: Project.filter(id=project.id)
    if name in SHARED:
        return lambda: model.all()
    if name == "Environment":
        return lambda: Environment.filter(project_id=project.id)
    if name == "ApiKey":
        return lambda: ApiKey.filter(project_id=project.id)
    if "environment" in model._meta.fk_fields and fields["environment"].related_model is Environment:
        return lambda: model.filter(environment_id__in=env_ids)
    if "env" in fields and fields["env"].__class__.__name__ in ("CharField", "TextField"):
        return lambda: model.filter(env__in=names)
    if "project" in model._meta.fk_fields:
        return lambda: model.filter(project_id=project.id)
    for fk in model._meta.fk_fields:
        parent = fields[fk].related_model
        if parent in (AuthUser, Team, Machine, WebhookEndpoint) or parent.__name__ in ids:
            return lambda fk=fk, parent=parent: model.filter(**{f"{fk}_id__in": list(ids.get(parent.__name__, set()))})
    if "user_id" in fields:  # the auth framework's tables keep the user as a plain column
        return lambda: model.filter(user_id__in=[str(i) for i in ids.get("AuthUser", set())])
    if name == "TokenBlacklist":
        return lambda: model.filter(token_jti__in=list(ids.get("JWTToken.jti", set())))
    if name == "FailedJobRecord":
        return lambda: _failed_jobs(names)
    return None


async def _failed_jobs(names: list[str]) -> list[Any]:
    from pawabase_server.db.models import FailedJobRecord

    rows = []
    for row in await FailedJobRecord.all():
        if any(f'"env": "{n}"' in (row.payload or "") for n in names):
            rows.append(row)
    return rows


#: Prefixed to each schema statement: give up after a few seconds instead of queueing behind a lock the running server holds (a table
#: in use cannot be altered until its transactions end), and session-wide only for this pooled connection's next statements.
_BRIEF = "SET lock_timeout = '5s'; SET statement_timeout = '60s';"


def _statements(script: str) -> list[str]:
    """A generated schema script as its separate statements."""
    return [part.strip() for part in script.split(";\n") if part.strip() and not part.strip().startswith("--")]


def _column_type(field: Any, dialect: str) -> str | None:
    """The column type a model field is stored as (a foreign key: its target's key type)."""
    target = getattr(field, "related_model", None)
    if target is not None and getattr(field, "source_field", None):
        field = target._meta.pk
    try:
        return field.get_for_dialect(dialect, "SQL_TYPE")
    except Exception:  # noqa: BLE001 - a field type that has no column (a relation's reverse side)
        return None


async def _add_missing_columns(client: Any, models: list[type[Model]]) -> list[str]:
    """Columns the models have that the project's tables lack, added (nullable: the server fills a new field's default when it
    writes, exactly as after an ``AddField`` migration). A project that moved before a field was added would otherwise fail on its
    first write. Postgres only; returns ``table.column`` for each one added."""
    added: list[str] = []
    rows = await client.execute_query_dict(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()"
    )
    existing: dict[str, set[str]] = {}
    for row in rows:
        existing.setdefault(row["table_name"], set()).add(row["column_name"])
    for model in models:
        table = model._meta.db_table
        if table not in existing:  # not made yet: the CREATE TABLE above made it whole, or it could not be made
            continue
        for name, field in model._meta.fields_map.items():
            if name in model._meta.backward_fk_fields or name in model._meta.m2m_fields or name in model._meta.backward_o2o_fields:
                continue
            if getattr(field, "related_model", None) is not None and not getattr(field, "source_field", None):
                continue
            column = getattr(field, "source_field", None) or name
            if column in existing[table]:
                continue
            sql_type = _column_type(field, "postgres")
            if not sql_type:
                continue
            try:
                await client.execute_script(f'{_BRIEF} ALTER TABLE "{table}" ADD COLUMN IF NOT EXISTS "{column}" {sql_type}')
            except Exception as error:  # noqa: BLE001 - busy (a lock held elsewhere): the next start tries again
                logger.warning("platform schema: could not add %s.%s yet: %s", table, column, error)
                continue
            existing[table].add(column)
            added.append(f"{table}.{column}")
    return added


async def prepare_schema(client: Any) -> list[str]:
    """Bring a project's ``pawabase`` schema up to the models (safe to run again): every missing table made, and on Postgres every
    missing column added. Statements run one at a time, so one that cannot run (an index on a column made later, say) never stops
    the rest, as it did when the whole script ran in one go. Returns what was added."""
    dialect = getattr(client.capabilities, "dialect", "")
    if dialect != "postgres":
        token = connections.set("default", client)
        try:
            await generate_schema_for_client(client, safe=True)
        finally:
            connections.reset(token)
        return []
    await client.execute_script(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')
    token = connections.set("default", client)
    try:
        models = _models()
        added = await _add_missing_columns(client, models)  # first: an index the script makes may be on a column added since
        for statement in _statements(get_schema_sql(client, safe=True)):
            try:
                await client.execute_script(f"{_BRIEF} {statement}")
            except Exception as error:  # noqa: BLE001 - logged, and the next statement still runs
                logger.warning("platform schema: skipped one statement (%s): %s", error, statement[:160])
        added += await _add_missing_columns(client, models)
    finally:
        try:
            await client.execute_script("RESET lock_timeout; RESET statement_timeout")
        except Exception:  # noqa: BLE001 - the pool's reset releases it too
            pass
        connections.reset(token)
    if added:
        logger.info("platform schema: added %s", ", ".join(added))
    return added


async def _copy(model: type[Model], rows: list[Model], client: Any) -> None:
    if not rows:
        return
    for row in rows:
        row._custom_generated_pk = model._meta.pk.generated
        row._saved_in_db = False
    await model.bulk_create(rows, using_db=client, batch_size=500)
    pk = model._meta.pk
    if pk.generated and getattr(client.capabilities, "dialect", "") == "postgres":
        table, column = model._meta.db_table, pk.source_field or pk.model_field_name
        await client.execute_query(
            f"SELECT setval(pg_get_serial_sequence('\"{table}\"', '{column}'), (SELECT COALESCE(MAX(\"{column}\"), 1) FROM \"{table}\"))"
        )


async def move_in(project_id: str, *, purge: bool = True) -> dict[str, Any]:
    """Copy the project's platform rows into its own database, check them, switch the project over, and (with *purge*) remove them here."""
    async with tenancy.use_core():
        project = await Project.get_or_none(id=project_id)
        if project is None:
            raise MoveError(f"no project {project_id}")
        platform = await ProjectPlatform.get_or_none(project_id=project_id)
        if platform is not None and platform.status == "ready":
            return {"moved": False, "already": True}
        url = await tenancy._address(project_id)  # noqa: SLF001
        if not url:
            raise MoveError("the project has no database of its own to hold its platform")
        if tenancy.same_database(url, Settings().database_url):
            # A schema named like the database user inside the installation's own database is searched before ``public``: the server
            # would read this copy of its tables instead of its real ones (seen 2026-12-13: every other project vanished from view).
            raise MoveError(
                "the project's database is the installation's own database: its platform data is already there, and a second copy "
                "would hide the real one"
            )
        client = tenancy.project_client(url, SCHEMA, name=f"move:{project_id}")
        try:
            await prepare_schema(client)
            await tenancy.mirror_project(project, client)  # every environment and key refers to it
            envs = await Environment.filter(project_id=project_id).values("id", "name")
            names, env_ids = [e["name"] for e in envs], [e["id"] for e in envs]
            ids: dict[str, set[Any]] = {}
            counts: dict[str, int] = {}
            copied: list[tuple[type[Model], Callable[[], Any]]] = []
            for model in _order(_models()):
                select = _selector(model, project, names, env_ids, ids)
                if select is None:
                    continue
                rows = list(await select())
                ids[model.__name__] = {r.pk for r in rows}
                if model.__name__ == "JWTToken":
                    ids["JWTToken.jti"] = {r.token_jti for r in rows}
                existing = await model.filter(pk__in=[r.pk for r in rows]).using_db(client).values_list(model._meta.pk_attr, flat=True) if rows else []
                await _copy(model, [r for r in rows if r.pk not in set(existing)], client)
                counts[model.__name__] = len(rows)
                copied.append((model, select))
            for model, _select in copied:  # every row arrived
                if model.__name__ in SHARED:
                    continue
                here = counts[model.__name__]
                there = await model.filter(pk__in=list(ids[model.__name__])).using_db(client).count() if here else 0
                if there != here:
                    raise MoveError(f"{model.__name__}: {here} rows here, {there} in the project's database")
            if platform is None:
                platform = await ProjectPlatform.create(project_id=project_id, schema=SCHEMA, status="copying")
            platform.status, platform.moved_at = "ready", datetime.now(UTC)
            await platform.save()
            await tenancy.forget(project_id)
            await tenancy.rebuild_indexes()
            if purge:
                for model, _select in reversed(copied):
                    if model.__name__ in SHARED or model.__name__ == "Project":
                        continue
                    pks = list(ids[model.__name__])
                    for start in range(0, len(pks), 500):
                        await model.filter(pk__in=pks[start:start + 500]).delete()
        finally:
            await client.close()
    total = sum(v for k, v in counts.items() if k not in SHARED)
    logger.info("moved the platform of %s into its database (%d rows)", project_id, total)
    return {"moved": True, "rows": total, "tables": {k: v for k, v in counts.items() if v and k not in SHARED}}


async def move_out(project_id: str) -> dict[str, Any]:
    """The reverse of :func:`move_in`: the project's rows back into the installation's database, and the project switched back."""
    async with tenancy.use_core():
        platform = await ProjectPlatform.get_or_none(project_id=project_id)
        if platform is None:
            return {"moved": False, "already": True}
        project = await Project.get(id=project_id)
        client = await tenancy.client_for(project_id)
        if client is None:
            url = await tenancy._address(project_id)  # noqa: SLF001
            client = tenancy.project_client(url, platform.schema, name=f"move:{project_id}")
        core = connections.get("default")
        ids: dict[str, set[Any]] = {}
        counts: dict[str, int] = {}
        token = connections.set("default", client)
        try:
            envs = await Environment.filter(project_id=project_id).values("id", "name")
            names, env_ids = [e["name"] for e in envs], [e["id"] for e in envs]
            gathered = []
            for model in _order(_models()):
                if model.__name__ in SHARED or model.__name__ == "Project":
                    continue
                select = _selector(model, project, names, env_ids, ids)
                if select is None:
                    continue
                rows = list(await select())
                ids[model.__name__] = {r.pk for r in rows}
                if model.__name__ == "JWTToken":
                    ids["JWTToken.jti"] = {r.token_jti for r in rows}
                gathered.append((model, rows))
        finally:
            connections.reset(token)
        for model, rows in gathered:
            existing = set(await model.filter(pk__in=[r.pk for r in rows]).using_db(core).values_list(model._meta.pk_attr, flat=True)) if rows else set()
            await _copy(model, [r for r in rows if r.pk not in existing], core)
            counts[model.__name__] = len(rows)
        await ProjectPlatform.filter(project_id=project_id).delete()
        await tenancy.forget(project_id)
        await tenancy.rebuild_indexes()
    return {"moved": True, "rows": sum(counts.values())}
