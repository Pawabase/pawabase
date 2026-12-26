"""Conditions that read as sentences: another way of writing the same condition objects::

    record.owner_id == auth.user_id or role("staff")
"""

from __future__ import annotations

import json
import re
from typing import Any

SHORTHANDS = (
    "authenticated",
    "role",
    "permission",
    "owner",
    "service",
    "kind",
    "scope",
    "aal",
    "org",
    "org_role",
    "org_permission",
    "team",
)
#: Comparisons as written, and as the condition object names them. Longest first.
COMPARISONS = (
    ("==", "eq"), ("!=", "ne"), (">=", "gte"), ("<=", "lte"), (">", "gt"), ("<", "lt"), ("not in", "not_in"), ("in", "in"),
    ("contains", "contains"), ("starts with", "starts_with"), ("ends with", "ends_with"), ("matches", "matches"),
)  # fmt: skip
WRITTEN = {op: text for text, op in COMPARISONS}

_PATH = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")


def is_condition_key(key: str) -> bool:
    return key == "condition" or key == "policy" or key.endswith("_policy")


# ── reading conditions ──────────────────────────────────────────────────


def _peek(reader, text: str) -> bool:
    reader.space()
    if not reader.src.startswith(text, reader.pos):
        return False
    after = reader.src[reader.pos + len(text) : reader.pos + len(text) + 1]
    return not (text[-1].isalpha() and (after.isalnum() or after == "_"))


def _word(reader, text: str) -> bool:
    if _peek(reader, text):
        reader.pos += len(text)
        return True
    return False


def condition(reader) -> Any:
    """``a == b and (c or not d)``, as a condition object."""
    parts = [_conjunction(reader)]
    while _word(reader, "or"):
        parts.append(_conjunction(reader))
    return parts[0] if len(parts) == 1 else {"any": parts}


def _conjunction(reader) -> Any:
    parts = [_negation(reader)]
    while _word(reader, "and"):
        parts.append(_negation(reader))
    return parts[0] if len(parts) == 1 else {"all": parts}


def _negation(reader) -> Any:
    reader.enter()
    try:
        if _word(reader, "not"):
            return {"not": _negation(reader)}
        if reader.eat("("):
            inner = condition(reader)
            reader.expect(")")
            return inner
        return _comparison(reader)
    finally:
        reader.leave()


def _operand(reader) -> Any:
    reader.space()
    at = reader.pos
    c = reader.src[at : at + 1]
    if c in ('"', "[") or _NUMBER.match(reader.src, at):
        value = reader.value()
        if isinstance(value, str) and value.startswith("$") and c == '"':
            return f"${value}"
        return value
    match = _PATH.match(reader.src, at)
    if not match:
        raise reader.fail('expected a value, such as `order.status`, `"paid"` or `10`')
    reader.pos = match.end()
    word = match.group()
    if word in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[word]
    return f"${word}"


def _comparison(reader) -> Any:
    reader.space()
    match = _PATH.match(reader.src, reader.pos)
    if match and match.group() in SHORTHANDS:
        name = match.group()
        reader.pos = match.end()
        if reader.src[reader.pos : reader.pos + 1] == "(":
            reader.pos += 1
            args = []
            while not reader.eat(")"):
                args.append(reader.value())
            return {name: args[0] if len(args) == 1 else args}
        return {name: True}
    left = _operand(reader)
    for text, op in COMPARISONS:
        if _peek(reader, text):
            reader.pos += len(text)
            return {op: [left, _operand(reader)]}
    if _word(reader, "exists"):
        return {"exists": left}
    if _word(reader, "is"):
        negate = _word(reader, "not")
        if not _word(reader, "empty"):
            raise reader.fail("after `is` write `empty` or `not empty`")
        return {"not": {"empty": left}} if negate else {"empty": left}
    reader.space()
    if reader.src[reader.pos : reader.pos + 1] in ("+", "*", "/", "-", "%", "="):
        if reader.src[reader.pos] == "=":
            raise reader.fail("compare with `==`, not `=`")
        raise reader.fail(
            "conditions can't do arithmetic: keep the result in a column and compare that"
        )
    if isinstance(left, bool):
        return left
    return {"truthy": left}


# ── writing ─────────────────────────────────────────────────────────────


def write_condition(node: Any, *, inner: int = 0) -> str | None:
    """*node* as a sentence, or ``None`` when only the object form can say it."""

    def operand(v: Any) -> str | None:
        if isinstance(v, str):
            if v.startswith("$$"):
                return json.dumps(v[1:], ensure_ascii=False)
            if v.startswith("$"):
                return v[1:]
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, list):
            items = [operand(item) for item in v]
            return None if None in items else "[" + ", ".join(items) + "]"
        return None if isinstance(v, dict) else json.dumps(v)

    if not isinstance(node, dict) or len(node) != 1:
        return None
    ((op, arg),) = node.items()
    if op in ("any", "all"):
        if not isinstance(arg, list) or len(arg) < 2:
            return None
        level = 1 if op == "any" else 2
        parts = [write_condition(item, inner=level) for item in arg]
        if None in parts:
            return None
        text = (" or " if op == "any" else " and ").join(parts)
        return f"({text})" if inner >= level else text
    if op == "not":
        if isinstance(arg, dict) and list(arg) == ["empty"]:
            left = operand(arg["empty"])
            return None if left is None else f"{left} is not empty"
        text = write_condition(arg, inner=3)
        return None if text is None else f"not {text}"
    if op in WRITTEN:
        if not isinstance(arg, list) or len(arg) != 2:
            return None
        left, right = operand(arg[0]), operand(arg[1])
        return None if left is None or right is None else f"{left} {WRITTEN[op]} {right}"
    if op in ("exists", "empty", "truthy"):
        left = operand(arg)
        if left is None:
            return None
        return left if op == "truthy" else f"{left} {'exists' if op == 'exists' else 'is empty'}"
    if op in SHORTHANDS:
        if arg is True:
            return op
        args = arg if isinstance(arg, list) else [arg]
        return f"{op}({', '.join(json.dumps(a, ensure_ascii=False) for a in args)})"
    return None
