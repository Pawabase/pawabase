"""Enterprise sign-in belongs to organizations: each connection is its own row, owned by an organization, routed by that
organization's verified email domains.

Connections that lived in an environment's ``auth.providers`` (``type: oidc`` or ``saml``) are moved here. Each goes to the
organization that verified one of its old ``domains``; one that matches no organization is kept, switched off and without an
organization, until someone gives it one. The old entries are removed from ``auth.providers``, which now holds social providers only.
"""

import functools
import json
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

_json = {"encoder": functools.partial(dumps, separators=(",", ":")), "decoder": loads}

#: Settings that described routing or switches in the old shape; the new row has columns (or the organization) for them.
_MOVED = ("type", "domains", "enabled", "email_verified")


def _load(value):
    if value is None:
        return {}
    if isinstance(value, (bytes, bytearray)):
        value = value.decode()
    if isinstance(value, str):
        try:
            return json.loads(value) or {}
        except ValueError:
            return {}
    return dict(value)


async def move_connections(apps, editor):
    client = editor.client
    postgres = client.capabilities.dialect == "postgres"

    def mark(n: int) -> str:
        return f"${n}" if postgres else "?"

    environments = await client.execute_query_dict(
        'SELECT "id", "name", "auth" FROM "pb_environments"'
    )
    for row in environments:
        auth = _load(row["auth"])
        providers = auth.get("providers") or {}
        if not isinstance(providers, dict):
            continue
        enterprise = {
            name: conf
            for name, conf in providers.items()
            if isinstance(conf, dict) and conf.get("type") in ("oidc", "saml")
        }
        if not enterprise:
            continue
        env = row["name"]
        for name, conf in sorted(enterprise.items()):
            organization = None
            for domain in conf.get("domains") or []:
                found = await client.execute_query_dict(
                    'SELECT "organization_id" FROM "akz_org_domains" '
                    f'WHERE "env" = {mark(1)} AND "domain" = {mark(2)} AND "verified_at" IS NOT NULL',
                    [env, str(domain).lower().lstrip("@")],
                )
                if found:
                    organization = found[0]["organization_id"]
                    break
            settings = {key: value for key, value in conf.items() if key not in _MOVED}
            enabled = bool(organization) and conf.get("enabled", True) is not False
            await client.execute_query(
                'INSERT INTO "akz_sso_connections" ("id", "env", "organization_id", "name", "type", "settings", "enabled", '
                '"trust_email", "default_role", "groups_attribute", "role_mapping", "required", "created_at", "updated_at") '
                f"VALUES ({', '.join(mark(i) for i in range(1, 13))}, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                [
                    new_ulid(),
                    env,
                    organization,
                    name,
                    conf["type"],
                    json.dumps(settings, separators=(",", ":")),
                    enabled,
                    conf.get("email_verified", True) is not False,
                    "member",
                    "",
                    "{}",
                    False,
                ],
            )
        auth["providers"] = {
            name: conf for name, conf in providers.items() if name not in enterprise
        }
        await client.execute_query(
            f'UPDATE "pb_environments" SET "auth" = {mark(1)} WHERE "id" = {mark(2)}',
            [json.dumps(auth, separators=(",", ":")), row["id"]],
        )


class Migration(migrations.Migration):
    dependencies = [("models", "0047_request_country")]

    operations = [
        ops.CreateModel(
            name="SsoConnection",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                (
                    "id",
                    fields.CharField(
                        primary_key=True,
                        default=new_ulid,
                        unique=True,
                        db_index=True,
                        max_length=26,
                    ),
                ),
                ("env", fields.CharField(db_index=True, max_length=63)),
                (
                    "organization",
                    fields.ForeignKeyField(
                        "models.Organization",
                        source_field="organization_id",
                        db_constraint=True,
                        to_field="id",
                        related_name="sso_connections",
                        on_delete=OnDelete.CASCADE,
                        null=True,
                    ),
                ),
                ("name", fields.CharField(max_length=63)),
                ("type", fields.CharField(max_length=8)),
                ("settings", AnyJSONField(default=dict, **_json)),
                ("enabled", fields.BooleanField(default=False)),
                ("trust_email", fields.BooleanField(default=True)),
                ("default_role", fields.CharField(default="member", max_length=63)),
                ("groups_attribute", fields.CharField(default="", max_length=255)),
                ("role_mapping", AnyJSONField(default=dict, **_json)),
                ("required", fields.BooleanField(default=False)),
            ],
            options={
                "table": "akz_sso_connections",
                "app": "models",
                "unique_together": (("env", "name"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
        ops.RunPython(move_connections),
    ]
