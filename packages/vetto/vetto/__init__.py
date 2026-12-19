"""Vetto: Pawabase's policy system (see spec.md). Pure Python, no dependencies, so every service can install it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["Context", "Decision", "Filter", "evaluate", "compile_filter", "normalize", "PolicyError", "AAL_ORDER"]
__version__ = "0.1.0"

AAL_ORDER = {"aal1": 1, "aal2": 2, "aal3": 3}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "nin", "contains", "is_null", "not_null"}
SHORTHANDS = {
    "owner": {"owner": "owner_id"},
    "mfa": {"aal": "aal2"},
}
BUILTINS = {"public", "authenticated", "anonymous", "service", "deny"}
MAX_DEPTH = 32


class PolicyError(ValueError):
    """A condition that isn't written in the format."""


@dataclass
class Context:
    """What a decision can read: who is asking, the record in question, the data being written and the request."""

    auth: dict[str, Any] = field(default_factory=dict)
    record: dict[str, Any] | None = None
    data: dict[str, Any] | None = None
    request: dict[str, Any] = field(default_factory=dict)


@dataclass
class Decision:
    allowed: bool
    reason: str


@dataclass
class Filter:
    """What a list may contain: every row, none, or the rows matching ``sql`` (with ``$n`` placeholders for ``params``)."""

    kind: str
    sql: str = ""
    params: list[Any] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.kind == "sql":
            out["sql"], out["params"] = self.sql, list(self.params)
        return out


# ── reading the format ─────────────────────────────────────────────────────────────────────────────────────────────


def normalize(cond: Any) -> Any:
    """Expands shorthands so the evaluator and the compiler see one shape. Raises PolicyError on anything malformed."""
    if isinstance(cond, str):
        if cond in BUILTINS:
            return {"builtin": cond}
        if cond in SHORTHANDS:
            return SHORTHANDS[cond]
        return {"policy": cond}
    if not isinstance(cond, dict) or len(cond) != 1:
        raise PolicyError(f"a condition is a string or an object with one key, got {cond!r}")
    (key, value), = cond.items()
    if key in ("all", "any"):
        if not isinstance(value, list):
            raise PolicyError(f"{key} takes a list")
        return {key: [normalize(c) for c in value]}
    if key == "not":
        return {"not": normalize(value)}
    if key in ("owner", "org"):
        if not isinstance(value, str) or not value:
            raise PolicyError(f"{key} takes a field name")
        return cond
    if key in ("role", "permission", "org_role"):
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values) or not values:
            raise PolicyError(f"{key} takes a name or a list of names")
        return {key: values}
    if key in ("aal", "scope", "policy", "builtin"):
        if not isinstance(value, str):
            raise PolicyError(f"{key} takes a string")
        if key == "aal" and value not in AAL_ORDER:
            raise PolicyError(f"aal is one of {sorted(AAL_ORDER)}")
        return cond
    if key == "compare":
        if not isinstance(value, dict) or "left" not in value or value.get("op") not in OPS:
            raise PolicyError(f"compare takes left, op (one of {sorted(OPS)}) and right")
        return cond
    raise PolicyError(f"unknown condition {key!r}")


def _get(path: str, ctx: Context) -> Any:
    head, _, rest = path.partition(".")
    source: Any = {"auth": ctx.auth, "record": ctx.record, "data": ctx.data, "request": ctx.request}.get(head)
    for part in rest.split(".") if rest else []:
        if not isinstance(source, dict):
            return None
        source = source.get(part)
    return source


def _right(value: Any, ctx: Context) -> Any:
    return _get(value["ref"], ctx) if isinstance(value, dict) and "ref" in value else value


def _compare(left: Any, op: str, right: Any) -> bool:
    if op == "is_null":
        return left is None
    if op == "not_null":
        return left is not None
    if op == "neq":
        return left != right
    if left is None or (right is None and op not in ("in", "nin")):
        return False
    try:
        if op == "eq":
            return left == right
        if op == "gt":
            return left > right
        if op == "gte":
            return left >= right
        if op == "lt":
            return left < right
        if op == "lte":
            return left <= right
        if op == "in":
            return isinstance(right, list) and left in right
        if op == "nin":
            return isinstance(right, list) and left not in right
        if op == "contains":
            return right in left if isinstance(left, (list, str)) else False
    except TypeError:
        return False
    return False


def _permitted(held: list[str], wanted: str) -> bool:
    for p in held:
        if p == "*" or p == wanted:
            return True
        if p.endswith(".*") and wanted.startswith(p[:-1]):
            return True
    return False


# ── one record ─────────────────────────────────────────────────────────────────────────────────────────────────────


def evaluate(condition: Any, context: Context, policies: dict[str, Any] | None = None) -> Decision:
    """Decides one request against one record (or none). Never raises for a well-formed condition."""
    try:
        cond = normalize(condition)
    except PolicyError as e:
        return Decision(False, f"invalid condition: {e}")
    if context.auth.get("kind") == "service" and cond != {"builtin": "deny"}:
        return Decision(True, "secret key")
    ok, reason = _eval(cond, context, policies or {}, ())
    return Decision(ok, reason)


def _eval(cond: dict, ctx: Context, policies: dict, seen: tuple[str, ...]) -> tuple[bool, str]:
    if len(seen) > MAX_DEPTH:
        return False, "too deep"
    (key, value), = cond.items()
    auth = ctx.auth
    if key == "builtin":
        if value == "public":
            return True, "public"
        if value == "authenticated":
            return bool(auth.get("sub")), "signed in" if auth.get("sub") else "not signed in"
        if value == "anonymous":
            return not auth.get("sub"), "anonymous"
        if value == "service":
            return auth.get("kind") == "service", "secret key required"
        return False, "denied"
    if key == "all":
        for c in value:
            ok, why = _eval(c, ctx, policies, seen)
            if not ok:
                return False, why
        return True, "all held"
    if key == "any":
        for c in value:
            ok, _ = _eval(c, ctx, policies, seen)
            if ok:
                return True, "one held"
        return False, "none held"
    if key == "not":
        ok, why = _eval(value, ctx, policies, seen)
        return not ok, f"not ({why})"
    if key == "owner":
        sub = auth.get("sub")
        ok = bool(sub) and ctx.record is not None and ctx.record.get(value) == sub
        return ok, "owner" if ok else "not the owner"
    if key == "org":
        org = auth.get("org")
        ok = bool(org) and ctx.record is not None and ctx.record.get(value) == org
        return ok, "same organization" if ok else "other organization"
    if key == "role":
        held = set(auth.get("roles") or [])
        ok = any(r in held for r in value)
        return ok, "has role" if ok else f"needs role {' or '.join(value)}"
    if key == "permission":
        held = list(auth.get("permissions") or [])
        ok = all(_permitted(held, p) for p in value)
        return ok, "has permission" if ok else f"needs permission {', '.join(value)}"
    if key == "org_role":
        ok = auth.get("org_role") in value
        return ok, "organization role" if ok else "wrong organization role"
    if key == "aal":
        ok = AAL_ORDER.get(auth.get("aal") or "", 0) >= AAL_ORDER[value]
        return ok, "assurance met" if ok else f"needs {value}"
    if key == "scope":
        ok = value in (auth.get("scopes") or [])
        return ok, "key scope" if ok else f"key lacks scope {value}"
    if key == "compare":
        ok = _compare(_get(value["left"], ctx), value["op"], _right(value.get("right"), ctx))
        return ok, "comparison held" if ok else "comparison failed"
    if key == "policy":
        if value in seen or value not in policies:
            return False, f"policy {value} missing or circular"
        try:
            inner = normalize(policies[value])
        except PolicyError:
            return False, f"policy {value} is invalid"
        ok, why = _eval(inner, ctx, policies, seen + (value,))
        return ok, f"{value}: {why}"
    return False, "unknown"


# ── lists: a WHERE fragment, decided before rows are read ──────────────────────────────────────────────────────────

_ALL, _NONE = Filter("all"), Filter("none")
_SQL_OPS = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class _Params:
    def __init__(self, start: int) -> None:
        self.values: list[Any] = []
        self.start = start

    def add(self, value: Any) -> str:
        self.values.append(value)
        return f"${self.start + len(self.values) - 1}"


def compile_filter(condition: Any, auth: dict[str, Any], policies: dict[str, Any] | None = None, *, first_param: int = 1) -> Filter:
    """Turns a condition into what a list may contain. ``first_param`` numbers the placeholders, for callers adding their own."""
    try:
        cond = normalize(condition)
    except PolicyError:
        return _NONE
    if auth.get("kind") == "service" and cond != {"builtin": "deny"}:
        return _ALL
    params = _Params(first_param)
    out = _compile(cond, auth, policies or {}, params, ())
    if out is True:
        return _ALL
    if out is False:
        return _NONE
    return Filter("sql", out, params.values)


def _compile(cond: dict, auth: dict, policies: dict, p: _Params, seen: tuple[str, ...]) -> bool | str:
    """True / False when decided from auth alone, else a SQL fragment."""
    if len(seen) > MAX_DEPTH:
        return False
    (key, value), = cond.items()
    if key in ("builtin", "role", "permission", "org_role", "aal", "scope"):
        return _eval(cond, Context(auth=auth), policies, seen)[0]
    if key == "all":
        parts = []
        for c in value:
            r = _compile(c, auth, policies, p, seen)
            if r is False:
                return False
            if r is not True:
                parts.append(r)
        return True if not parts else parts[0] if len(parts) == 1 else "(" + " AND ".join(parts) + ")"
    if key == "any":
        parts = []
        for c in value:
            r = _compile(c, auth, policies, p, seen)
            if r is True:
                return True
            if r is not False:
                parts.append(r)
        return False if not parts else parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"
    if key == "not":
        r = _compile(value, auth, policies, p, seen)
        return (not r) if isinstance(r, bool) else f"NOT {r}"
    if key == "owner":
        sub = auth.get("sub")
        return f"{quote(value)} = {p.add(sub)}" if sub else False
    if key == "org":
        org = auth.get("org")
        return f"{quote(value)} = {p.add(org)}" if org else False
    if key == "policy":
        if value in seen or value not in policies:
            return False
        try:
            inner = normalize(policies[value])
        except PolicyError:
            return False
        return _compile(inner, auth, policies, p, seen + (value,))
    if key == "compare":
        return _compile_compare(value, auth, p)
    return False


def _side(v: Any, auth: dict) -> tuple[str, Any]:
    """('col', name) for a record field, ('val', value) for anything known now, ('data', None) for a data reference."""
    path = v["ref"] if isinstance(v, dict) and "ref" in v else None
    if path is None:
        return "val", v
    head, _, rest = path.partition(".")
    if head == "record":
        return "col", rest
    if head == "auth":
        return "val", _get(path, Context(auth=auth))
    return "data", None


def _compile_compare(spec: dict, auth: dict, p: _Params) -> bool | str:
    left = _side({"ref": spec["left"]}, auth)
    right = _side(spec.get("right"), auth)
    op = spec["op"]
    if "data" in (left[0], right[0]):
        return False
    if left[0] == "val" and right[0] == "val":
        return _compare(left[1], op, right[1])
    if left[0] == "val":  # put the column on the left
        left, right = right, left
        op = {"gt": "lt", "lt": "gt", "gte": "lte", "lte": "gte"}.get(op, op)
    col = quote(left[1])
    if op == "is_null":
        return f"{col} IS NULL"
    if op == "not_null":
        return f"{col} IS NOT NULL"
    if right[0] == "col":
        sym = _SQL_OPS.get(op)
        return f"{col} {sym} {quote(right[1])}" if sym else False
    val = right[1]
    if op in _SQL_OPS:
        if val is None:
            return f"{col} IS NOT NULL" if op == "neq" else False
        return f"{col} {_SQL_OPS[op]} {p.add(val)}"
    if op in ("in", "nin"):
        if not isinstance(val, list):
            return False
        if not val:
            return op == "nin"
        return f"{col} {'= ANY' if op == 'in' else '<> ALL'}({p.add(val)})"
    if op == "contains":
        return f"{col} @> {p.add([val])}"
    return False
