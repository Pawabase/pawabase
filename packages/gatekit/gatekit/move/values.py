"""A value from a SQLite file as the text Postgres reads for a column's type, and the one form both sides are compared in."""

from __future__ import annotations

import datetime as dt
import json
import re
import struct
import uuid
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any

INTEGERS = {"smallint": 2**15, "integer": 2**31, "bigint": 2**63}
FLOATS = ("double precision", "real")
JSON = ("json", "jsonb")
_LENGTH = re.compile(r"^(?:character varying|varchar|character|char)\((\d+)\)$", re.IGNORECASE)
#: What a SQLite column was declared as, in the names Postgres uses. A service's own tables are declared with the same words on both.
_NAMES = {
    "int": "integer", "varchar": "character varying", "char": "character", "timestamptz": "timestamp with time zone", "timestamp": "timestamp with time zone",
    "datetime": "timestamp with time zone", "bool": "boolean", "double": "double precision", "float": "double precision", "decimal": "numeric", "blob": "bytea",
}  # fmt: skip


class Unfit(ValueError):
    """A value the column's type does not take."""


@lru_cache(maxsize=1024)
def base(kind: str) -> str:
    """``character varying(26)`` without its length, by the name Postgres gives it."""
    name = re.sub(r"\(.*?\)", "", kind).strip().lower()
    return _NAMES.get(name, name)


def longest(kind: str) -> int | None:
    found = _LENGTH.match(kind.strip())
    return int(found[1]) if found else None


@lru_cache(maxsize=4096)  # a row's two times are often the same one, and each is read once to write it and once to compare it
def _moment(text: str) -> str:
    text = text.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    if len(text) > 10 and text[-3] in "+-":  # Postgres writes +00
        text += ":00"
    found = dt.datetime.fromisoformat(text)
    return (found.replace(tzinfo=dt.UTC) if found.tzinfo is None else found.astimezone(dt.UTC)).isoformat()


def as_text(value: Any, kind: str) -> str | None:
    """*value* as Postgres reads it for a column of type *kind*. Raises :class:`Unfit`."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):  # what Postgres keeps in one column and SQLite in several
        return "{" + ",".join(str(int(item or 0)) for item in value) + "}"
    name = base(kind)
    try:
        if name == "bytea":
            return "\\x" + (value if isinstance(value, bytes) else str(value).encode()).hex()
        if isinstance(value, bytes):
            value = value.decode()
        if name in INTEGERS:
            number = int(value) if not isinstance(value, float) or value.is_integer() else None
            if number is None or not -INTEGERS[name] <= number < INTEGERS[name]:
                raise ValueError
            return str(number)
        if name in FLOATS:
            return repr(float(value))
        if name == "numeric":
            return str(Decimal(str(value)))
        if name == "boolean":
            return {"0": "false", "1": "true", "false": "false", "true": "true"}[str(value).lower()]
        if name == "timestamp with time zone":
            return _moment(str(value))
        if name == "date":
            return dt.date.fromisoformat(str(value)[:10]).isoformat()
        if name == "uuid":
            return str(uuid.UUID(str(value)))
        text = str(value)
        if name in JSON:
            json.loads(text)
            if "\\u0000" in text:
                raise ValueError
        if "\x00" in text:
            raise ValueError
        return text
    except (ValueError, KeyError, InvalidOperation, OverflowError) as error:
        raise Unfit(f"{str(value)[:60]!r} is not {_said(name)}") from error


def _said(name: str) -> str:
    return {
        "smallint": "a small whole number", "integer": "a whole number that fits", "bigint": "a whole number", "double precision": "a number", "real": "a number", "numeric": "a number",
        "boolean": "true or false", "timestamp with time zone": "a date and time", "date": "a date", "uuid": "a UUID", "json": "JSON Postgres can store", "jsonb": "JSON Postgres can store",
    }.get(name, "text Postgres can store")  # fmt: skip


def without_nul(value: Any) -> Any:
    """Postgres stores no NUL character. In a log line it means nothing, so there it is dropped instead of refused."""
    return value.replace("\x00", "").replace("\\u0000", "") if isinstance(value, str) else value


def _same_numbers(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _same_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_same_numbers(item) for item in value]
    if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
        return ["number", _plain(Decimal(value))]
    return value


def _plain(number: Decimal) -> str:
    return "0" if number == 0 else str(number.normalize())


def _single(number: float) -> float:
    return struct.unpack("f", struct.pack("f", number))[0]


def canonical(text: str | None, kind: str) -> str | None:
    """The same string for the same value, whichever side wrote the text."""
    if text is None:
        return None
    name = base(kind)
    if name == "timestamp with time zone":
        return _moment(text)
    if name in JSON:
        return json.dumps(_same_numbers(json.loads(text, parse_float=Decimal, parse_int=Decimal)), sort_keys=True)
    if name == "numeric":
        return _plain(Decimal(text))
    if name == "double precision":
        return repr(float(text))
    if name == "real":
        return repr(_single(float(text)))
    if name == "vector":
        return json.dumps([_single(float(item)) for item in json.loads(text)])
    if name == "boolean":
        return {"t": "true", "f": "false"}.get(text, text)
    if name == "character":  # padded with spaces to its length
        return text.rstrip(" ")
    return text
