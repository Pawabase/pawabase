"""Realistic example values for JSON Schemas.

The API Explorer pre-fills request bodies and shows sample responses from these.  An example that reads like real data ("Ada Lovelace",
``ada@example.com``) is far more useful than ``"string"``, so values are chosen from the field's enum, format, constraints and finally its
name before falling back to the type.
"""

from __future__ import annotations

import copy
import re
from typing import Any

ULID = "01M5Y1G7AF0N78A9EP71BV68MT"
TIMESTAMP = "2026-10-27T09:30:00+00:00"
DATE = "2026-10-27"
UUID = "3f2b8c1e-5d4a-4e7b-9a60-1c2d3e4f5a6b"
MAX_DEPTH = 6

#: Example strings by what the field is called (exact name, then a suffix or fragment).
_BY_NAME: dict[str, Any] = {
    "id": ULID,
    "sku": "SKU-1001",
    "price": 19.99,
    "amount": 2500,
    "total": 49.5,
    "quantity": 2,
    "name": "Ada Lovelace",
    "first_name": "Ada",
    "last_name": "Lovelace",
    "full_name": "Ada Lovelace",
    "display_name": "Ada Lovelace",
    "username": "ada",
    "title": "Quarterly report",
    "description": "A short description.",
    "message": "Something worth knowing.",
    "slug": "quarterly-report",
    "status": "active",
    "kind": "standard",
    "type": "standard",
    "role": "member",
    "email": "ada@example.com",
    "phone": "+2348012345678",
    "url": "https://example.com/resource",
    "avatar_url": "https://example.com/avatar.png",
    "password": "correct-horse-battery-staple",
    "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example.signature",
    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example.signature",
    "refresh_token": "rt_7d1f0c9b2a4e4c5f9d3e",
    "key": "invoices/2026/1042.pdf",
    "secret": "whsec_example_secret",
    "currency": "USD",
    "country": "NG",
    "locale": "en",
    "timezone": "Africa/Lagos",
    "env": "production",
    "environment": "production",
    "bucket": "avatars",
    "path": "profile/ada.png",
    "city": "Lagos",
    "address": "12 Marina Road",
    "code": "ABC123",
    "reason": "Requested by the account owner.",
    "note": "Added during onboarding.",
    "notes": "Added during onboarding.",
    "org": "acme",
    "organization": "acme",
    "domain": "acme.com",
    "redirect_to": "https://app.example.com/welcome",
    "default_role": "member",
    "groups_attribute": "groups",
    "event": "order.created",
    "channel": "orders:42",
    "sql": "select id, status from orders where status = 'paid'",
    "table": "orders",
    "owner_field": "owner_id",
    "provider": "openai",
    "upstream": "gpt-4o-mini",
    "model": "assistant",
    "alias": "assistant",
    "fallback": "assistant-backup",
    "embedding_model": "embed",
    "metric": "cosine",
    "text": "How do refunds work?",
    "query": "How do refunds work?",
    "input": "Summarise my last order.",
    "thread": ULID,
    "to": "ada@example.com",
    "reply_to": "support@example.com",
    "html": "<p>Hello {{ user.name }}</p>",
    "template": "welcome",
    "cron": "0 9 * * 1",
    "copy_from": "production",
    "from_env": "staging",
    "host": "api.example.com",
    "hostname": "api.example.com",
    "audience": "https://api.example.com",
    "action": "signup",
    "profile": "billing-api",
    "current_password": "correct-horse-battery-staple",
    "client_secret": "pbm_example_secret_shown_once",
    "scope": "orders:read orders:write",
    "filename": "report.pdf",
    "content": "Thanks for your order.",
    "prefix": "invoices/",
    "queue": "default",
    "endpoint": "https://example.com/webhooks",
    "min_amount": "100",
    "max_amount": "500000",
    "before_start_flow": "check-cart",
    "confirm": "orders",
    # lists and mappings, by the field's name
    "permissions": ["orders:read", "orders:write"],
    "roles": ["editor"],
    "scopes": ["orders:read"],
    "tags": ["billing"],
    "events": ["order.created"],
    "recipients": ["ada@example.com"],
    "cc": ["finance@example.com"],
    "bcc": ["audit@example.com"],
    "ids": [ULID],
    "environments": ["staging"],
    "currencies": ["NGN"],
    "redirect_hosts": ["shop.example.com"],
    "knowledge": ["help-center"],
    "allowed_ips": ["192.0.2.0/24"],
    "allowed_routes": ["/rest/v1/orders"],
    "folders": ["invoices"],
    "role_mapping": {"Engineering": "admin", "Finance": "billing"},
}

#: Where a field's name means different things in different bodies: the example by the body's schema title, then field.
_BY_MODEL: dict[str, dict[str, Any]] = {
    "PromoteRequest": {"include": ["resources", "flows"]},
    "SnapshotBody": {"include": ["definitions", "settings"]},
    "SnapshotRestore": {"include": ["definitions"]},
    "SubscriptionBody": {"target": "notify-customer"},
    "InboundHookBody": {"target": "payment.received"},
    "ScheduleBody": {"target": "nightly-report"},
    "MoveBody": {"source": "invoices/2026/1042.pdf", "target": "invoices/2026/1042-paid.pdf"},
    "TextDocument": {
        "source": "help/refunds",
        "title": "Refunds",
        "text": "Refunds reach your card in 5 to 10 days.",
    },
    "SecretPut": {"value": "sk_test_4eC39HqLyjWDarjtT1zdp7dc"},
    "SecretRotate": {"value": "sk_test_4eC39HqLyjWDarjtT1zdp7dc"},
    "Condition": {"field": "country", "value": "NG"},
    "SearchBody": {"field": "embedding"},
    "SchemaBody": {"fields": [{"name": "title", "type": "string", "required": True}]},
    "ResourceBody": {
        "fields": [
            {"name": "title", "type": "string", "required": True},
            {"name": "enrolled", "type": "integer", "default": 0},
        ]
    },
    "RouteBody": {
        "input_schema": "order-input",
        "response_schema": "order",
        "handler": "place-order",
    },
    "BucketBody": {"accepts": ["image/*", "application/pdf"]},
    "PreviewCreate": {"ref": "pr-42"},
    "ChannelBody": {
        "pattern": "orders:*",
        "subscribe": "authenticated",
        "publish": "authenticated",
    },
    "ChannelPatch": {"subscribe": "authenticated", "publish": "authenticated"},
    "RunBody": {"entry": "start"},
    "ReplayBody": {"job": "mail.send"},
    "InvalidateBody": {"resources": ["orders"]},
    "ConnectionBody": {"password_secret": "DB_PASSWORD"},
    "IncidentBody": {"components": ["API", "Dashboard"]},
    "AdminDomain": {"join": "suggest"},
    "AdminDomainUpdate": {"join": "suggest"},
    "OrgDomainBody": {"join": "suggest"},
    "OrgDomainUpdate": {"join": "suggest"},
}


def _name_example(name: str | None) -> Any:
    if not name:
        return None
    key = name.lower()
    if key in _BY_NAME:
        return _BY_NAME[key]
    for suffix, value in (
        ("_email", "ada@example.com"),
        ("_url", "https://example.com/resource"),
        ("_phone", "+2348012345678"),
        ("_name", "Ada Lovelace"),
        ("_at", TIMESTAMP),
        ("_on", DATE),
        ("_id", ULID),
        ("_token", "tok_7d1f0c9b2a4e4c5f9d3e"),
    ):
        if key.endswith(suffix):
            return value
    return None


def resolve(document: dict[str, Any], schema: Any) -> Any:
    """Follow ``$ref`` links inside *document*."""
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 20:
        node: Any = document
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = (
                node.get(part.replace("~1", "/").replace("~0", "~"), {})
                if isinstance(node, dict)
                else {}
            )
        schema = {**node, **{k: v for k, v in schema.items() if k != "$ref"}} if node else {}
        seen += 1
    return schema if isinstance(schema, dict) else {}


def _number(schema: dict[str, Any], integer: bool) -> int | float:
    low = schema.get("minimum", schema.get("exclusiveMinimum"))
    high = schema.get("maximum", schema.get("exclusiveMaximum"))
    if low is not None and high is not None:
        value = low if low >= 1 else min(max(low, 1), high)
    elif low is not None:
        value = max(low, 1) if low <= 1 else low
    elif high is not None:
        value = min(high, 10)
    else:
        value = 10 if integer else 9.5
    return int(value) if integer else float(value)


def _string(schema: dict[str, Any], name: str | None) -> str:
    fmt = schema.get("format")
    pattern = schema.get("pattern", "")
    if fmt == "email":
        return "ada@example.com"
    if fmt == "date-time":
        return TIMESTAMP
    if fmt == "date":
        return DATE
    if fmt == "time":
        return "09:30:00"
    if fmt == "uuid":
        return UUID
    if fmt in ("uri", "url"):
        return "https://example.com/resource"
    if fmt == "binary":
        return "(binary)"
    if "0-7" in pattern and "26" in pattern:
        return ULID
    if "@" in pattern:
        return "ada@example.com"
    named = _name_example(name)
    value = named if isinstance(named, str) else "example"
    max_length = schema.get("maxLength")
    if max_length is not None and len(value) > max_length:
        value = value[:max_length]
    min_length = schema.get("minLength")
    if min_length is not None and len(value) < min_length:
        value = (value + "x" * min_length)[:min_length]
    if pattern and not _matches(pattern, value):
        value = _matching(pattern, value, min_length, max_length)
    return value


def _matches(pattern: str, value: str) -> bool:
    try:
        return re.search(pattern, value) is not None
    except re.error:
        return True


#: Plausible values tried, in order, when a field's pattern rejects the first guess.
_CANDIDATES = (
    "billing",
    "orders",
    "order_notes",
    "order-notes",
    "orders1",
    "Example",
    "ExampleName",
    "example.com",
    "api.example.com",
    "/orders/{id}",
    "v2",
    "192.0.2.1",
    "ex",
    "ab",
    "12345",
    "A1",
)


def _matching(pattern: str, fallback: str, min_length: int | None, max_length: int | None) -> str:
    for candidate in _CANDIDATES:
        if min_length is not None and len(candidate) < min_length:
            candidate = (candidate + "x" * min_length)[:min_length]
        if max_length is not None and len(candidate) > max_length:
            continue
        if _matches(pattern, candidate):
            return candidate
    return fallback


def example_for(
    document: dict[str, Any],
    schema: Any,
    name: str | None = None,
    *,
    depth: int = 0,
    required_only: bool = False,
) -> Any:
    """A representative value for *schema*.

    ``required_only`` leaves optional properties out, which is what a minimal valid request body looks like.
    """
    schema = resolve(document, schema)
    if depth > MAX_DEPTH or not schema:
        return {} if depth <= MAX_DEPTH and not schema else None
    if "example" in schema:
        return copy.deepcopy(schema["example"])
    if schema.get("examples"):
        return copy.deepcopy(schema["examples"][0])
    if "const" in schema:
        return schema["const"]
    if "default" in schema and schema["default"] is not None:
        return copy.deepcopy(schema["default"])
    if schema.get("enum"):
        return schema["enum"][0]
    for combiner in ("oneOf", "anyOf"):
        if schema.get(combiner):
            options = [resolve(document, option) for option in schema[combiner]]
            concrete = [option for option in options if option.get("type") != "null"] or options
            return example_for(
                document, concrete[0], name, depth=depth + 1, required_only=required_only
            )
    if schema.get("allOf"):
        merged: dict[str, Any] = {}
        for part in schema["allOf"]:
            value = example_for(document, part, name, depth=depth + 1, required_only=required_only)
            if isinstance(value, dict):
                merged.update(value)
        return merged
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((item for item in kind if item != "null"), None)
    named = _name_example(name)
    if (kind == "array" and isinstance(named, list)) or (
        kind == "object" and not schema.get("properties") and isinstance(named, dict)
    ):
        return copy.deepcopy(named)
    if kind == "object" or "properties" in schema:
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        result: dict[str, Any] = {}
        for key, sub in properties.items():
            if required_only and key not in required:
                continue
            if resolve(document, sub).get("readOnly") and required_only:
                continue
            chosen = _BY_MODEL.get(str(schema.get("title") or ""), {})
            if key in chosen:
                result[key] = copy.deepcopy(chosen[key])
                continue
            result[key] = example_for(
                document, sub, key, depth=depth + 1, required_only=required_only
            )
        if not properties and isinstance(schema.get("additionalProperties"), dict):
            result["key"] = example_for(
                document, schema["additionalProperties"], "key", depth=depth + 1
            )
        return result
    if kind == "array":
        items = schema.get("items")
        return (
            [example_for(document, items, name, depth=depth + 1, required_only=required_only)]
            if items
            else []
        )
    if kind in ("integer", "number"):
        hinted = _name_example(name)
        low, high = schema.get("minimum"), schema.get("maximum")
        in_range = (low is None or (hinted or 0) >= low) and (high is None or (hinted or 0) <= high)
        if isinstance(hinted, (int, float)) and not isinstance(hinted, bool) and in_range:
            return int(hinted) if kind == "integer" else float(hinted)
        return _number(schema, kind == "integer")
    if kind == "boolean":
        return True
    if kind == "null":
        return None
    named = _name_example(name)
    if kind == "string" or kind is None:
        return _string(schema, name) if kind == "string" else (named if named is not None else {})
    return None
