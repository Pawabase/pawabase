"""What tablo does when the instance's event stream says something it cares about happened.

``environment.deleted``: the environment's definitions, history, saved queries and data schema go. ``environment.updated``: its
loaded settings are read again. ``versions.*`` from nesto: released API versions are looked up again.
"""

from __future__ import annotations

import logging
from typing import Any

from tablo.container import Tablo
from tablo.database.models import SavedQuery
from tablo.definitions.models import (
    EnvironmentVersion,
    Resource,
    SchemaDef,
    TransformerDef,
)
from tablo.platform.dburl import data_schema_name
from tablo.structure.models import SchemaMigration

logger = logging.getLogger("tablo.lifecycle")
GROUP = "tablo"


async def remove_environment(tablo: Tablo, env: str) -> None:
    """Every row tablo keeps for *env*, and the Postgres schema its tables lived in."""
    try:
        source = await (await tablo.state(env)).source()
        schema = source.schema or data_schema_name(env)
        await source.execute(f'DROP SCHEMA IF EXISTS "{schema.replace(chr(34), "")}" CASCADE')
    except Exception as exc:  # noqa: BLE001 - its own database, or already gone: the rows still go
        logger.warning("could not drop the data of %s: %s", env, exc)
    for model in (Resource, SchemaDef, TransformerDef, SavedQuery, SchemaMigration, EnvironmentVersion):
        await model.filter(env=env).delete()
    tablo.envs.forget(env)
    tablo.registry.forget(env)


async def handle(tablo: Tablo, event: dict[str, Any]) -> None:
    kind, env = event.get("type", ""), event.get("env") or ""
    if kind == "environment.deleted":
        name = (event.get("data") or {}).get("name") or env
        await tablo.in_db(lambda: remove_environment(tablo, name))
    elif kind == "environment.updated":
        tablo.registry.forget(env)
        tablo.envs.forget(env)
    elif kind.startswith("versions."):
        tablo.envs.forget_versions(env)
