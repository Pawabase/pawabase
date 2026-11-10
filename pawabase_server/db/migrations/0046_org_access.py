"""Organizations get roles of their own: roles with permissions, a permission catalog, claimed email domains, security
settings, seats, suspension, team roles and an activity log."""

import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

_json = {"encoder": functools.partial(dumps, separators=(",", ":")), "decoder": loads}


def _pk():
    return fields.CharField(
        primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26
    )


def _stamps():
    return [
        ("created_at", CreatedAtField()),
        ("updated_at", UpdatedAtField()),
        ("deleted_at", SoftDeleteField(null=True)),
    ]


def _org_fk(related_name, *, null=False):
    return fields.ForeignKeyField(
        "models.Organization",
        source_field="organization_id",
        db_constraint=True,
        to_field="id",
        related_name=related_name,
        on_delete=OnDelete.CASCADE,
        null=null,
    )


class Migration(migrations.Migration):
    dependencies = [("models", "0045_flow_tags")]

    operations = [
        # Organizations: existing rows get the defaults before the columns become NOT NULL.
        ops.AddField(
            model_name="Organization", name="app_metadata", field=AnyJSONField(null=True, **_json)
        ),
        ops.AddField(
            model_name="Organization", name="require_mfa", field=fields.BooleanField(null=True)
        ),
        ops.AddField(
            model_name="Organization", name="max_members", field=fields.IntField(null=True)
        ),
        ops.AddField(
            model_name="Organization",
            name="suspended_at",
            field=fields.DatetimeField(null=True, auto_now=False, auto_now_add=False),
        ),
        ops.RunSQL(
            "UPDATE akz_organizations SET app_metadata = '{}' WHERE app_metadata IS NULL;"
            " UPDATE akz_organizations SET require_mfa = FALSE WHERE require_mfa IS NULL"
        ),
        ops.AlterField(
            model_name="Organization",
            name="app_metadata",
            field=AnyJSONField(default=dict, **_json),
        ),
        ops.AlterField(
            model_name="Organization", name="require_mfa", field=fields.BooleanField(default=False)
        ),
        # Teams: a description, and a role their members gain.
        ops.AddField(
            model_name="Team", name="description", field=fields.CharField(null=True, max_length=500)
        ),
        ops.AddField(
            model_name="Team", name="role", field=fields.CharField(null=True, max_length=63)
        ),
        ops.RunSQL("UPDATE akz_teams SET description = '' WHERE description IS NULL"),
        ops.AlterField(
            model_name="Team",
            name="description",
            field=fields.CharField(default="", max_length=500),
        ),
        ops.CreateModel(
            name="OrgRole",
            fields=[
                *_stamps(),
                ("id", _pk()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("organization", _org_fk("roles", null=True)),
                ("key", fields.CharField(max_length=63)),
                ("name", fields.CharField(max_length=120)),
                ("description", fields.CharField(default="", max_length=500)),
                ("permissions", AnyJSONField(default=list, **_json)),
            ],
            options={
                "table": "akz_org_roles",
                "app": "models",
                "unique_together": (("env", "organization", "key"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
        ops.CreateModel(
            name="OrgPermission",
            fields=[
                *_stamps(),
                ("id", _pk()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("key", fields.CharField(max_length=100)),
                ("description", fields.CharField(default="", max_length=500)),
            ],
            options={
                "table": "akz_org_permissions",
                "app": "models",
                "unique_together": (("env", "key"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
        ops.CreateModel(
            name="OrgDomain",
            fields=[
                *_stamps(),
                ("id", _pk()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("organization", _org_fk("domains")),
                ("domain", fields.CharField(db_index=True, max_length=253)),
                ("token", fields.CharField(max_length=64)),
                (
                    "verified_at",
                    fields.DatetimeField(null=True, auto_now=False, auto_now_add=False),
                ),
                ("join", fields.CharField(default="off", max_length=16)),
                ("role", fields.CharField(default="member", max_length=63)),
            ],
            options={
                "table": "akz_org_domains",
                "app": "models",
                "unique_together": (("organization", "domain"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
        ops.CreateModel(
            name="OrgAuditEvent",
            fields=[
                *_stamps(),
                ("id", _pk()),
                ("organization", _org_fk("audit_events")),
                ("actor", fields.CharField(max_length=64)),
                ("actor_email", fields.CharField(null=True, max_length=255)),
                ("action", fields.CharField(max_length=64)),
                ("target", fields.CharField(null=True, max_length=255)),
                ("data", AnyJSONField(default=dict, **_json)),
            ],
            options={"table": "akz_org_audit", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
