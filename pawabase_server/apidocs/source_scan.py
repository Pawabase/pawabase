"""What a handler's source says it can do.

Replayed traffic shows what an endpoint *did* answer; the source shows what it *can* answer.  Reading it gives, without running anything:

* the errors it raises (``HTTPException(status_code=409, detail="...")``), including those raised by the helpers it calls;
* its success status (``created()`` is 201, ``no_content()`` is 204, ``accepted()`` is 202, ``redirect()`` is 302);
* the keys of a dictionary it returns, for endpoints nothing has called yet.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from dataclasses import dataclass, field
from typing import Any

SUCCESS_BY_CALL = {"created": 201, "accepted": 202, "no_content": 204, "redirect": 302}
EXAMPLE_NAMES = {
    "env": "development",
    "environment": "development",
    "name": "example",
    "key": "example",
    "slug": "acme",
    "id": "01M5Y1G7AF0N78A9EP71BV68MT",
}
MAX_DEPTH = 2


@dataclass(frozen=True)
class Raised:
    status: int
    message: str | None


@dataclass
class SourceFacts:
    raises: list[Raised] = field(default_factory=list)
    success_status: int | None = None
    returned: dict[str, Any] | None = None
    redirects: bool = False

    def add(self, item: Raised) -> None:
        if item not in self.raises:
            self.raises.append(item)


def _text(node: ast.AST | None) -> str | None:
    """A readable message for a ``detail`` expression, with substituted values shown as examples."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for piece in node.values:
            if isinstance(piece, ast.Constant):
                parts.append(str(piece.value))
            elif isinstance(piece, ast.FormattedValue):
                name = ast.unparse(piece.value)
                leaf = (re.findall(r"[A-Za-z_][A-Za-z_0-9]*", name.split(".")[-1]) or ["value"])[0]
                example = EXAMPLE_NAMES.get(leaf, f"<{leaf}>")
                parts.append(repr(example) if piece.conversion == ord("r") else example)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        return (left or "") + (right or "") or None
    return None


def _status(node: ast.AST | None) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.Attribute):
        return None
    return None


def _callee_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _literal_schema(node: ast.AST) -> dict[str, Any]:
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool):
            return {"type": "boolean"}
        if isinstance(value, int):
            return {"type": "integer"}
        if isinstance(value, float):
            return {"type": "number"}
        if isinstance(value, str):
            return {"type": "string"}
        if value is None:
            return {"type": "null"}
    if isinstance(node, ast.List):
        return {"type": "array", "items": _literal_schema(node.elts[0]) if node.elts else {}}
    if isinstance(node, ast.Dict):
        return _dict_schema(node)
    if isinstance(node, ast.JoinedStr):
        return {"type": "string"}
    return {}


def _dict_schema(node: ast.Dict) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    open_ended = False
    for key, value in zip(node.keys, node.values, strict=True):
        if key is None:
            open_ended = True
            continue
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            properties[key.value] = _literal_schema(value)
        else:
            open_ended = True
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if open_ended:
        schema["additionalProperties"] = True
    return schema


class _Visitor(ast.NodeVisitor):
    def __init__(
        self, scope: dict[str, Any], facts: SourceFacts, depth: int, seen: set[int]
    ) -> None:
        self.scope = scope
        self.facts = facts
        self.depth = depth
        self.seen = seen

    def visit_FunctionDef(
        self, node: ast.FunctionDef
    ) -> None:  # nested functions are scanned with the rest
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Raise(self, node: ast.Raise) -> None:
        call = node.exc
        if isinstance(call, ast.Call):
            name = _callee_name(call)
            if name == "HTTPException":
                status = None
                detail = None
                for keyword in call.keywords:
                    if keyword.arg == "status_code":
                        status = _status(keyword.value)
                    elif keyword.arg == "detail":
                        detail = _text(keyword.value)
                if status is None and call.args:
                    status = _status(call.args[0])
                    if len(call.args) > 1:
                        detail = _text(call.args[1])
                if status:
                    self.facts.add(Raised(status, detail))
            elif name in ("PermissionDenied",):
                self.facts.add(Raised(403, _text(call.args[0]) if call.args else None))
            elif name in ("AuthenticationFailed",):
                self.facts.add(
                    Raised(401, _text(call.args[0]) if call.args else "Authentication required")
                )
            elif name in ("_invalid",):
                self.facts.add(Raised(422, _text(call.args[0]) if call.args else None))
            elif name in ("_not_found",):
                self.facts.add(Raised(404, _text(call.args[0]) if call.args else "Not found"))
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        value = node.value
        if isinstance(value, ast.Call):
            name = _callee_name(value)
            if name in SUCCESS_BY_CALL and self.facts.success_status is None:
                self.facts.success_status = SUCCESS_BY_CALL[name]
                if name == "redirect":
                    self.facts.redirects = True
                if value.args and isinstance(value.args[0], ast.Dict):
                    self.facts.returned = _dict_schema(value.args[0])
            elif name in ("json", "json_response"):
                for keyword in value.keywords:
                    if keyword.arg == "status_code" and (code := _status(keyword.value)):
                        self.facts.success_status = self.facts.success_status or code
                if (
                    value.args
                    and isinstance(value.args[0], ast.Dict)
                    and self.facts.returned is None
                ):
                    self.facts.returned = _dict_schema(value.args[0])
        elif isinstance(value, ast.Dict) and self.facts.returned is None:
            self.facts.returned = _dict_schema(value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _callee_name(node)
        target = self.scope.get(name) if isinstance(node.func, ast.Name) and name else None
        if (
            target is not None
            and inspect.isfunction(target)
            and self.depth < MAX_DEPTH
            and id(target) not in self.seen
            and getattr(target, "__module__", "").startswith("pawabase_server")
        ):
            self.seen.add(id(target))
            _scan_function(target, self.facts, self.depth + 1, self.seen, returns=False)
        self.generic_visit(node)


def _scan_function(
    function: Any, facts: SourceFacts, depth: int, seen: set[int], *, returns: bool
) -> None:
    try:
        source = textwrap.dedent(inspect.getsource(inspect.unwrap(function)))
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError, IndentationError):
        return
    try:
        closure = inspect.getclosurevars(inspect.unwrap(function))
        scope = {**closure.globals, **closure.nonlocals}
    except (TypeError, ValueError):
        scope = {}
    scratch = facts if returns else SourceFacts()
    _Visitor(scope, scratch, depth, seen).visit(tree)
    if not returns:
        for item in scratch.raises:
            facts.add(item)


def scan(handler: Any) -> SourceFacts:
    """Facts about *handler* found by reading it and the helpers it calls."""
    facts = SourceFacts()
    _scan_function(handler, facts, 0, {id(handler)}, returns=True)
    return facts
