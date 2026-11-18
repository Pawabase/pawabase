"""Giving a project its own database, or moving it to another server, while it keeps serving.

A project's data is either a database of its own (its binding) or, for a project on the plane's shared database, one schema per
environment there. Either way the move replicates exactly that (the whole database, or just those schemas) to the new place, and the
switch rebinds the project to it: its environments are rebuilt on every server and read the new database from their next request.
"""

from __future__ import annotations

from typing import Any

from pawabase_server.plane.database import Move
from pawabase_server.plane.pg import Address, MoveError, swap_host


async def where(manager: Any, settings: Any, ref: str) -> dict[str, Any]:
    """Where a project's data is now: the address its environments read, its database, and the schemas when it shares one."""
    from pawabase_server.db.models import Environment, ProjectDatabaseBinding
    from pawabase_server.environments.state import data_schema_name
    from pawabase_server.projects import refs

    project = await manager.find(ref)
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    base = (
        refs.resolve_ref(manager.box, binding.connection_ref)
        if binding
        else settings.default_data_url
    )
    if refs.provider_of(base) != "postgres":
        raise MoveError("only a project whose data is on Postgres can be moved")
    environments = await Environment.filter(project_id=project.id).all()
    schemas = [env.schema_name or data_schema_name(env.name) for env in environments]
    shared = binding is None
    if binding is not None:
        others = [
            b
            for b in await ProjectDatabaseBinding.exclude(project_id=project.id)
            if b.connection_ref == binding.connection_ref
        ]
        default = Address(settings.default_data_url)
        here = Address(base)
        shared = bool(others) or (here.host == default.host and here.database == default.database)
    return {
        "project": project,
        "binding": binding,
        "address": Address(base),
        "database": Address(base).database,
        "schemas": schemas if shared else [],
        "environments": [env.name for env in environments],
    }


def plan(
    info: dict[str, Any],
    *,
    source: Address,
    target: Address,
    app: Address | None,
    reach: Address | None,
) -> tuple[Move, Address]:
    """The move for a project, and the address its environments will use afterwards.

    Without *app*, the project keeps its database user (roles move with their passwords) on the new server, through the same kind of
    connection (a pooler port stays, a direct port becomes the new server's direct port), in a
    database named after the old one (or after the project, when it leaves a shared database).
    """
    database = info["database"]
    if app is not None:
        target_name = app.database
    elif info["schemas"]:
        target_name = info["project"].slug.replace("-", "_")
    else:
        target_name = database
    if app is None:
        current = info["address"]
        # An app that reaches the old server's Postgres directly reaches the new one's directly too; one going through a pooler
        # (another port) keeps that port, which the new server's pooler listens on as well.
        ports = {current.port: target.port} if current.port == source.port else None
        app = Address(swap_host(current.url, current.host, target.host, ports)).at(target_name)
    move = Move(
        source=source,
        target=target,
        databases=[database],
        schemas={database: info["schemas"]} if info["schemas"] else {},
        rename={database: target_name} if target_name != database else {},
        reach=reach,
    )
    return move, app
