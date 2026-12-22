"""JSON Schemas inferred from real response bodies.

Hand-written handlers return plain dictionaries, so there is no model to read a schema from.  The contract generator replays the API,
collects the bodies it answers with, and this module folds them into one schema: a key present in every sample is required, a key in
some is optional, ``null`` beside a value makes it nullable, and shapes that differ become ``anyOf``.  Examples are the richest sample,
cleaned of secrets and trimmed.
"""

from __future__ import annotations

import copy
import re
from typing import Any

#: A whole API key (not just its short prefix): secret, publishable, machine or user keys.
FULL_KEY_RE = re.compile(r"^(pb_sk_|pb_pk_|pbm_|pbu_|pbce_|pbcn_)[A-Za-z0-9_-]{24,}$")
ULID_RE = re.compile(r"^[0-7][0-9A-HJKMNP-TV-Za-hjkmnp-tv-z]{25}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
URL_RE = re.compile(r"^https?://\S+$")
FOREIGN_EMAIL = re.compile(
    r"\b([A-Za-z0-9._+-]+)@(?!example\.com\b)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
)
SECRET_KEY = re.compile(
    r"(secret|password|passwd|token|api_?key|signature|authorization|private|credential|hash|otp|code_verifier)",
    re.I,
)
SAFE_BOOL_KEYS = re.compile(
    r"^(has_|is_|can_|requires_|configured|enabled|mfa_|.*_enabled$|.*_configured$|.*_set$)"
)
MAX_KEYS_BEFORE_MAP = 30
MAX_ARRAY_EXAMPLES = 2
MAX_STRING = 160
MAX_DEPTH = 7

#: Plain-language descriptions of fields that mean the same thing everywhere.
COMMON_FIELDS = {
    "id": "Unique identifier.",
    "created_at": "When it was created (UTC).",
    "updated_at": "When it was last changed (UTC).",
    "deleted_at": "When it was deleted, if it was.",
    "name": "The name.",
    "description": "A description.",
    "email": "Email address.",
    "status": "Current status.",
    "env": "The environment name.",
    "environment": "The environment name.",
    "enabled": "Whether it is switched on.",
    "total": "Total number of matching items.",
    "count": "Number of items.",
    "page": "Page number, starting at 1.",
    "per_page": "Items per page.",
    "limit": "Maximum number of items returned.",
    "offset": "Number of items skipped.",
    "data": "The items.",
    "message": "A human-readable message.",
    "ok": "Whether the operation succeeded.",
    "request_id": "Identifier to quote when contacting support.",
    "expires_at": "When it stops being valid.",
    "last_used_at": "When it was last used (UTC).",
    "scopes": "The scopes it grants.",
    "roles": "Role names.",
    "permissions": "Permission names.",
    "metadata": "Free-form metadata attached by the application.",
    "user_id": "The user's id.",
    "access_token": "Signed JWT to send as `Authorization: Bearer <token>`.",
    "refresh_token": "Single-use token that exchanges for a new access token.",
    "expires_in": "Seconds until the access token expires.",
    "token_type": "Always `bearer`.",
}


def schema_of(value: Any, depth: int = 0) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return _string_schema(value)
    if depth >= MAX_DEPTH:
        return {}
    if isinstance(value, list):
        schema: dict[str, Any] = {"type": "array"}
        if value:
            items = schema_of(value[0], depth + 1)
            for item in value[1:50]:
                items = merge(items, schema_of(item, depth + 1))
            schema["items"] = items
        return schema
    if isinstance(value, dict):
        keys = list(value)
        if len(keys) > MAX_KEYS_BEFORE_MAP or (
            len(keys) > 3 and all(ULID_RE.match(k) or UUID_RE.match(k) for k in keys)
        ):
            values = [schema_of(v, depth + 1) for v in value.values()]
            merged = values[0]
            for other in values[1:]:
                merged = merge(merged, other)
            return {"type": "object", "additionalProperties": merged}
        return {
            "type": "object",
            "properties": {key: schema_of(sub, depth + 1) for key, sub in value.items()},
            "required": keys,
        }
    return {}


def _string_schema(value: str) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string"}
    if DATETIME_RE.match(value):
        schema["format"] = "date-time"
    elif DATE_RE.match(value):
        schema["format"] = "date"
    elif UUID_RE.match(value):
        schema["format"] = "uuid"
    elif EMAIL_RE.match(value):
        schema["format"] = "email"
    elif URL_RE.match(value):
        schema["format"] = "uri"
    return schema


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    if schema.get("anyOf") and any(option.get("type") == "null" for option in schema["anyOf"]):
        return schema
    return {"anyOf": [schema, {"type": "null"}]}


def _split_null(schema: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    if schema.get("type") == "null":
        return None, True
    options = schema.get("anyOf")
    if options and any(option.get("type") == "null" for option in options):
        rest = [option for option in options if option.get("type") != "null"]
        return (rest[0] if len(rest) == 1 else {"anyOf": rest}), True
    return schema, False


def merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """The schema both *a* and *b* satisfy."""
    if a == b:
        return a
    a_core, a_null = _split_null(a)
    b_core, b_null = _split_null(b)
    nullable = a_null or b_null
    if a_core is None and b_core is None:
        return {"type": "null"}
    if a_core is None:
        return _nullable(b_core) if b_core is not None else a
    if b_core is None:
        return _nullable(a_core)
    core = _merge_core(a_core, b_core)
    return _nullable(core) if nullable else core


def _merge_core(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    if a == b:
        return a
    ta, tb = a.get("type"), b.get("type")
    if ta == tb == "object":
        if "additionalProperties" in a or "additionalProperties" in b:
            values = [x.get("additionalProperties") for x in (a, b) if "additionalProperties" in x]
            merged = values[0]
            for other in values[1:]:
                merged = merge(merged, other)
            for x in (a, b):
                for sub in (x.get("properties") or {}).values():
                    merged = merge(merged, sub)
            return {"type": "object", "additionalProperties": merged}
        pa, pb = a.get("properties", {}), b.get("properties", {})
        properties: dict[str, Any] = {}
        for key in [*pa, *(k for k in pb if k not in pa)]:
            if key in pa and key in pb:
                properties[key] = merge(pa[key], pb[key])
            else:
                properties[key] = pa[key] if key in pa else pb[key]
        required = [
            key
            for key in properties
            if key in a.get("required", []) and key in b.get("required", [])
        ]
        result: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            result["required"] = required
        return result
    if ta == tb == "array":
        if "items" in a and "items" in b:
            return {"type": "array", "items": merge(a["items"], b["items"])}
        return {
            "type": "array",
            **(
                {"items": a["items"]}
                if "items" in a
                else {"items": b["items"]}
                if "items" in b
                else {}
            ),
        }
    if ta == tb == "string":
        if a.get("format") == b.get("format"):
            return a
        return {"type": "string"}
    if {ta, tb} == {"integer", "number"}:
        return {"type": "number"}
    options: list[dict[str, Any]] = []
    for part in (a, b):
        for option in part.get("anyOf", [part]):
            if option not in options:
                options.append(option)
    return {"anyOf": options}


def infer(values: list[Any]) -> dict[str, Any]:
    schema = schema_of(values[0])
    for value in values[1:]:
        schema = merge(schema, schema_of(value))
    return describe(schema)


def describe(schema: Any, key: str | None = None) -> Any:
    """Add a plain-language description to the fields that mean the same everywhere."""
    if not isinstance(schema, dict):
        return schema
    if (
        key
        and key in COMMON_FIELDS
        and "description" not in schema
        and "anyOf" not in schema
        or key
        and key in COMMON_FIELDS
        and "anyOf" in schema
        and "description" not in schema
    ):
        schema = {**schema, "description": COMMON_FIELDS[key]}
    if isinstance(schema.get("properties"), dict):
        schema = {
            **schema,
            "properties": {k: describe(v, k) for k, v in schema["properties"].items()},
        }
    if isinstance(schema.get("items"), dict):
        schema = {**schema, "items": describe(schema["items"])}
    if isinstance(schema.get("additionalProperties"), dict):
        schema = {**schema, "additionalProperties": describe(schema["additionalProperties"])}
    if isinstance(schema.get("anyOf"), list):
        schema = {**schema, "anyOf": [describe(option) for option in schema["anyOf"]]}
    return schema


# ── examples ───────────────────────────────────────────────────────────────


def clean_example(value: Any, key: str | None = None, depth: int = 0) -> Any:
    """A sample body made safe and short enough to publish as documentation."""
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, dict):
        return {k: clean_example(v, k, depth + 1) for k, v in list(value.items())[:60]}
    if isinstance(value, list):
        return [clean_example(item, key, depth + 1) for item in value[:MAX_ARRAY_EXAMPLES]]
    if isinstance(value, str):
        if (
            key
            and SECRET_KEY.search(key)
            and not SAFE_BOOL_KEYS.match(key)
            and not key.endswith(("_type", "_url", "_at", "_in"))
        ):
            return _placeholder(key, value)
        if "/tmp" in value or "pytest" in value or "/var/folders" in value or "/private/" in value:
            return "…"
        if value == "sqlite":
            return "postgresql"
        if value.startswith("sqlite_autoindex_"):
            return value.removeprefix("sqlite_autoindex_").removesuffix("_1") + "_key"
        if value.startswith("eyJ"):
            return "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example.signature"
        whole_key = FULL_KEY_RE.match(value)
        if whole_key:  # a key shown once on creation, whatever its field is called
            return f"{whole_key.group(1)}example_key_shown_once"
        value = re.sub(r"(token|sig|signature)=[^&\s]+", r"\1=…", value).replace(
            "http://gateway.test", "https://api.example.com"
        )
        value = FOREIGN_EMAIL.sub(r"\1@example.com", value)
        if len(value) > MAX_STRING:
            return value[:MAX_STRING] + "…"
        return value
    return value


def _placeholder(key: str, value: str) -> str:
    lowered = key.lower()
    if "refresh" in lowered:
        return "rt_7d1f0c9b2a4e4c5f9d3e"
    if lowered.endswith("token") or "token" in lowered or "jwt" in lowered:
        return "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example.signature"
    if "hash" in lowered:
        return "$argon2id$v=19$m=65536,t=3,p=4$…"
    if "signature" in lowered:
        return "sha256=3a7bd3e2360a3d29eea436fcfb7e44c735d117c42d1c1835420b6b9942dd4f1b"
    if "key" in lowered:
        return "sk_live_example_key_shown_once"
    return "••••••••"


def richness(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + sum(richness(v) for v in value.values())
    if isinstance(value, list):
        return 1 + sum(richness(v) for v in value[:3])
    return 1


def best_example(values: list[Any]) -> Any:
    return clean_example(copy.deepcopy(max(values, key=richness)))
