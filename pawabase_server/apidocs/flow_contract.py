"""What an HTTP flow can answer, read from its definition.

A custom route hands the request to a flow.  The flow's own steps already say what the caller can receive: each ``response.return``
is a success (a status and a body template) and each ``error.raise`` is a failure (a status, a code and a message).  Reading them gives
a route's documentation without anyone writing it twice.

Body templates mention values as ``{{ steps.student.output }}``.  The step that produced the value is looked up, and when it read a table
(``resource.get``, ``resource.list``, ``resource.create``, ``resource.update``) the value is documented with that table's schema.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sillo.helpers.strings import pascal_case

from pawabase_server.apidocs.examples import example_for, resolve

if TYPE_CHECKING:
    from pawabase_server.environments.state import EnvironmentState

TEMPLATE = re.compile(r"^\s*\{\{\s*(.+?)\s*\}\}\s*$")
EMBEDDED = re.compile(r"\{\{.*?\}\}")


@dataclass
class Success:
    status: int
    schema: dict[str, Any] | None
    example: Any
    description: str


@dataclass
class Failure:
    status: int
    code: str
    message: str


@dataclass
class FlowContract:
    successes: list[Success] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _ref(document: dict[str, Any], resource: str) -> dict[str, Any]:
    name = pascal_case(resource)
    if name in document.get("components", {}).get("schemas", {}):
        return {"$ref": f"#/components/schemas/{name}"}
    return {"type": "object", "additionalProperties": True}


def _step_schema(document: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """The schema of what one step outputs, when its block says."""
    data = node.get("data") or {}
    block = data.get("block")
    config = data.get("config") or {}
    resource = config.get("resource")
    if (
        block in ("resource.get", "resource.create", "resource.update")
        and isinstance(resource, str)
        and "{{" not in resource
    ):
        return _ref(document, resource)
    if block == "resource.list" and isinstance(resource, str) and "{{" not in resource:
        return {
            "type": "object",
            "properties": {
                "data": {"type": "array", "items": _ref(document, resource)},
                "page": {"type": "integer"},
                "per_page": {"type": "integer"},
                "total": {"type": ["integer", "null"]},
            },
        }
    if block == "auth.user":
        return {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "email": {"type": "string", "format": "email"},
            },
        }
    if block == "time.now":
        return {"type": "string", "format": "date-time"}
    if block == "util.id":
        return {"type": "string"}
    if block in ("math.calculate",):
        return {"type": "number"}
    return {}


def _walk(document: dict[str, Any], schema: dict[str, Any], parts: list[str]) -> dict[str, Any]:
    for part in parts:
        current = resolve(document, schema)
        if current.get("type") == "array" or part.isdigit():
            schema = current.get("items") or {}
            continue
        for combiner in ("anyOf", "oneOf"):
            if current.get(combiner):
                current = resolve(
                    document,
                    next(
                        (
                            o
                            for o in current[combiner]
                            if resolve(document, o).get("type") != "null"
                        ),
                        {},
                    ),
                )
        schema = (current.get("properties") or {}).get(part, {})
    return schema


def _expression_schema(
    document: dict[str, Any], nodes: dict[str, dict[str, Any]], expression: str
) -> dict[str, Any]:
    expression = expression.split("|")[0].strip()
    parts = [part for part in re.split(r"[.\[\]]+", expression) if part]
    if not parts:
        return {}
    root = parts[0]
    if root == "steps" and len(parts) >= 3 and parts[1] in nodes:
        base = _step_schema(document, nodes[parts[1]])
        rest = parts[3:] if parts[2] == "output" else parts[2:]
        return _walk(document, base, rest) if base else {}
    if root == "input" and len(parts) >= 2:
        if parts[1] in ("params", "query", "headers") and len(parts) >= 3:
            return {"type": "string"}
        return {}
    if root in ("auth", "user") and len(parts) >= 2:
        return {"type": "string"}
    return {}


def _infer(
    document: dict[str, Any], nodes: dict[str, dict[str, Any]], value: Any
) -> dict[str, Any]:
    if isinstance(value, str):
        match = TEMPLATE.match(value)
        if match and not EMBEDDED.search(match.group(1)):
            return _expression_schema(document, nodes, match.group(1))
        return {"type": "string", **({} if EMBEDDED.search(value) else {"example": value})}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if value is None:
        return {"nullable": True}
    if isinstance(value, list):
        return {"type": "array", "items": _infer(document, nodes, value[0]) if value else {}}
    if isinstance(value, dict):
        return {
            "type": "object",
            "properties": {str(key): _infer(document, nodes, sub) for key, sub in value.items()},
        }
    return {}


def _literal_example(value: Any) -> Any:
    """The body template with nothing resolved, kept only where it is plain data."""
    return value


def analyse_flow(
    definition: dict[str, Any], state: EnvironmentState, document: dict[str, Any]
) -> FlowContract:
    nodes = {node["id"]: node for node in definition.get("nodes", []) if "id" in node}
    contract = FlowContract()
    seen_failures: set[tuple[int, str, str]] = set()
    for node in nodes.values():
        data = node.get("data") or {}
        block = data.get("block")
        config = data.get("config") or {}
        if block == "response.return":
            status = int(config.get("status") or 200)
            body = config.get("body")
            schema = _infer(document, nodes, body) if body is not None else None
            example = example_for(document, schema) if schema else None
            description = (
                "The flow answers with this body."
                if status < 300
                else "The flow answers with this status and body."
            )
            contract.successes.append(Success(status, schema, example, description))
        elif block == "error.raise":
            status = int(config.get("status") or 400)
            code = str(config.get("code") or "error")
            message = str(config.get("message") or "error")
            if EMBEDDED.search(message):
                message = EMBEDDED.sub("…", message)
            key = (status, code, message)
            if key not in seen_failures:
                seen_failures.add(key)
                contract.failures.append(Failure(status, code, message))
        elif block == "validate.schema":
            key = (422, "invalid", "validation failed")
            if key not in seen_failures:
                seen_failures.add(key)
                contract.failures.append(Failure(422, "invalid", "validation failed"))
    contract.successes.sort(key=lambda item: item.status)
    return contract
