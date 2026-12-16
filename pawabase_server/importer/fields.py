"""Column types and names, from a source's words into a Pawabase definition's.

Every function returns the field *and* what was given up, so the caller can say so; nothing is dropped silently.
"""

from __future__ import annotations

import re
from typing import Any

from pawabase_server.core.schemas import MAX_VECTOR_DIMENSIONS

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

#: Field names Pawabase manages itself on every resource.
RESERVED = {"id", "created_at", "updated_at", "legacy_id"}


def resource_name(raw: str, taken: set[str]) -> str:
    """A resource name (``^[a-z][a-z0-9_]{0,62}$``) for *raw*, not already in *taken*. Adds it to *taken*."""
    name = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_") or "table"
    if not name[0].isalpha():
        name = f"t_{name}"
    name = name[:63]
    base, n = name, 2
    while name in taken:
        suffix = f"_{n}"
        name = f"{base[: 63 - len(suffix)]}{suffix}"
        n += 1
    taken.add(name)
    return name


def bucket_name(raw: str, taken: set[str]) -> str:
    """A bucket name (``^[a-z0-9][a-z0-9-]{1,62}$``) for *raw*, not already in *taken*. Adds it to *taken*."""
    name = re.sub(r"[^a-z0-9-]+", "-", raw.strip().lower()).strip("-") or "files"
    if len(name) < 2:
        name = f"{name}-files"
    name = name[:63]
    base, n = name, 2
    while name in taken:
        suffix = f"-{n}"
        name = f"{base[: 63 - len(suffix)]}{suffix}"
        n += 1
    taken.add(name)
    return name


def field_name(raw: str) -> str | None:
    """*raw* when Pawabase can name a field so; None when it can't (the caller renames or reports)."""
    return raw if _IDENT.match(raw) else None


def safe_field_name(raw: str, taken: set[str]) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_") or "field"
    if not (name[0].isalpha() or name[0] == "_"):
        name = f"f_{name}"
    name = name[:63]
    base, n = name, 2
    while name in taken or name in RESERVED:
        suffix = f"_{n}"
        name = f"{base[: 63 - len(suffix)]}{suffix}"
        n += 1
    taken.add(name)
    return name


# ── Postgres (Supabase) ──────────────────────────────────────────────────────

_PG_SCALARS: dict[str, str] = {
    "uuid": "uuid",
    "text": "text",
    "citext": "string",
    "varchar": "string",
    "bpchar": "string",
    "char": "string",
    "name": "string",
    "int2": "integer",
    "int4": "integer",
    "int8": "integer",
    "oid": "integer",
    "numeric": "number",
    "float4": "number",
    "float8": "number",
    "money": "number",
    "bool": "boolean",
    "timestamptz": "datetime",
    "timestamp": "datetime",
    "date": "date",
    "json": "json",
    "jsonb": "json",
    "inet": "string",
    "cidr": "string",
    "macaddr": "string",
    "time": "string",
    "timetz": "string",
    "interval": "string",
    "bytea": "string",
}

#: Types kept as text that lose something on the way, and what to say about it.
_PG_LOSSY = {
    "bytea": "binary data is copied as base64 text",
    "interval": "intervals are copied as text (such as '1 day 02:00:00')",
    "time": "times of day are copied as text",
    "timetz": "times of day are copied as text",
    "money": "money is copied as a number, without its currency formatting",
}


def pg_field(
    name: str,
    udt: str,
    *,
    max_length: int | None = None,
    enum_labels: list[str] | None = None,
    vector_dims: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """The field for a Postgres column of type *udt* (``information_schema.columns.udt_name``), and what was given up.

    Returns ``(None, why)`` for a column that can't be kept (a ``tsvector``, a PostGIS geometry): Pawabase makes search
    and vectors its own way.
    """
    udt = udt.lower()
    if udt.startswith("_"):  # an array
        inner, lost = pg_field("item", udt[1:], enum_labels=enum_labels)
        if inner is None:
            return None, lost
        inner.pop("name", None)
        return {"name": name, "type": "array", "items": inner}, lost
    if enum_labels:
        return {"name": name, "type": "string", "enum": list(enum_labels)}, ""
    if udt == "vector":
        if vector_dims and 1 <= vector_dims <= MAX_VECTOR_DIMENSIONS:
            return {"name": name, "type": "vector", "dimensions": vector_dims}, ""
        return None, "a vector column without a known size can't be kept"
    if udt == "tsvector":
        return None, "full-text vectors are not copied: mark fields searchable in Pawabase instead"
    if udt in (
        "geometry",
        "geography",
        "point",
        "polygon",
        "line",
        "lseg",
        "box",
        "path",
        "circle",
    ):
        return {
            "name": name,
            "type": "json",
        }, "geometry is copied as JSON (GeoJSON when PostGIS gives it)"
    kind = _PG_SCALARS.get(udt)
    if kind is None:
        return {"name": name, "type": "string"}, f"type {udt} is copied as text"
    out: dict[str, Any] = {"name": name, "type": kind}
    if kind == "string" and max_length:
        out["max_length"] = int(max_length)
    return out, _PG_LOSSY.get(udt, "")


_PG_LITERAL = re.compile(r"^'((?:[^']|'')*)'(?:::[\w\s\".\[\]]+)?$")
_PG_NUMBER = re.compile(r"^\(?(-?\d+(?:\.\d+)?)\)?(?:::[\w\s]+)?$")


def pg_default(expression: str | None, kind: str) -> tuple[bool, Any]:
    """A column default as a value: ``(True, value)`` for a constant, ``(False, None)`` for an expression (``now()``,
    ``gen_random_uuid()``, a sequence), which Pawabase's own keys and timestamps take the place of or which is reported."""
    if expression is None:
        return False, None
    text = expression.strip()
    lowered = text.lower()
    if lowered in ("true", "false"):
        return True, lowered == "true"
    if lowered.startswith("null"):
        return False, None
    if m := _PG_LITERAL.match(text):
        value = m.group(1).replace("''", "'")
        if kind == "boolean":
            return True, value.lower() in ("t", "true", "1", "yes")
        if kind in ("integer", "number"):
            try:
                return True, int(value) if kind == "integer" else float(value)
            except ValueError:
                return False, None
        if kind == "json":
            return False, None
        return True, value
    if m := _PG_NUMBER.match(text):
        number = m.group(1)
        return True, float(number) if "." in number else int(number)
    return False, None


# ── Appwrite ─────────────────────────────────────────────────────────────────

_APPWRITE: dict[str, str] = {
    "string": "string",
    "varchar": "string",
    "text": "text",
    "mediumtext": "text",
    "longtext": "text",
    "integer": "integer",
    "bigint": "integer",
    "double": "number",
    "float": "number",
    "boolean": "boolean",
    "datetime": "datetime",
    "email": "email",
    "url": "url",
    "ip": "string",
    "enum": "string",
    "point": "json",
    "line": "json",
    "polygon": "json",
}

#: Strings longer than this become ``text`` (unbounded) rather than a bounded string.
_LONG_STRING = 16383


def appwrite_field(name: str, attribute: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The field for an Appwrite attribute (or TablesDB column), and what was given up. Relationships are handled by the
    reader (they become id columns), so they return ``(None, "relationship")``."""
    kind = str(attribute.get("type") or "string").lower()
    fmt = str(attribute.get("format") or "").lower()
    if kind == "relationship":
        return None, "relationship"
    if kind == "string" and fmt in ("email", "url", "ip", "enum"):
        kind = fmt
    base = _APPWRITE.get(kind)
    lost = ""
    if base is None:
        base, lost = "string", f"type {kind} is copied as text"
    item: dict[str, Any] = {"type": base}
    if base == "string":
        size = attribute.get("size")
        if isinstance(size, int) and size > _LONG_STRING:
            item = {"type": "text"}
        elif isinstance(size, int) and size > 0:
            item["max_length"] = size
    if kind == "enum" and attribute.get("elements"):
        item["enum"] = [str(e) for e in attribute["elements"]]
    if base in ("integer", "number"):
        for src, dst in (("min", "minimum"), ("max", "maximum")):
            value = attribute.get(src)
            # Appwrite reports the type's whole range when none was set: those bounds say nothing.
            if isinstance(value, (int, float)) and abs(value) < 9e15:
                item[dst] = value
    if kind in ("point", "line", "polygon"):
        lost = "geometry is copied as JSON"
    if attribute.get("array"):
        return {"name": name, "type": "array", "items": item}, lost
    out = {"name": name, **item}
    default = attribute.get("default")
    if default is not None and not isinstance(default, (dict, list)):
        out["default"] = default
    if attribute.get("required"):
        out["required"] = True
    return out, lost
