"""Editor completions for ``.pwa`` files.

It knows the project: tables and their columns, and the names of policies, buckets and templates. It
reads them from the environment and from the open files, so things not yet deployed are suggested too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from control.control.code import kinds, syntax

NAME = r"[A-Za-z_]\w*"


@dataclass
class Project:
    """What there is to suggest."""

    resources: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    policies: set[str] = field(default_factory=set)
    buckets: set[str] = field(default_factory=set)
    templates: set[str] = field(default_factory=set)

    def add_files(self, files: dict[str, str]) -> None:
        for text in files.values():
            if len(text) > 300_000:
                continue  # too much to reread on a keystroke; what is deployed is already known
            # A declaration still being typed shouldn't hide the ones that are finished.
            for chunk in re.split(r"^(?=[a-z_]+\b)", text, flags=re.M):
                try:
                    items = syntax.parse(chunk)
                except syntax.PwaError:
                    continue
                for item in items:
                    self.add(item.kind, item.data)

    def add(self, kind: str, data: dict[str, Any]) -> None:
        name = str(data.get("name") or "")
        if kind == "resource":
            self.resources[name] = data.get("fields") or []
        elif kind == "policy":
            self.policies.add(name)
        elif kind == "bucket":
            self.buckets.add(name)
        elif kind == "mail_template":
            self.templates.add(name)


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


def _quoted(names, detail: str, quoted: bool) -> list[dict[str, Any]]:
    return [_item(n, "value", detail, n if quoted else f'"{n}"') for n in sorted(names)]


# ── where the cursor is ─────────────────────────────────────────────────


def _declaration(before: str) -> tuple[str, str]:
    """``(keyword, text so far)`` of the declaration the cursor is in."""
    found = ("", "")
    for match in re.finditer(rf"^({NAME})\b[ \t]*([^\s{{]*)", before, re.M):
        if match.group(1) in syntax.KEYWORDS:
            body = before[match.start() :]
            if body.count("{") > body.count("}"):
                found = (match.group(1), body)
            else:
                found = ("", "")
    return found


# ── inside a declaration ────────────────────────────────────────────────


def _declarative(project: Project, header: str, body: str, line: str) -> list[dict[str, Any]]:
    quoted = line.count('"') % 2 == 1
    if re.search(r"policy:\s*\"[^\"]*$", line):
        return _quoted([*project.policies, "authenticated", "public"], "policy", quoted)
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
        and name != "name"
        and not re.search(rf"^\s*{name}:", body, re.M)
    ]


STARTERS = {
    "resource": "resource ${name} {\n    fields {\n        ${title}  string  required\n    }\n}",
    "policy": "policy ${name} {\n    condition: ${record.owner_id == auth.user_id}\n}",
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
    header, body = _declaration(before)
    if not header:
        items = [
            _item(word, "keyword", "declaration", STARTERS.get(word, f"{word} "))
            for word in sorted(syntax.KEYWORDS)
        ]
    else:
        items = _declarative(project, header, body, current)
    word = re.search(r"[A-Za-z_]\w*$|$", current)
    # A snippet such as `orders.get` replaces the dotted word, not just its last part.
    if any("." in item["label"] for item in items):
        word = re.search(r"[A-Za-z_][\w.]*$|$", current)
    return {"items": items, "from": {"line": line, "ch": word.start()}}
