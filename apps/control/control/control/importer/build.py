"""A source project, written as ``.pwa`` declarations and added to the environment's own code.

The environment's current files are pulled first and kept as they are; the moved project goes into files of its own
(``supabase_tables.pwa``, ``supabase_access.pwa``, …), each declaration carrying a comment that says where it came from
and anything to check. A name the environment already uses is given a suffix, never overwritten. The one ``auth``
block is merged: the source's settings on top of the environment's.

Deploying the result is an ordinary code deploy (``pwa/project.py``): planned first, adding only, undoable from the
Code view's history.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from gatekit.database import SQLITE

from control.control.code import kinds, syntax
from control.control.code import project as pwa_project
from control.control.importer.model import Bucket, Rule, Snapshot, Table
from control.control.services import services_of

#: Built-in policies a rule is written as when it is exactly one of them.
_BUILTIN = {
    json.dumps(True): "public",
    json.dumps(False): "service",
    json.dumps({"authenticated": True}): "authenticated",
}

_TITLES = {"supabase": "Supabase", "appwrite": "Appwrite"}


@dataclass
class Earlier:
    """What earlier moves of the same source project into this environment made: running again updates those in place
    (the same names, their declarations replaced) instead of adding a second copy."""

    tables: dict[str, str] = field(default_factory=dict)  #: source table -> resource name
    buckets: dict[str, str] = field(default_factory=dict)  #: source bucket -> bucket name
    declared: set[tuple[str, str]] = field(
        default_factory=set
    )  #: (kind, name) of every declaration written

    def add_files(self, files: dict[str, str]) -> None:
        blocks = pwa_project.blocks()
        for name, text in files.items():
            try:
                items = syntax.parse(text, blocks, name)
            except syntax.PwaError:
                continue
            for item in items:
                if item.kind in kinds.BY_WORD and item.kind not in syntax.SINGLE:
                    self.declared.add(
                        (item.kind, str(kinds.key_of(kinds.BY_WORD[item.kind], item.data)))
                    )


@dataclass
class Built:
    #: Every file to deploy: the environment's own (with ``auth`` merged) and the new ones.
    files: dict[str, str]
    #: Only the new files, to show.
    generated: dict[str, str]
    #: Problems ``pwa`` found in the result (a bug here, if any).
    errors: list[dict[str, Any]] = field(default_factory=list)
    revision: str = ""


def _comment(lines: list[str]) -> str:
    out = []
    for line in lines:
        for part in str(line).splitlines() or [""]:
            out.append(f"# {part}".rstrip())
    return "\n".join(out) + "\n" if out else ""


def _print(word: str, data: dict[str, Any], blocks: dict[str, list[str]]) -> str:
    kind = kinds.BY_WORD[word]
    return syntax.print_declaration(word, kinds.canonical(kind, data), blocks)


def _existing(files: dict[str, str], blocks: dict[str, list[str]]) -> dict[str, set[str]]:
    """The names each kind already has in the environment's code."""
    out: dict[str, set[str]] = {}
    for name, text in files.items():
        try:
            items = syntax.parse(text, blocks, name)
        except syntax.PwaError:
            continue
        for item in items:
            if item.kind not in kinds.BY_WORD:
                continue
            key = kinds.key_of(kinds.BY_WORD[item.kind], item.data)
            out.setdefault(item.kind, set()).add(str(key))
    return out


def _free(name: str, taken: set[str], sep: str = "_") -> str:
    candidate, n = name, 2
    while candidate in taken:
        suffix = f"{sep}{n}" if n > 2 else f"{sep}moved"
        candidate = f"{name[: 63 - len(suffix)]}{suffix}"
        n += 1
    taken.add(candidate)
    return candidate


def reuse_names(snapshot: Snapshot, earlier: Earlier) -> None:
    """Give tables and buckets an earlier move already made the names they got then."""
    mapping: dict[str, str] = {}
    for table in snapshot.tables:
        before = earlier.tables.get(table.source_name)
        if before and before != table.name:
            mapping[table.name] = before
            table.name = table.table = before
    for table in snapshot.tables:
        for relation in table.relations:
            relation["resource"] = mapping.get(relation["resource"], relation["resource"])
    for bucket in snapshot.buckets:
        bucket.name = earlier.buckets.get(bucket.source_name, bucket.name)


def avoid_clashes(
    snapshot: Snapshot,
    existing: dict[str, set[str]],
    tables_in_db: set[str],
    ours: set[str] | None = None,
) -> list[str]:
    """Rename resources and buckets the environment already has, everywhere they are named. Returns what was renamed.
    Names in *ours* (made by an earlier move of the same project) aren't clashes."""
    ours = ours or set()
    renamed: list[str] = []
    resources = set(existing.get("resource", set()))
    mapping: dict[str, str] = {}
    for table in snapshot.tables:
        clash = table.name not in ours and (table.name in resources or table.table in tables_in_db)
        if clash:
            new = _free(table.name, resources | tables_in_db)
            renamed.append(f"{table.source_name}: {table.name} is taken, so it is {new}")
            mapping[table.name] = new
            table.name = table.table = new
        resources.add(table.name)
    if mapping:
        for table in snapshot.tables:
            for relation in table.relations:
                relation["resource"] = mapping.get(relation["resource"], relation["resource"])
    buckets = set(existing.get("bucket", set()))
    for bucket in snapshot.buckets:
        if bucket.name in buckets and bucket.name not in ours:
            new = _free(bucket.name, set(buckets), sep="-")
            renamed.append(f"bucket {bucket.source_name}: {bucket.name} is taken, so it is {new}")
            bucket.name = new
        buckets.add(bucket.name)
    return renamed


class _Policies:
    """Named policies, one per distinct condition, named after what they guard."""

    def __init__(self, taken: set[str], blocks: dict[str, list[str]]) -> None:
        self.taken = set(taken)
        self.blocks = blocks
        self.by_condition: dict[str, str] = {}
        self.texts: list[str] = []

    def name_for(self, base: str, rule: Rule, what: str) -> str:
        text = json.dumps(rule.condition, sort_keys=True)
        if rule.exact and text in _BUILTIN:
            return _BUILTIN[text]
        key = f"{text}|{rule.exact}|{rule.note}"
        if key in self.by_condition:
            return self.by_condition[key]
        name = _free(
            re.sub(r"[^a-z0-9_]+", "_", base.lower()).strip("_")[:60] or "rule", self.taken
        )
        self.by_condition[key] = name
        notes = [f"From: {rule.source}"[:600]] if rule.source else []
        if not rule.exact:
            notes.append(
                "REVIEW: part of the original couldn't be said as a condition, so that part refuses:"
            )
            notes.append(rule.note[:800])
        self.texts.append(
            _comment(notes)
            + _print(
                "policy",
                {"name": name, "description": what[:300], "condition": rule.condition},
                self.blocks,
            )
        )
        return name


def _resource(table: Table, policies: _Policies, blocks: dict[str, list[str]]) -> str:
    fields: list[dict[str, Any]] = []
    if table.keys == "remap" and not table.keyless:
        legacy: dict[str, Any] = {
            "name": "legacy_id",
            "type": table.legacy_type,
            "description": "The row's id where it came from",
        }
        if len(table.source_key) == 1:
            legacy["unique"] = True
        fields.append(legacy)
    fields.extend(dict(c.field) for c in table.columns)
    operations: dict[str, Any] = {}
    groups = (
        ("read", ("list", "get")),
        ("create", ("create",)),
        ("update", ("update",)),
        ("delete", ("delete",)),
    )
    for label, ops in groups:
        for op in ops:
            rule = table.rules.get(op) or Rule(False, True, "no rule")
            name = policies.name_for(f"{table.name}_{label}", rule, f"Who may {op} {table.name}")
            entry: dict[str, Any] = {"enabled": True, "policy": name}
            if op == "list" and table.search:
                entry["search"] = {"fields": table.search}
            operations[op] = entry
    data: dict[str, Any] = {
        "name": table.name,
        "description": table.description or f"Moved from {table.source_name}",
        "table": table.table,
        "primary_key": table.primary_key,
        "id_type": "uuid" if table.keys == "keep" else "ulid",
        "fields": fields,
        "operations": operations,
        "relations": table.relations,
        "indexes": [i for i in table.indexes if i.get("columns")],
        "timestamps": True,
        "realtime": table.realtime,
    }
    if table.owner_field:
        data["owner_field"] = table.owner_field
    notes = [f"From {table.source_name} ({table.rows} rows)"]
    if table.keys == "remap" and not table.keyless:
        notes.append("Ids became Pawabase ids; the old one is kept in legacy_id")
    return _comment(notes) + _print("resource", data, blocks)


def _bucket(bucket: Bucket, policies: _Policies, blocks: dict[str, list[str]]) -> str:
    data: dict[str, Any] = {
        "name": bucket.name,
        "description": f"Moved from bucket {bucket.source_name}",
        "public": bucket.public,
        "accepts": bucket.accepts,
        "max_bytes": bucket.max_bytes,
    }
    slot = {
        "read": "read_policy",
        "write": "write_policy",
        "list": "list_policy",
        "update": "update_policy",
        "delete": "delete_policy",
    }
    for op, key in slot.items():
        if op == "read" and bucket.public:
            continue
        rule = bucket.rules.get(op) or Rule(False, True, "no rule")
        data[key] = policies.name_for(
            f"files_{bucket.name}_{op}", rule, f"Who may {op} files in {bucket.name}"
        )
    return _comment([f"From bucket {bucket.source_name} ({bucket.files} files)"]) + _print(
        "bucket", data, blocks
    )


def _take_single(files: dict[str, str], word: str, blocks: dict[str, list[str]]) -> dict[str, Any]:
    """Remove the one ``word {}`` declaration from *files* (if any) and return its data."""
    found: dict[str, Any] = {}
    for name, text in list(files.items()):
        try:
            items = syntax.parse(text, blocks, name)
        except syntax.PwaError:
            continue
        for item in items:
            if item.kind == word:
                found = dict(item.data)
                start = syntax._comment_start(text, item.start)
                end = item.end + (1 if text[item.end : item.end + 1] == "\n" else 0)
                files[name] = (text[:start] + text[end:]).strip("\n") + "\n"
                return found
    return found


def _take(
    files: dict[str, str], wanted: set[tuple[str, str]], blocks: dict[str, list[str]]
) -> None:
    """Remove every declaration named in *wanted* (with its comments) from *files*; a file left with nothing but
    comments goes too."""
    for name, text in list(files.items()):
        try:
            items = syntax.parse(text, blocks, name)
        except syntax.PwaError:
            continue
        cut: list[tuple[int, int]] = []
        for item in items:
            if item.kind not in kinds.BY_WORD or item.kind in syntax.SINGLE:
                continue
            if (item.kind, str(kinds.key_of(kinds.BY_WORD[item.kind], item.data))) in wanted:
                start = syntax._comment_start(text, item.start)
                end = item.end + (1 if text[item.end : item.end + 1] == "\n" else 0)
                cut.append((start, end))
        if not cut:
            continue
        for start, end in reversed(cut):
            text = text[:start] + text[end:]
        if all(not line.strip() or line.lstrip().startswith("#") for line in text.splitlines()):
            del files[name]
        else:
            files[name] = text.strip("\n") + "\n"


def merged_auth(current: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    out = {**current, **{k: v for k, v in incoming.items() if k != "providers"}}
    if incoming.get("providers"):
        providers = dict(current.get("providers") or {})
        for name, settings in incoming["providers"].items():
            providers[name] = {**(providers.get(name) or {}), **settings}
        out["providers"] = providers
    return out


def generate(
    snapshot: Snapshot,
    files: dict[str, str],
    tables_in_db: set[str],
    earlier: Earlier | None = None,
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """The environment's *files* with the moved project added: ``(all files, new files, renames)``. *snapshot* is updated
    with the names used. With *earlier*, what an earlier move made is replaced in place."""
    blocks = pwa_project.blocks()
    files = dict(files)
    earlier = earlier or Earlier()
    reuse_names(snapshot, earlier)
    _take(files, earlier.declared, blocks)
    existing = _existing(files, blocks)
    ours = set(earlier.tables.values()) | set(earlier.buckets.values())
    renamed = avoid_clashes(snapshot, existing, tables_in_db, ours)
    title = _TITLES.get(snapshot.source, snapshot.source)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    header = _comment([f"Moved from {title} project {snapshot.project} on {stamp}."])
    policies = _Policies(
        existing.get("policy", set()) | {"public", "service", "authenticated", "owner", "deny"},
        blocks,
    )

    roles = [
        _print("role", {"name": name, "description": description[:300]}, blocks)
        for name, description in sorted(snapshot.roles.items())
        if name not in existing.get("role", set())
    ]
    resources = [_resource(t, policies, blocks) for t in snapshot.tables]
    buckets = [_bucket(b, policies, blocks) for b in snapshot.buckets]

    generated: dict[str, str] = {}
    prefix = snapshot.source
    if resources:
        generated[f"{prefix}_tables.pwa"] = header + "\n" + "\n".join(resources)
    if roles or policies.texts:
        generated[f"{prefix}_access.pwa"] = header + "\n" + "\n".join([*roles, *policies.texts])
    if buckets:
        generated[f"{prefix}_storage.pwa"] = header + "\n" + "\n".join(buckets)
    if snapshot.auth:
        current = _take_single(files, "auth", blocks)
        generated[f"{prefix}_auth.pwa"] = (
            header
            + _comment([f"The environment's sign-in settings, with {title}'s on top."])
            + _print("auth", merged_auth(current, snapshot.auth), blocks)
        )
    for name, text in list(generated.items()):
        stem, n = name, 2
        while stem in files:  # a file of that name exists (a second move from the same platform)
            stem = name.replace(".pwa", f"_{n}.pwa")
            n += 1
        files[stem] = text
        if stem != name:
            generated[stem] = generated.pop(name)
    return files, generated, renamed


async def list_tables(n: Any) -> list[str]:
    """The tables in the environment's database, as tablo sees them."""
    if n.engine == SQLITE:
        sql = "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    else:
        sql = "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' ORDER BY table_name"
    if getattr(n, "data", None) is not None:
        answer = await n.data.sql(sql, [], write=False)
    else:
        answer = await services_of(n).call("POST", "/internal/v1/sql", service="tablo", json={"sql": sql, "params": [], "write": False})
    columns = answer.get("columns") or ["name"]
    return [dict(zip(columns, row, strict=False))["name"] if isinstance(row, list) else row["name"] for row in answer.get("rows") or []]


async def build(n: Any, snapshot: Snapshot, earlier: Earlier | None = None) -> Built:
    """Pull the environment's code, add *snapshot* to it, and check the result."""
    pulled = await pwa_project.pull(n)
    tables_in_db = set(await list_tables(n))
    files, generated, renamed = generate(snapshot, pulled["files"], tables_in_db, earlier)
    for line in renamed:
        snapshot.note("info", "tables", line.split(":", 1)[0], line.split(":", 1)[1].strip())
    checked = pwa_project.check(files)
    return Built(
        files=files,
        generated=generated,
        errors=list(checked.get("errors") or []),
        revision=str(pulled.get("revision") or ""),
    )
