"""API keys belong to a project, and may be limited to some of its environments.

Before this, a key belonged to one environment. Every existing key becomes a key of that environment's project, limited to that one
environment, so it reaches exactly what it reached before. A key made from now on reaches every environment of its project unless
it is limited.

Each project also gets its own default environment (the one a request that names no environment is served by). Until now the flag
was one per installation; a project that has none gets its oldest environment.
"""

import functools
import json
from json import dumps, loads

from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.db.fields import AnyJSONField

_json = {"encoder": functools.partial(dumps, separators=(",", ":")), "decoder": loads}


async def keys_to_projects(apps, editor):
    client = editor.client
    postgres = client.capabilities.dialect == "postgres"

    def mark(n: int) -> str:
        return f"${n}" if postgres else "?"

    rows = await client.execute_query_dict(
        'SELECT k."id" AS "id", k."environment_id" AS "env_id", e."project_id" AS "project_id" '
        'FROM "pb_api_keys" k JOIN "pb_environments" e ON e."id" = k."environment_id"'
    )
    for row in rows:
        await client.execute_query(
            f'UPDATE "pb_api_keys" SET "project_id" = {mark(1)}, "environments" = {mark(2)} WHERE "id" = {mark(3)}',
            [row["project_id"], json.dumps([row["env_id"]]), str(row["id"])],
        )
    await client.execute_query(
        'UPDATE "pb_api_keys" SET "environments" = \'[]\' WHERE "environments" IS NULL'
    )

    # One default environment per project: keep the one already flagged, otherwise the oldest.
    projects = await client.execute_query_dict(
        'SELECT DISTINCT "project_id" FROM "pb_environments" WHERE "project_id" IS NOT NULL'
    )
    for project in projects:
        flagged = await client.execute_query_dict(
            f'SELECT "id" FROM "pb_environments" WHERE "project_id" = {mark(1)} AND "is_default" = {mark(2)}',
            [project["project_id"], True],
        )
        if flagged:
            continue
        oldest = await client.execute_query_dict(
            f'SELECT "id" FROM "pb_environments" WHERE "project_id" = {mark(1)} ORDER BY "created_at", "name" LIMIT 1',
            [project["project_id"]],
        )
        if oldest:
            await client.execute_query(
                f'UPDATE "pb_environments" SET "is_default" = {mark(1)} WHERE "id" = {mark(2)}',
                [True, oldest[0]["id"]],
            )


class Migration(migrations.Migration):
    dependencies = [("models", "0048_sso_connections")]

    operations = [
        ops.AddField(
            model_name="ApiKey",
            name="project",
            field=fields.ForeignKeyField(
                "models.Project",
                source_field="project_id",
                null=True,
                db_constraint=True,
                to_field="id",
                related_name="api_keys",
                on_delete=OnDelete.CASCADE,
            ),
        ),
        ops.AddField(
            model_name="ApiKey", name="environments", field=AnyJSONField(null=True, **_json)
        ),
        ops.AlterField(
            model_name="ApiKey",
            name="environment",
            field=fields.ForeignKeyField(
                "models.Environment",
                source_field="environment_id",
                null=True,
                db_constraint=True,
                to_field="id",
                related_name="keys",
                on_delete=OnDelete.CASCADE,
            ),
        ),
        ops.RunPython(keys_to_projects),
        ops.AlterField(
            model_name="ApiKey", name="environments", field=AnyJSONField(default=list, **_json)
        ),
    ]
