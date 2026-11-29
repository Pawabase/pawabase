"""Editor completions for ``.pwa`` files.

It knows the project: tables and their columns (and the values a column allows), the steps of the
flow being written and what each one returns, the fields a route accepts, and the names of flows,
policies, events, buckets and templates. It reads them from the environment and from the open files,
so things not yet deployed are suggested too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pawabase_server.flows.registry import default_registry
from pawabase_server.pwa import flowlang, kinds, syntax

NAME = r"[A-Za-z_]\w*"


@dataclass
class Project:
    """What there is to suggest."""

    resources: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    flows: set[str] = field(default_factory=set)
    policies: set[str] = field(default_factory=set)
    events: set[str] = field(default_factory=set)
    buckets: set[str] = field(default_factory=set)
    templates: set[str] = field(default_factory=set)
    #: flow name -> the body fields of the route that runs it, and that route's path
    routes: dict[str, tuple[list[dict[str, Any]], str]] = field(default_factory=dict)

    def add_files(self, files: dict[str, str]) -> None:
        blocks = {block["key"]: list(block["handles"]) for block in default_registry().catalogue()}
        for text in files.values():
            if len(text) > 300_000:
                continue  # too much to reread on a keystroke; what is deployed is already known
            # A declaration still being typed shouldn't hide the ones that are finished.
            for chunk in re.split(r"^(?=[a-z_]+\b)", text, flags=re.M):
                try:
                    items = syntax.parse(chunk, blocks)
                except syntax.PwaError:
                    continue
                for item in items:
                    self.add(item.kind, item.data)

    def add(self, kind: str, data: dict[str, Any]) -> None:
        name = str(data.get("name") or "")
        if kind == "resource":
            self.resources[name] = data.get("fields") or []
            self.events.update(f"{name}.{change}" for change in ("created", "updated", "deleted"))
        elif kind == "flow":
            self.flows.add(name)
            for node in (data.get("definition") or {}).get("nodes") or []:
                config = node.get("data", {}).get("config") or {}
                if node.get("data", {}).get("block") == "event.emit" and isinstance(
                    config.get("event"), str
                ):
                    self.events.add(config["event"])
        elif kind == "policy":
            self.policies.add(name)
        elif kind == "bucket":
            self.buckets.add(name)
        elif kind == "mail_template":
            self.templates.add(name)
        elif kind == "route" and data.get("handler"):
            self.routes[data["handler"]] = (
                data.get("input_fields") or [],
                str(data.get("path") or ""),
            )


def _item(
    label: str, kind: str, detail: str = "", insert: str | None = None, boost: int = 0
) -> dict[str, Any]:
    return {
        "label": label,
        "kind": kind,
        "detail": detail,
        "insert": insert or label,
        "snippet": bool(insert and "${" in insert),
        "boost": boost,
    }


def _fields(project: Project, resource: str) -> list[dict[str, Any]]:
    own = [{"name": "id", "type": "id"}]
    return (
        own
        + list(project.resources.get(resource, []))
        + [{"name": "created_at", "type": "datetime"}, {"name": "updated_at", "type": "datetime"}]
    )


def _describe(spec: dict[str, Any]) -> str:
    if spec.get("enum"):
        return " | ".join(str(v) for v in spec["enum"])
    return f"{spec.get('type', 'string')}{' · required' if spec.get('required') else ''}"


def _quoted(names, detail: str, quoted: bool) -> list[dict[str, Any]]:
    return [_item(n, "value", detail, n if quoted else f'"{n}"') for n in sorted(names)]


# ── where the cursor is ─────────────────────────────────────────────────


def _declaration(before: str) -> tuple[str, str, str]:
    """``(keyword, name, text so far)`` of the declaration the cursor is in."""
    found = ("", "", "")
    for match in re.finditer(rf"^({NAME})\b[ \t]*([^\s{{]*)", before, re.M):
        if match.group(1) in syntax.KEYWORDS:
            body = before[match.start() :]
            if body.count("{") > body.count("}"):
                found = (match.group(1), match.group(2), body)
            else:
                found = ("", "", "")
    return found


def _steps(body: str) -> dict[str, tuple[str, str]]:
    """``name -> (what it does, the table)`` of the steps written so far."""
    steps: dict[str, tuple[str, str]] = {}
    for m in re.finditer(
        rf"^\s*(?:start\s+)?({NAME})\s*=\s*({NAME})\.({NAME})\s*(\()?(?:\s*resource:\s*\"({NAME})\")?",
        body,
        re.M,
    ):
        name, owner, verb, _, named = m.groups()
        if owner == "resource" and named:
            steps[name] = (verb, named)
        else:
            steps[name] = (verb, owner) if verb in flowlang.VERBS else (f"{owner}.{verb}", "")
    return steps


def _open_call(body: str) -> tuple[str, str, str] | None:
    """The ``table.verb(`` the cursor is inside: ``(table or block, verb, what is written)``."""
    depth = 0
    for i in range(len(body) - 1, -1, -1):
        c = body[i]
        if c == ")":
            depth += 1
        elif c == "(":
            if depth == 0:
                m = re.search(rf"({NAME})\.({NAME}(?:\.{NAME})?)\s*$", body[:i])
                return (m.group(1), m.group(2), body[i + 1 :]) if m else None
            depth -= 1
    return None


def _key_position(text: str) -> bool:
    """Whether a property name goes here: after ``{``, ``,`` or on a new line."""
    head = re.sub(rf"{NAME}$", "", text).rstrip(" \t")
    return head.endswith(("{", ",", "\n", "("))


# ── inside a flow ───────────────────────────────────────────────────────


def _path_items(
    project: Project, flow: str, steps: dict[str, tuple[str, str]], path: str
) -> list[dict[str, Any]] | None:
    """What can follow ``path.``"""
    parts = path.split(".")
    root = parts[0]
    body_fields, route = project.routes.get(flow, ([], ""))
    if len(parts) == 1 and root in project.resources and root not in steps:
        table = root
        snippets = {
            "get": ("one record by id", "get(${input.params.id})"),
            "list": ("matching records", "list(where: { ${field}: ${value} })"),
            "create": ("add a record", "create({ ${} })"),
            "update": ("change a record", "update(${id}, { ${} })"),
            "delete": ("remove a record", "delete(${id})"),
            "increment": ("add to numbers", "increment(${id}, { ${field}: ${1} })"),
        }
        return [
            _item(verb, "function", f"{detail} in {table}", insert, 9 - i)
            for i, (verb, (detail, insert)) in enumerate(snippets.items())
        ]
    if root == "input":
        if len(parts) == 1:
            return [
                _item("body", "property", "what was sent"),
                _item("params", "property", "from the path"),
                _item("query", "property", "from ?…"),
                _item("headers", "property"),
                _item("event", "property", "for event triggers"),
            ]
        if parts[1] == "body":
            return [_item(f["name"], "field", _describe(f)) for f in body_fields]
        if parts[1] == "params":
            return [_item(p, "field", "from the path") for p in re.findall(r"\{(\w+)\}", route)]
        if parts[1] == "event":
            return [_item("name", "property"), _item("payload", "property", "what was emitted")]
        return []
    if root == "auth":
        return [
            _item(n, "property", d)
            for n, d in (
                ("user_id", "the signed-in user"),
                ("email", ""),
                ("roles", "list"),
                ("permissions", "list"),
                ("authenticated", "true or false"),
                ("org_id", ""),
                ("org_role", ""),
            )
        ]
    if root in steps:
        verb, table = steps[root]
        if table and verb == "list":
            if len(parts) == 1:
                return [
                    _item("data", "property", "the records"),
                    _item("total", "property", "how many match"),
                ]
            if parts[1] == "data" and len(parts) == 3:
                return [_item(f["name"], "field", _describe(f)) for f in _fields(project, table)]
            return [_item("0", "property", "the first record")] if parts[1] == "data" else []
        if table and len(parts) == 1:
            return [_item(f["name"], "field", _describe(f)) for f in _fields(project, table)]
        return []
    return None


def _enum_values(project: Project, steps: dict[str, tuple[str, str]], left: str) -> list[str]:
    """The values allowed for what *left* names (``order.status``)."""
    parts = left.split(".")
    if len(parts) < 2 or parts[0] not in steps:
        return []
    table = steps[parts[0]][1]
    return next(
        (f.get("enum") or [] for f in _fields(project, table) if f["name"] == parts[-1]), []
    )


def _values(project: Project, steps: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    found = [
        _item(name, "variable", f"{verb} {table}".strip(), boost=8)
        for name, (verb, table) in steps.items()
    ]
    found += [
        _item("input", "variable", "what started the flow", boost=5),
        _item("auth", "variable", "who is calling", boost=4),
    ]
    return found + [
        _item("item", "variable", "in `each`"),
        _item("vars", "variable"),
        _item("env", "variable"),
        _item("true", "value"),
        _item("false", "value"),
        _item("null", "value"),
    ]


def _statements(project: Project) -> list[dict[str, Any]]:
    found = [
        _item("if", "keyword", "branch on a condition", "if ${condition} {\n    ${}\n}", 20),
        _item("return", "keyword", "answer the request", "return ${200} ${value}", 19),
        _item("fail", "keyword", "answer with an error", 'fail ${404} "${message}"', 18),
        _item("each", "keyword", "once per item", "each ${list.data} {\n    ${}\n}", 15),
        _item("emit", "keyword", "announce an event", 'emit "${event}" { ${} }', 14),
        _item("on", "keyword", "how the flow starts", "on ${request}", 13),
        _item("set", "keyword", "set variables", "set { ${name}: ${value} }", 10),
        _item("while", "keyword", "repeat", "while ${condition} {\n    ${}\n}", 5),
        _item("connect", "keyword", "an extra line", "connect ${from} -> ${to}"),
        _item("start", "keyword", "a step that follows nothing", "start "),
    ]
    for table in sorted(project.resources):
        found.append(
            _item(
                f"{table}.get",
                "resource",
                "table",
                table + '.get(${input.params.id}) else fail 404 "${Not found}"',
                6,
            )
        )
        found.append(
            _item(
                f"{table}.list",
                "resource",
                "table",
                table + ".list(where: { ${field}: ${value} })",
                6,
            )
        )
        found.append(_item(f"{table}.create", "resource", "table", table + ".create({ ${} })", 6))
        found.append(
            _item(f"{table}.update", "resource", "table", table + ".update(${id}, { ${} })", 6)
        )
    for block in default_registry().catalogue():
        if not block["key"].startswith(("resource.", "control.if", "control.while")):
            found.append(_item(block["key"], "function", block["title"], f"{block['key']}(${{}})"))
    return found


def _flow_items(project: Project, flow: str, body: str, line: str) -> list[dict[str, Any]]:
    steps = _steps(body)
    quoted = line.count('"') % 2 == 1

    if quoted:
        if re.search(r"\b(emit|on event)\s+\"[^\"]*$", line):
            return _quoted(project.events, "event", True)
        if re.search(r"bucket:\s*\"[^\"]*$", line):
            return _quoted(project.buckets, "bucket", True)
        if re.search(r"template:\s*\"[^\"]*$", line):
            return _quoted(project.templates, "mail template", True)
        if re.search(r"(flow|resource):\s*\"[^\"]*$", line):
            return _quoted(project.flows if "flow:" in line else project.resources, "", True)
        compared = re.search(rf"({NAME}(?:\.\w+)*)\s*(?:==|!=)\s*\"[^\"]*$", line)
        if compared:
            return _quoted(_enum_values(project, steps, compared.group(1)), "allowed value", True)
        column = re.search(rf"({NAME}):\s*\"[^\"]*$", line)
        call = _open_call(body)
        if column and call:
            spec = next((f for f in _fields(project, call[0]) if f["name"] == column.group(1)), {})
            return _quoted(spec.get("enum") or [], "allowed value", True)
        return []

    dotted = re.search(rf"({NAME}(?:\.\w+)*)\.\w*$", line)
    if dotted:
        found = _path_items(project, flow, steps, dotted.group(1))
        if found is not None:
            return found
        prefix = dotted.group(1) + "."
        return [
            _item(
                b["key"][len(prefix) :], "function", b["title"], b["key"][len(prefix) :] + "(${})"
            )
            for b in default_registry().catalogue()
            if b["key"].startswith(prefix)
        ]

    compared = re.search(rf"({NAME}(?:\.\w+)*)\s*(?:==|!=)\s*\w*$", line)
    if compared:
        allowed = _enum_values(project, steps, compared.group(1))
        return [_item(f'"{v}"', "value", "allowed value", boost=30) for v in allowed] + _values(
            project, steps
        )

    call = _open_call(body)
    if call:
        table, verb, written = call
        if verb in flowlang.VERBS and table in project.resources:
            used = set(re.findall(rf"({NAME})\s*:", written))
            if (
                verb == "list"
                and written.count("{") == written.count("}")
                and _key_position("(" + written)
            ):
                options = (
                    ("where", "where: { ${} }"),
                    ("sort", 'sort: "-created_at"'),
                    ("limit", "limit: ${20}"),
                    ("offset", "offset: ${0}"),
                )
                if not re.search(r":\s*\w*$", line):
                    return [_item(n, "property", "", s) for n, s in options if n not in used]
            if (
                "{" in written
                and written.count("{") > written.count("}")
                and _key_position(written)
            ):
                return [
                    _item(
                        f["name"],
                        "field",
                        _describe(f),
                        f"{f['name']}: ",
                        10 if f.get("required") else 0,
                    )
                    for f in _fields(project, table)
                    if f["name"] not in used
                    and (verb == "list" or f["name"] not in ("id", "created_at", "updated_at"))
                ]
            return _values(project, steps)
        block = f"{table}.{verb}"
        registry = default_registry()
        if block in registry and _key_position("(" + written):
            used = set(re.findall(rf"({NAME})\s*:", written))
            return [
                _item(s["name"], "field", _describe(s), f"{s['name']}: ")
                for s in registry.get(block).config
                if s["name"] not in used
            ]
        return _values(project, steps)

    if re.search(r"^\s*(start\s+)?on\s+\w*$", line):
        return [
            _item("request", "keyword", "an HTTP route"),
            _item("event", "keyword", "when something happens", 'event "${name}"'),
            _item("schedule", "keyword", "on a timer", 'schedule "${0 1 * * *}"'),
            _item("webhook", "keyword", "an inbound hook"),
            _item("manual", "keyword", "run by hand or by a schedule"),
        ]
    if re.search(rf"^\s*(start\s+)?({NAME}\s*=\s*)?\w*$", line):
        return _statements(project)
    if re.search(r"\belse\s+\w*$", line):
        return [i for i in _statements(project) if i["label"] in ("fail", "return")]
    if (
        re.search(r"\b(if|while)\b", line)
        and re.search(r"[\w\"\)]\s+\w*$", line)
        and not re.search(r"\b(if|while|and|or|not)\s+\w*$", line)
    ):
        words = (
            "==",
            "!=",
            ">",
            ">=",
            "<",
            "<=",
            "in",
            "contains",
            "starts with",
            "exists",
            "is empty",
            "is not empty",
            "and",
            "or",
        )
        return [_item(w, "operator", "", f"{w} ", 30 - i) for i, w in enumerate(words)]
    return _values(project, steps)


# ── outside flows ───────────────────────────────────────────────────────


def _declarative(project: Project, header: str, body: str, line: str) -> list[dict[str, Any]]:
    quoted = line.count('"') % 2 == 1
    if re.search(r"(handler|target):\s*\"?[^\"]*$", line):
        return _quoted(project.flows, "flow", quoted)
    if re.search(r"policy:\s*\"[^\"]*$", line):
        return _quoted([*project.policies, "authenticated", "public"], "policy", quoted)
    if re.search(r"event:\s*\"?[^\"]*$", line):
        return _quoted(project.events, "event", quoted)
    if re.search(r"\b(condition|\w*_?policy):\s*[^\"{]*$", line):
        if header == "policy" and re.search(r"record\.\w*$", line):
            names = {f["name"] for fields in project.resources.values() for f in fields}
            return [_item(n, "field") for n in sorted(names)]
        return [
            _item("authenticated", "keyword", "any signed-in user"),
            _item("role", "function", "has a role", 'role("${staff}")'),
            _item("owner", "function", "owns the record", 'owner("${owner_id}")'),
            _item("permission", "function", "", 'permission("${name}")'),
            _item("record.", "variable", "the row being checked"),
            _item("auth.user_id", "variable", "the caller"),
            _item("and", "operator"),
            _item("or", "operator"),
            _item("not", "operator"),
        ]
    if header == "resource" and "fields" in body and body.count("{") >= 2:
        words = line.split()
        if len(words) == 2 and not line.endswith(" ") or len(words) == 1 and line.endswith(" "):
            types = (
                "string",
                "text",
                "integer",
                "number",
                "boolean",
                "datetime",
                "date",
                "uuid",
                "email",
                "url",
                "json",
                "array",
                "object",
                "ref",
                "vector",
            )
            return [_item(t, "type") for t in types]
        if len(words) >= 2:
            options = (
                ("required", "required"),
                ("unique", "unique"),
                ("indexed", "indexed"),
                ("default", "default=${value}"),
                ("enum", 'enum=["${a}", "${b}"]'),
                ("max_length", "max_length=${200}"),
                ("minimum", "minimum=${0}"),
            )
            return [_item(n, "property", "", s) for n, s in options if n not in line]
        return []
    kind = kinds.BY_WORD.get(header)
    if kind is None or kind.model is None or ":" in line:
        return []
    return [
        _item(name, "property", "", f"{name}: ")
        for name in kind.model.model_fields
        if name not in kinds.NEVER
        and name not in ("name", "method", "path")
        and not re.search(rf"^\s*{name}:", body, re.M)
    ]


STARTERS = {
    "flow": "flow ${name} {\n    on request\n    ${}\n}",
    "resource": "resource ${name} {\n    fields {\n        ${title}  string  required\n    }\n}",
    "route": 'route ${POST} "/${path}" {\n    handler: "${flow}"\n    policy: "authenticated"\n}',
    "policy": "policy ${name} {\n    condition: ${record.owner_id == auth.user_id}\n}",
    "schedule": 'schedule ${name} {\n    cron: "${0 1 * * *}"\n    target_type: "flow"\n    target: "${flow}"\n}',
    "bucket": "bucket ${name} {\n    public: ${false}\n}",
    "project": 'project "${name}" {\n    version: "${1.0.0}"\n    environments: ["development", "production"]\n}',
    "variable": 'variable ${NAME} {\n    default: "${value}"\n}',
    "seed": "seed ${table} {\n    rows: [\n        { ${} }\n    ]\n}",
}


def complete(
    files: dict[str, str], file: str, line: int, ch: int, project: Project | None = None
) -> dict[str, Any]:
    """Completions at 1-based *line*, 0-based *ch*, replacing the word being typed."""
    text = files.get(file, "")
    lines = text.split("\n")
    line = max(1, min(line, len(lines)))
    ch = max(0, min(ch, len(lines[line - 1])))
    current = lines[line - 1][:ch]
    before = "\n".join(lines[: line - 1] + [current])
    project = project or Project()
    project.add_files(files)
    header, name, body = _declaration(before)
    if not header:
        items = [
            _item(word, "keyword", "declaration", STARTERS.get(word, f"{word} "))
            for word in sorted(syntax.KEYWORDS)
        ]
    elif header == "flow":
        items = _flow_items(project, name.strip('"'), body, current)
    else:
        items = _declarative(project, header, body, current)
    word = re.search(r"[A-Za-z_]\w*$|$", current)
    # A snippet such as `orders.get` replaces the dotted word, not just its last part.
    if any("." in item["label"] for item in items):
        word = re.search(r"[A-Za-z_][\w.]*$|$", current)
    return {"items": items, "from": {"line": line, "ch": word.start()}}
