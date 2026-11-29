"""Copying definitions between environments (development → production)."""

from __future__ import annotations

from typing import Any

from pawabase_server.core.crypto import SecretBox
from pawabase_server.core.records import upsert
from pawabase_server.db.models import (
    Agent,
    Bucket,
    CodeFile,
    Connection,
    Environment,
    EventSubscription,
    Flow,
    InboundHook,
    KnowledgeBase,
    MailTemplate,
    PolicyDef,
    Resource,
    RouteDef,
    Schedule,
    SchemaDef,
    SchemaMigration,
    TransformerDef,
    WebhookEndpoint,
)
from pawabase_server.db.models.agents import KNOWLEDGE_TAG

#: Kind name → (model, natural key fields). Secrets and keys are never copied:
#: they belong to the environment they were created in.
KINDS: dict[str, tuple[Any, tuple[str, ...]]] = {
    "schemas": (SchemaDef, ("name",)),
    "transformers": (TransformerDef, ("name",)),
    "policies": (PolicyDef, ("name",)),
    "resources": (Resource, ("name",)),
    "routes": (RouteDef, ("method", "path")),
    "flows": (Flow, ("name",)),
    "buckets": (Bucket, ("name",)),
    "mail_templates": (MailTemplate, ("name",)),
    "subscriptions": (EventSubscription, ("name",)),
    "webhooks": (WebhookEndpoint, ("name",)),
    "inbound_hooks": (InboundHook, ("slug",)),
    "schedules": (Schedule, ("name",)),
    "code_files": (CodeFile, ("name",)),
    "connections": (Connection, ("name",)),
    "knowledge_bases": (KnowledgeBase, ("name",)),
    "agents": (Agent, ("name",)),
}

SKIP = {
    "id",
    "environment_id",
    "created_at",
    "updated_at",
    "deleted_at",
    "received",
    "last_received_at",
    "last_run_at",
    "last_status",
    "run_count",
}


async def deleted_resource_names(source: Environment) -> set[str]:
    """Resources whose latest table migration deliberately dropped their table."""
    names: set[str] = set()
    for item in await Resource.filter(environment_id=source.id):
        latest = (
            await SchemaMigration.filter(env=source.name, resource=item.name)
            .order_by("-number")
            .first()
        )
        if (
            latest is not None
            and latest.status == "applied"
            and any(change.get("op") == "drop_table" for change in (latest.changes or []))
        ):
            names.add(item.name)
    return names


async def create_tables(
    platform: Any,
    target: Environment,
    *,
    actor: str | None,
) -> dict[str, Any]:
    """Make the tables for every resource copied into *target*, so a new environment has them (empty) as well as the definitions.

    Returns how many were made and the resources whose table could not be, with why: the environment is still usable and Studio's
    Tables page offers to apply them.
    """
    from pawabase_server.data import schema as table_schema
    from pawabase_server.data.sql import SqlError
    from pawabase_server.data.store import ResourceSpec

    source = await (await platform.envs.get(target.name)).source()
    made, failed = 0, []
    for item in await Resource.filter(environment_id=target.id):
        try:
            spec = ResourceSpec.from_model(item)
            report = await table_schema.status(target.name, source, spec)
            initial = [
                change["id"] for change in report["changes"] if change["op"] == "create_table"
            ]
            migration = (
                await table_schema.apply(
                    target.name,
                    source,
                    spec,
                    select=initial,
                    actor=actor,
                    origin="initial",
                    detect_renames=False,
                )
                if initial
                else None
            )
            made += 1 if migration else 0
        except (table_schema.SchemaError, SqlError) as exc:
            failed.append({"resource": item.name, "error": str(exc)})
    return {"created": made, "failed": failed}


def kinds_for(include: list[str] | None) -> list[str] | None:
    """Kind names as the API and Studio spell them (``mail-templates`` or ``mail_templates``)."""
    return None if include is None else [name.replace("-", "_") for name in include]


def _values(item: Any, model: Any) -> dict[str, Any]:
    """The definition's own columns by attribute name: ``fields_`` is stored in a column called ``fields``, so test the column."""
    fields = model._meta.fields_map
    return {
        name: getattr(item, name)
        for name, field in fields.items()
        if name != "environment"
        and name not in SKIP
        and (getattr(field, "source_field", None) or name) in model._meta.db_fields
    }


async def diff_definitions(
    source: Environment, target: Environment, *, include: list[str] | None = None
) -> dict[str, dict[str, Any]]:
    """What copying would do, per kind: names it would add, names it would change, and how many stay as they are."""
    result: dict[str, dict[str, Any]] = {}
    for kind, (model, natural) in KINDS.items():
        if include is not None and kind not in include:
            continue
        existing = {
            tuple(getattr(row, name) for name in natural): _values(row, model)
            for row in await model.filter(environment_id=target.id)
        }
        created: list[str] = []
        updated: list[str] = []
        same = 0
        for item in await model.filter(environment_id=source.id):
            values = _values(item, model)
            key = tuple(values[name] for name in natural)
            label = " ".join(str(part) for part in key)
            before = existing.get(key)
            if before is None:
                created.append(label)
                continue
            skip = {"secret_ciphertext", *natural}
            if {k: v for k, v in values.items() if k not in skip} == {
                k: v for k, v in before.items() if k not in skip
            }:
                same += 1
            else:
                updated.append(label)
        result[kind] = {"created": sorted(created), "updated": sorted(updated), "unchanged": same}
    return result


async def copy_definitions(
    source: Environment,
    target: Environment,
    *,
    include: list[str] | None = None,
    box: SecretBox | None = None,
    skip_resources: set[str] | None = None,
) -> dict[str, int]:
    """Upsert *source*'s definitions into *target*. Returns counts per kind.

    A webhook or inbound hook carries its signing secret as ciphertext. With a *box* it is
    re-sealed for *target*, because a value sealed for one environment does not open in another;
    without one it is copied as it is, which is only right for values sealed before environments
    had keys of their own.
    """
    counts: dict[str, int] = {}
    for kind, (model, natural) in KINDS.items():
        if include is not None and kind not in include:
            continue
        count = 0
        for item in await model.filter(environment_id=source.id):
            if kind == "resources" and (
                item.name in (skip_resources or set()) or KNOWLEDGE_TAG in (item.tags or [])
            ):
                continue  # a knowledge base makes its own table, the first time it's used
            values = _values(item, model)
            if box is not None and values.get("secret_ciphertext"):
                try:
                    values["secret_ciphertext"] = box.reseal(
                        values["secret_ciphertext"], source=source.name, target=target.name
                    )
                except Exception:  # unreadable under this master key: carry it over unchanged
                    pass
            lookup = {name: values.pop(name) for name in natural}
            await upsert(model, values, environment_id=target.id, **lookup)
            count += 1
        counts[kind] = count
    return counts
