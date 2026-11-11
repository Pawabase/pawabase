"""``{{ path }}`` lookups in block configuration.

A template is a lookup, not a language: ``{{ steps.fetch.output.id }}`` reads a
value, and a small set of filters formats it. A string that is entirely one
template returns the value itself, not its text, so ``"{{ input.items }}"``
passes a list along unchanged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from pawabase_server.policies.engine import lookup

_TEMPLATE = re.compile(r"\{\{\s*(.+?)\s*\}\}")
# One expression and nothing else. The expression may not contain "}}": otherwise "{{ a }} · {{ b }}" would match as a single expression "a }} · {{ b".
_WHOLE = re.compile(r"^\{\{\s*((?:(?!\}\}).)+?)\s*\}\}$")


def _apply_filter(value: Any, name: str, argument: str | None) -> Any:
    if name == "default":
        return value if value not in (None, "") else _literal(argument)
    if name == "upper":
        return str(value).upper() if value is not None else value
    if name == "lower":
        return str(value).lower() if value is not None else value
    if name == "json":
        return json.dumps(value, default=str)
    if name == "length":
        return len(value) if value is not None else 0
    if name == "int":
        return int(value) if value not in (None, "") else None
    if name == "float":
        return float(value) if value not in (None, "") else None
    if name == "str":
        return "" if value is None else str(value)
    if name == "bool":
        return bool(value)
    if name == "first":
        return value[0] if value else None
    if name == "last":
        return value[-1] if value else None
    if name == "keys":
        return list(value.keys()) if isinstance(value, Mapping) else []
    raise ValueError(f"unknown template filter {name!r}")


def _literal(argument: str | None) -> Any:
    if argument is None:
        return None
    try:
        return json.loads(argument)
    except ValueError:
        return argument


def evaluate_expression(expression: str, state: Mapping[str, Any]) -> Any:
    """Evaluate ``path | filter:arg | filter``."""
    parts = [part.strip() for part in expression.split("|")]
    value = lookup(state, parts[0])
    for spec in parts[1:]:
        name, _, argument = spec.partition(":")
        value = _apply_filter(value, name.strip(), argument.strip() or None)
    return value


Renderer = Callable[[Mapping[str, Any]], Any]


def _compile_expression(expression: str) -> Callable[[Mapping[str, Any]], Any]:
    """:func:`evaluate_expression`, with the path and filters split once instead of on every call."""
    parts = [part.strip() for part in expression.split("|")]
    path = parts[0]
    filters = []
    for spec in parts[1:]:
        name, _, argument = spec.partition(":")
        filters.append((name.strip(), argument.strip() or None))
    if not filters:
        return lambda state: lookup(state, path)

    def evaluate(state: Mapping[str, Any]) -> Any:
        value = lookup(state, path)
        for name, argument in filters:
            value = _apply_filter(value, name, argument)
        return value

    return evaluate


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def compile_value(value: Any, *, templates: bool = True) -> Renderer:
    """A function that does what ``render(value, state)`` does, with every template parsed now instead of on each call.

    Like :func:`render` it returns new lists and dicts every time, so a caller may change what it gets without touching the next
    caller's copy. With *templates* off it only copies (strings are left as they are), which is what a block that reads its raw
    configuration needs.
    """
    if isinstance(value, str):
        if not templates:
            return lambda state: value
        whole = _WHOLE.match(value)
        if whole:
            return _compile_expression(whole.group(1))
        if "{{" not in value:
            return lambda state: value
        pieces: list[Any] = []
        last = 0
        for match in _TEMPLATE.finditer(value):
            if match.start() > last:
                pieces.append(value[last : match.start()])
            pieces.append(_compile_expression(match.group(1)))
            last = match.end()
        if last < len(value):
            pieces.append(value[last:])
        return lambda state: "".join(
            piece if isinstance(piece, str) else _text(piece(state)) for piece in pieces
        )
    if isinstance(value, list):
        items = [compile_value(item, templates=templates) for item in value]
        return lambda state: [item(state) for item in items]
    if isinstance(value, Mapping):
        entries = [(key, compile_value(item, templates=templates)) for key, item in value.items()]
        return lambda state: {key: item(state) for key, item in entries}
    return lambda state: value


def render(value: Any, state: Mapping[str, Any]) -> Any:
    """Render every template inside *value* (strings, lists and dicts)."""
    if isinstance(value, str):
        whole = _WHOLE.match(value)
        if whole:
            return evaluate_expression(whole.group(1), state)
        if "{{" not in value:
            return value

        def substitute(match: re.Match[str]) -> str:
            result = evaluate_expression(match.group(1), state)
            if result is None:
                return ""
            if isinstance(result, (dict, list)):
                return json.dumps(result, default=str)
            return str(result)

        return _TEMPLATE.sub(substitute, value)
    if isinstance(value, list):
        return [render(item, state) for item in value]
    if isinstance(value, Mapping):
        return {key: render(item, state) for key, item in value.items()}
    return value
