"""Capture and restore an environment's definitions (used by backups)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date, datetime
from typing import Any

from pawabase_server.db.models import (
    Bucket,
    CodeFile,
    Environment,
    EventSubscription,
    Flow,
    InboundHook,
    MailTemplate,
    PolicyDef,
    Resource,
    RouteDef,
    Schedule,
    SchemaDef,
    TransformerDef,
    WebhookEndpoint,
)

DEFINITIONS: dict[str, tuple[type, tuple[str, ...]]] = {
    "resources": (
        Resource,
        (
            "id",
            "name",
            "description",
            "table",
            "primary_key",
            "id_type",
            "fields_",
            "operations",
            "relations",
            "transformer",
            "cache_ttl",
            "rate_limit",
            "events",
            "realtime",
            "capture",
            "timestamps",
            "owner_field",
            "indexes",
            "tags",
        ),
    ),
    "routes": (
        RouteDef,
        (
            "id",
            "name",
            "description",
            "method",
            "path",
            "policy",
            "input_fields",
            "input_schema",
            "response_schema",
            "transformer",
            "handler_type",
            "handler",
            "rate_limit",
            "cache_ttl",
            "tags",
            "enabled",
        ),
    ),
    "flows": (
        Flow,
        ("id", "name", "description", "definition", "enabled", "timeout", "record_runs", "tags"),
    ),
    "code_files": (CodeFile, ("id", "name", "description", "source")),
    "schemas": (SchemaDef, ("id", "name", "description", "fields_")),
    "transformers": (TransformerDef, ("id", "name", "description", "definition")),
    "policies": (PolicyDef, ("id", "name", "description", "condition")),
    "buckets": (
        Bucket,
        (
            "id",
            "name",
            "description",
            "public",
            "read_policy",
            "write_policy",
            "accepts",
            "max_bytes",
            "signed_uploads",
            "signed_downloads",
            "list_policy",
            "update_policy",
            "delete_policy",
            "transforms",
            "cache_max_age",
        ),
    ),
    "mail_templates": (
        MailTemplate,
        (
            "id",
            "name",
            "description",
            "subject",
            "preheader",
            "html",
            "text",
            "design",
            "draft",
            "status",
            "category",
            "tags",
            "folder",
            "favorite",
            "variables",
        ),
    ),
    "subscriptions": (
        EventSubscription,
        ("id", "name", "description", "event", "target_type", "target", "condition", "enabled"),
    ),
    "webhooks": (
        WebhookEndpoint,
        (
            "id",
            "name",
            "description",
            "url",
            "events",
            "secret_ciphertext",
            "headers",
            "enabled",
            "max_attempts",
        ),
    ),
    "inbound_hooks": (
        InboundHook,
        (
            "id",
            "name",
            "description",
            "slug",
            "verification",
            "signature_header",
            "secret_ciphertext",
            "target_type",
            "target",
            "enabled",
            "received",
            "last_received_at",
        ),
    ),
    "schedules": (
        Schedule,
        (
            "id",
            "name",
            "description",
            "cron",
            "interval_seconds",
            "target_type",
            "target",
            "payload",
            "enabled",
            "last_run_at",
            "last_status",
            "run_count",
            "timezone",
            "overlap",
            "catch_up",
        ),
    ),
}


def _json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


async def snapshot_environment(environment: Environment) -> dict[str, Any]:
    """Capture every executable definition, excluding data and credentials."""
    result: dict[str, Any] = {"format": 1, "definitions": {}}
    rows = await asyncio.gather(
        *(model.filter(environment_id=environment.id).all() for model, _ in DEFINITIONS.values())
    )
    for (kind, (_model, columns)), instances in zip(DEFINITIONS.items(), rows, strict=True):
        result["definitions"][kind] = [
            {column: _json_value(getattr(instance, column)) for column in columns}
            for instance in instances
        ]
    return result


async def apply_snapshot(environment: Environment, snapshot: dict[str, Any]) -> None:
    """Replace the live definition tree with an explicitly merged snapshot.

    This is intentionally only called by an explicit branch merge. It never
    runs while saving a definition in a feature branch.
    """
    definitions = snapshot.get("definitions") or {}
    for kind, (model, columns) in DEFINITIONS.items():
        await model.filter(environment_id=environment.id).delete()
        for source in definitions.get(kind, []):
            values = {
                key: _json_value(source.get(key))
                for key in columns
                if key != "id" and key in source
            }
            await model.create(environment=environment, **values)


def snapshot_checksum(snapshot: dict[str, Any]) -> str:
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()
