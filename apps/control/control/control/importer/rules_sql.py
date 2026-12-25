"""Supabase row level security, as Pawabase policies.

Postgres keeps each policy's ``USING`` and ``WITH CHECK`` as SQL. Most real ones are a handful of shapes — the row's
``user_id`` is ``auth.uid()``, a column equals a constant, the JWT carries a role, a folder in a storage path is the
user's id — and each of those has an exact Pawabase condition. Those are converted exactly.

Anything else (a sub-select, a call to the project's own function) can't be checked by a condition. It is never guessed
at. It is replaced by whichever of ``false``/``true`` makes the rule *stricter* at that point — ``false`` where it would
grant, ``true`` under a ``NOT`` — so a converted rule can only let fewer callers in than the original, never more. The
rule is marked inexact and its original SQL is kept for the person to finish by hand.

How policies combine follows Postgres: permissive policies for an operation are OR-ed, restrictive ones AND-ed with
them, a policy's roles (``anon``, ``authenticated``) narrow it, and with row level security on and no policy for an
operation, nobody but service keys may do it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from gatekit.lazy import lazy

from control.control.importer.model import Rule

sqlglot, exp = lazy("sqlglot"), lazy("sqlglot.expressions")

logging.getLogger("sqlglot").setLevel(logging.ERROR)

#: Postgres commands -> the Pawabase operations a policy for it governs.
COMMANDS: dict[str, tuple[str, ...]] = {
    "SELECT": ("list", "get"),
    "INSERT": ("create",),
    "UPDATE": ("update",),
    "DELETE": ("delete",),
    "ALL": ("list", "get", "create", "update", "delete"),
}

#: The JWT paths Supabase projects keep a role in, by convention. ``auth.jwt() -> 'app_metadata' ->> 'role' = 'admin'``.
ROLE_CLAIMS = {("app_metadata", "role"), ("app_metadata", "roles"), ("user_role",), ("role",)}


class _Unknown(Exception):
    """An expression a condition can't say."""


@dataclass
class Context:
    """What names mean while one expression is converted."""

    #: Where a bare column is read: ``record`` for a row that exists, ``input`` for one being written.
    row: str = "record"
    #: Columns whose value is known (a storage policy converted for one bucket: ``bucket_id``).
    known: dict[str, Any] = field(default_factory=dict)
    #: Storage policies: columns of ``storage.objects`` and where a bucket rule reads them.
    storage: bool = False
    #: The table's owner field: ``owner_field = auth.uid()`` on create is always true (the field is filled in from the
    #: caller), so it converts to "signed in".
    owner_field: str | None = None


@dataclass
class Converted:
    condition: Any
    exact: bool = True
    problems: list[str] = field(default_factory=list)
    #: Columns compared with ``auth.uid()``: they hold user ids, and the copy rewrites them.
    user_columns: set[str] = field(default_factory=set)
    #: Columns holding *lists* of user ids (``auth.uid() = ANY (members)``).
    user_list_columns: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)


# ── simplifying ──────────────────────────────────────────────────────────────


def all_of(parts: list[Any]) -> Any:
    out: list[Any] = []
    for part in parts:
        if part is False:
            return False
        if part is True:
            continue
        for child in part["all"] if isinstance(part, dict) and set(part) == {"all"} else [part]:
            if child is False:
                return False
            if child is not True and child not in out:
                out.append(child)
    if any(isinstance(c, dict) and "owner" in c for c in out):
        out = [c for c in out if c != {"authenticated": True}]  # owning a row means being signed in
    if {"authenticated": True} in out and {"authenticated": False} in out:
        return False
    if not out:
        return True
    return out[0] if len(out) == 1 else {"all": out}


def any_of(parts: list[Any]) -> Any:
    out: list[Any] = []
    for part in parts:
        if part is True:
            return True
        if part is False:
            continue
        for child in part["any"] if isinstance(part, dict) and set(part) == {"any"} else [part]:
            if child is True:
                return True
            if child is not False and child not in out:
                out.append(child)
    if {"authenticated": True} in out and {"authenticated": False} in out:
        return True
    if not out:
        return False
    return out[0] if len(out) == 1 else {"any": out}


def not_of(part: Any) -> Any:
    if isinstance(part, bool):
        return not part
    if isinstance(part, dict) and set(part) == {"not"}:
        return part["not"]
    if part == {"authenticated": True}:
        return {"authenticated": False}
    if part == {"authenticated": False}:
        return {"authenticated": True}
    return {"not": part}


# ── operands ─────────────────────────────────────────────────────────────────

# What an operand turned out to be. ``("path", "$record.x")``, ``("value", 3)``, ``("uid",)``, ``("email",)``,
# ``("role",)`` (auth.role()), ``("claim", ("app_metadata", "role"))``, ``("column", "x")`` (before it is placed).


def _strip(node: exp.Expression) -> exp.Expression:
    """Parentheses, casts and ``(SELECT x AS y)`` wrappers say nothing a condition needs."""
    while True:
        if isinstance(node, (exp.Paren, exp.Cast, exp.TryCast, exp.Alias)):
            node = node.this
        elif isinstance(node, exp.Subquery) and isinstance(node.this, exp.Select):
            select = node.this
            if select.args.get("from_") or select.args.get("from") or len(select.expressions) != 1:
                return node
            node = select.expressions[0]
        else:
            return node


def _auth_call(node: exp.Expression) -> str | None:
    """``uid`` for ``auth.uid()``, and so on; None for anything else."""
    if (
        isinstance(node, exp.Dot)
        and isinstance(node.this, exp.Identifier)
        and node.this.name.lower() == "auth"
        and isinstance(node.expression, exp.Anonymous)
    ):
        return str(node.expression.name).lower()
    return None


def _claim_path(node: exp.Expression) -> tuple[str, ...] | None:
    """``("app_metadata", "role")`` for ``auth.jwt() -> 'app_metadata' ->> 'role'``."""
    node = _strip(node)
    keys: list[str] = []
    while isinstance(node, (exp.JSONExtract, exp.JSONExtractScalar)):
        key = _strip(node.expression)
        if isinstance(key, exp.Literal) and key.is_string:
            keys.append(key.name)
        elif isinstance(key, exp.JSONPath):
            parts = [p for p in key.expressions if not isinstance(p, exp.JSONPathRoot)]
            if len(parts) != 1 or not isinstance(parts[0], exp.JSONPathKey):
                return None
            keys.append(str(parts[0].this))
        else:
            return None
        node = _strip(node.this)
    if _auth_call(node) == "jwt" and keys:
        return tuple(reversed(keys))
    return None


def _literal(node: exp.Expression) -> tuple[bool, Any]:
    node = _strip(node)
    if isinstance(node, exp.Boolean):
        return True, bool(node.this)
    if isinstance(node, exp.Null):
        return True, None
    if isinstance(node, exp.Literal):
        if node.is_string:
            return True, node.name
        text = node.name
        try:
            return True, float(text) if any(c in text for c in ".eE") else int(text)
        except ValueError:
            return False, None
    if isinstance(node, exp.Neg):
        ok, value = _literal(node.this)
        if ok and isinstance(value, (int, float)):
            return True, -value
    return False, None


class _Converter:
    def __init__(self, context: Context) -> None:
        self.ctx = context
        self.problems: list[str] = []
        self.user_columns: set[str] = set()
        self.user_list_columns: set[str] = set()
        self.roles: set[str] = set()

    # Each method returns a condition. ``positive`` is False under an odd number of NOTs: there, an unknown piece
    # becomes True, so the rule still only narrows.

    def unknown(self, node: exp.Expression, positive: bool, why: str) -> Any:
        self.problems.append(f"{why}: {node.sql(dialect='postgres')}")
        return not positive

    def operand(self, node: exp.Expression) -> tuple[str, Any]:
        node = _strip(node)
        call = _auth_call(node)
        if call == "uid":
            return "uid", None
        if call == "email":
            return "email", None
        if call == "role":
            return "role", None
        path = _claim_path(node)
        if path == ("sub",):
            return "uid", None  # the token's subject is the signed-in user
        if path == ("email",):
            return "email", None
        if path is not None:
            return "claim", path
        ok, value = _literal(node)
        if ok:
            return "value", value
        if isinstance(node, exp.Column) and not node.table:
            return "column", node.name
        if isinstance(node, exp.Column) and node.table:
            # ``posts.user_id`` inside the table's own policy is the row's column.
            return "column", node.name
        if isinstance(node, exp.Bracket) and self.ctx.storage:
            inner = _strip(node.this)
            if (
                isinstance(inner, exp.Dot)
                and isinstance(inner.this, exp.Identifier)
                and inner.this.name.lower() == "storage"
                and isinstance(inner.expression, exp.Anonymous)
                and str(inner.expression.name).lower() == "foldername"
                and len(node.expressions) == 1
            ):
                # Postgres arrays are 1-based; ``$object.segments`` is 0-based.
                ok, index = _literal(node.expressions[0])
                if ok and isinstance(index, int) and index >= 1:
                    return "path", f"$object.segments.{index - 1}"
        if isinstance(node, exp.Array):
            values = []
            for item in node.expressions:
                ok, value = _literal(item)
                if not ok:
                    raise _Unknown("an array of non-constants")
                values.append(value)
            return "value", values
        raise _Unknown("an expression a condition can't read")

    def place(self, kind: str, value: Any) -> Any:
        """An operand as a condition operand (a ``$path`` or a literal)."""
        if kind == "value":
            return value
        if kind == "uid":
            return "$auth.user_id"
        if kind == "email":
            return "$auth.email"
        if kind == "path":
            return value
        if kind == "column":
            if self.ctx.storage:
                if value == "name":
                    return "$object.key"
                raise _Unknown(f"storage column {value} has no counterpart in a bucket rule")
            return f"${self.ctx.row}.{value}"
        raise _Unknown(f"{kind} can only be compared with a constant")

    def compare(
        self, op: str, left: exp.Expression, right: exp.Expression, positive: bool, node
    ) -> Any:
        try:
            (lk, lv), (rk, rv) = self.operand(left), self.operand(right)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        # Put the interesting side on the left.
        if rk in ("uid", "role", "claim", "email") and lk not in ("uid", "role", "claim", "email"):
            (lk, lv), (rk, rv) = (rk, rv), (lk, lv)
            op = {"gt": "lt", "lt": "gt", "gte": "lte", "lte": "gte"}.get(op, op)
        # A column whose value is known here (the bucket a storage policy is being read for).
        if lk == "column" and lv in self.ctx.known and rk == "value" and op in ("eq", "ne"):
            same = self.ctx.known[lv] == rv
            return same if op == "eq" else not same
        if rk == "column" and rv in self.ctx.known and lk == "value" and op in ("eq", "ne"):
            same = self.ctx.known[rv] == lv
            return same if op == "eq" else not same
        if lk == "role" and rk == "value" and op in ("eq", "ne"):
            meaning = {
                "authenticated": {"authenticated": True},
                "anon": {"authenticated": False},
                "service_role": {"service": True},
            }.get(str(rv))
            if meaning is None:
                return self.unknown(
                    node, positive, f"auth.role() is never {rv!r} for a Pawabase caller"
                )
            return meaning if op == "eq" else not_of(meaning)
        if lk == "claim":
            if (
                tuple(lv) in ROLE_CLAIMS
                and rk == "value"
                and isinstance(rv, str)
                and op in ("eq", "ne")
            ):
                self.roles.add(rv)
                return {"role": rv} if op == "eq" else not_of({"role": rv})
            return self.unknown(node, positive, "a JWT claim Pawabase tokens don't carry")
        if lk == "uid" and rk == "column" and op == "eq":
            if self.ctx.storage:
                return self.unknown(
                    node, positive, f"storage column {rv} has no counterpart in a bucket rule"
                )
            self.user_columns.add(rv)
            if self.ctx.row == "input" and rv == self.ctx.owner_field:
                return {"authenticated": True}  # filled in from the caller on create
            if self.ctx.row == "record":
                return {"owner": rv}
            return all_of(
                [{"authenticated": True}, {"eq": [f"${self.ctx.row}.{rv}", "$auth.user_id"]}]
            )
        if lk == "uid" and op == "eq":
            try:
                right_value = self.place(rk, rv)
            except _Unknown as exc:
                return self.unknown(node, positive, str(exc))
            return all_of([{"authenticated": True}, {"eq": [right_value, "$auth.user_id"]}])
        if lk == "uid" and op == "ne" and rk == "value" and rv is None:
            return {"authenticated": True}
        try:
            a, b = self.place(lk, lv), self.place(rk, rv)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        if lk == "email" and op == "eq":
            return all_of([{"authenticated": True}, {"eq": [b, a]}])
        return {op: [a, b]}

    def convert(self, node: exp.Expression, positive: bool = True) -> Any:
        if isinstance(node, (exp.Paren,)):
            return self.convert(node.this, positive)
        if isinstance(node, exp.And):
            return all_of(
                [self.convert(node.this, positive), self.convert(node.expression, positive)]
            )
        if isinstance(node, exp.Or):
            return any_of(
                [self.convert(node.this, positive), self.convert(node.expression, positive)]
            )
        if isinstance(node, exp.Not):
            return not_of(self.convert(node.this, not positive))
        if isinstance(node, exp.Boolean):
            return bool(node.this)
        ops = {
            exp.EQ: "eq",
            exp.NEQ: "ne",
            exp.GT: "gt",
            exp.GTE: "gte",
            exp.LT: "lt",
            exp.LTE: "lte",
        }
        for cls, op in ops.items():
            if type(node) is cls:
                right = node.expression
                if isinstance(right, exp.Any) and op == "eq":
                    return self.any_match(node.this, right.this, positive, node)
                return self.compare(op, node.this, right, positive, node)
        if isinstance(node, exp.Is):
            return self.is_test(node, positive)
        if isinstance(node, exp.In):
            return self.in_list(node, positive)
        if isinstance(node, exp.Like):
            return self.like(node, positive)
        stripped = _strip(node)
        if stripped is not node:
            return self.convert(stripped, positive)
        if isinstance(node, exp.Column):
            if node.name in self.ctx.known:
                return bool(self.ctx.known[node.name])
            try:
                return {"eq": [self.place("column", node.name), True]}
            except _Unknown as exc:
                return self.unknown(node, positive, str(exc))
        if isinstance(node, exp.Exists):
            return self.unknown(node, positive, "a sub-select (EXISTS) reads other tables")
        if isinstance(node, (exp.Anonymous, exp.Func)) or _auth_call(node):
            return self.unknown(node, positive, "a function call")
        return self.unknown(node, positive, "an expression a condition can't say")

    def any_match(self, left, array, positive, node) -> Any:
        """``x = ANY (y)``."""
        try:
            lk, lv = self.operand(left)
            rk, rv = self.operand(array)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        if lk == "uid" and rk == "column" and not self.ctx.storage:
            self.user_list_columns.add(rv)
            return all_of(
                [{"authenticated": True}, {"contains": [f"${self.ctx.row}.{rv}", "$auth.user_id"]}]
            )
        if rk == "value" and isinstance(rv, list):
            if lk == "column" and lv in self.ctx.known:
                return self.ctx.known[lv] in rv
            if lk == "claim" and tuple(lv) in ROLE_CLAIMS:
                self.roles.update(str(v) for v in rv)
                return {"role": [str(v) for v in rv]}
            try:
                return {"in": [self.place(lk, lv), rv]}
            except _Unknown as exc:
                return self.unknown(node, positive, str(exc))
        if rk == "column" and lk == "value" and not self.ctx.storage:
            return {"contains": [f"${self.ctx.row}.{rv}", lv]}
        return self.unknown(node, positive, "an ANY() a condition can't say")

    def is_test(self, node: exp.Is, positive: bool) -> Any:
        try:
            kind, value = self.operand(node.this)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        target = _strip(node.expression)
        if kind == "uid" and isinstance(target, exp.Null):
            return {"authenticated": False}
        if kind == "column" and value in self.ctx.known:
            known = self.ctx.known[value]
            if isinstance(target, exp.Null):
                return known is None
            if isinstance(target, exp.Boolean):
                return known is bool(target.this)
        try:
            path = self.place(kind, value)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        if isinstance(target, exp.Null):
            return {"not": {"exists": path}}
        if isinstance(target, exp.Boolean):
            return {"eq": [path, bool(target.this)]}
        return self.unknown(node, positive, "an IS test a condition can't say")

    def in_list(self, node: exp.In, positive: bool) -> Any:
        if node.args.get("query"):
            return self.unknown(node, positive, "a sub-select (IN SELECT) reads other tables")
        values = []
        for item in node.expressions:
            ok, value = _literal(item)
            if not ok:
                return self.unknown(node, positive, "an IN list of non-constants")
            values.append(value)
        try:
            kind, value = self.operand(node.this)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        if kind == "column" and value in self.ctx.known:
            return self.ctx.known[value] in values
        if kind == "claim" and tuple(value) in ROLE_CLAIMS:
            self.roles.update(str(v) for v in values)
            return {"role": [str(v) for v in values]}
        try:
            return {"in": [self.place(kind, value), values]}
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))

    def like(self, node: exp.Like, positive: bool) -> Any:
        ok, pattern = _literal(node.expression)
        if not ok or not isinstance(pattern, str):
            return self.unknown(node, positive, "a LIKE against a non-constant")
        try:
            kind, value = self.operand(node.this)
            path = self.place(kind, value)
        except _Unknown as exc:
            return self.unknown(node, positive, str(exc))
        body = pattern.strip("%")
        if "%" in body or "_" in body:
            return self.unknown(node, positive, "a LIKE pattern with wildcards inside")
        if pattern.startswith("%") and pattern.endswith("%") and len(pattern) > 1:
            return {"contains": [path, body]}
        if pattern.endswith("%"):
            return {"starts_with": [path, body]}
        if pattern.startswith("%"):
            return {"ends_with": [path, body]}
        return {"eq": [path, body]}


def convert_expression(sql: str | None, context: Context | None = None) -> Converted:
    """One ``USING`` / ``WITH CHECK`` expression as a condition."""
    context = context or Context()
    if sql is None or not sql.strip():
        return Converted(True)
    converter = _Converter(context)
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.SqlglotError as exc:
        return Converted(False, exact=False, problems=[f"the SQL could not be read ({exc}): {sql}"])
    condition = converter.convert(tree)
    return Converted(
        condition,
        exact=not converter.problems,
        problems=converter.problems,
        user_columns=converter.user_columns,
        user_list_columns=converter.user_list_columns,
        roles=converter.roles,
    )


# ── whole tables ─────────────────────────────────────────────────────────────


@dataclass
class PgPolicy:
    """A row of ``pg_policies``."""

    name: str
    command: str  #: ALL, SELECT, INSERT, UPDATE, DELETE
    permissive: bool
    roles: list[str]
    using: str | None
    check: str | None


def _role_gate(roles: list[str]) -> Any:
    """What a policy's ``TO`` roles add. ``public`` (everyone) adds nothing."""
    wanted = {r.lower() for r in roles}
    if not wanted or "public" in wanted:
        return True
    gates = []
    if "anon" in wanted:
        gates.append({"authenticated": False})
    if "authenticated" in wanted:
        gates.append({"authenticated": True})
    if "service_role" in wanted:
        gates.append({"service": True})
    return any_of(gates) if gates else False  # roles a Pawabase caller can't have


@dataclass
class TableRules:
    rules: dict[str, Rule]
    user_columns: set[str]
    user_list_columns: set[str]
    roles: set[str]


def _merge(
    parts: list[tuple[Any, bool, list[str], str]],
    restrictive: list[tuple[Any, bool, list[str], str]],
):
    condition = all_of([any_of([p[0] for p in parts]), *(r[0] for r in restrictive)])
    exact = all(p[1] for p in parts) and all(r[1] for r in restrictive)
    problems = [msg for p in (*parts, *restrictive) for msg in p[2]]
    sources = [p[3] for p in (*parts, *restrictive)]
    return condition, exact, problems, sources


def table_rules(
    policies: list[PgPolicy],
    *,
    rls_enabled: bool,
    grants: dict[str, set[str]] | None = None,
    owner_field: str | None = None,
    storage_bucket: str | None = None,
) -> TableRules:
    """The rule for each operation on one table (or, with *storage_bucket*, one bucket's objects).

    *grants*: for ``anon`` and ``authenticated``, the privileges (``SELECT``, ``INSERT``, …) they hold on the table. A
    role without the privilege can't reach the table through Supabase's API whatever the policies say.
    """
    rules: dict[str, Rule] = {}
    users: set[str] = set()
    user_lists: set[str] = set()
    roles: set[str] = set()
    ops = ("list", "get", "create", "update", "delete")
    privilege = {
        "list": "SELECT",
        "get": "SELECT",
        "create": "INSERT",
        "update": "UPDATE",
        "delete": "DELETE",
    }
    for op in ops:
        if not rls_enabled:
            condition: Any = True
            exact, problems, sources = True, [], ["row level security is off"]
        else:
            permissive, restrictive = [], []
            for policy in policies:
                if op not in COMMANDS.get(policy.command.upper(), ()):
                    continue
                if op == "create":
                    sql, row = policy.check if policy.check is not None else policy.using, "input"
                else:
                    sql, row = policy.using, "record"
                context = Context(
                    row=row,
                    owner_field=owner_field,
                    storage=storage_bucket is not None,
                    known={"bucket_id": storage_bucket} if storage_bucket is not None else {},
                )
                converted = convert_expression(sql, context)
                users |= converted.user_columns
                user_lists |= converted.user_list_columns
                roles |= converted.roles
                gated = all_of([_role_gate(policy.roles), converted.condition])
                entry = (
                    gated,
                    converted.exact,
                    converted.problems,
                    f"{policy.name}: {sql or 'true'}",
                )
                (permissive if policy.permissive else restrictive).append(entry)
            if storage_bucket is not None:
                # Policies that are about another bucket became False: they say nothing about this one.
                permissive = [p for p in permissive if p[0] is not False or not p[1]]
                restrictive = [r for r in restrictive if r[0] is not True]
            if not permissive:
                condition, exact, problems, sources = False, True, [], ["no policy allows it"]
            else:
                condition, exact, problems, sources = _merge(permissive, restrictive)
        if grants is not None and storage_bucket is None:
            anon_may = privilege[op] in grants.get("anon", set())
            signed_in_may = privilege[op] in grants.get("authenticated", set())
            gate: Any = (
                True
                if anon_may and signed_in_may
                else {"authenticated": False}
                if anon_may
                else {"authenticated": True}
                if signed_in_may
                else False
            )
            if gate is False:
                condition = False
                sources = [*sources, f"neither anon nor authenticated holds {privilege[op]}"]
            elif gate is not True:
                condition = all_of([gate, condition])
        rules[op] = Rule(
            condition=condition,
            exact=exact,
            source="; ".join(sources),
            note="; ".join(problems),
        )
    return TableRules(rules, users, user_lists, roles)
