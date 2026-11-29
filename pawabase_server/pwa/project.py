"""An environment as a ``.pwa`` project.

* :func:`pull` writes the environment as files. Text already stored keeps its comments and layout;
  only declarations whose meaning changed (in Studio, say) are written again.
* :func:`plan` reads files and says what deploying them would add, change and delete.
* :func:`deploy` does it, through the Platform API, and remembers the files for rolling back.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.db.models import CodeDeploy, CodeFile, Environment
from pawabase_server.environments.state import bump
from pawabase_server.flows import validate_flow
from pawabase_server.flows.registry import default_registry
from pawabase_server.policies.engine import PolicyError, validate_condition
from pawabase_server.pwa import kinds, syntax

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

HISTORY = 30
#: How new code is laid out. While a file's worth of code is under SPLIT it stays in one file
#: (``flows.pwa``). Past that, things whose names start alike, GROUP or more of them, get a file per
#: feature (``flows_orders.pwa``). Anything over ALONE has its own file, and a file that has reached
#: FULL takes no more: an editor stays quick on many small files and stalls on one enormous one.
SPLIT = 40_000
GROUP = 3
ALONE = 20_000
FULL = 150_000


class DeployError(Exception):
    def __init__(
        self, message: str, *, status: int = 422, code: str = "deploy_failed", details: Any = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details


def blocks() -> dict[str, list[str]]:
    return {block["key"]: list(block["handles"]) for block in default_registry().catalogue()}


class _Api:
    """The Platform API, called in-process as the installation itself."""

    def __init__(self, platform: Platform, env: str) -> None:
        self.env = env
        self.client = ServiceClient(
            "http://pwa.internal",
            secret=platform.settings.internal_secret,
            issuer="pwa",
            app=platform.app,
            timeout=120,
        )

    async def __aenter__(self) -> _Api:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.client.close()

    async def call(self, method: str, path: str = "", body: Any = None) -> Any:
        return await self.client.request(
            method, f"/platform/v1/envs/{self.env}{'/' if path else ''}{path}", json=body
        )


def problem_text(exc: ServiceError) -> str:
    body = exc.body
    detail = body.get("detail", body.get("message", body)) if isinstance(body, dict) else body
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return "; ".join(
            f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}".lstrip(": ")
            for d in detail[:3]
        )
    if isinstance(detail, dict):
        problems = detail.get("problems") or [e.get("message") for e in detail.get("errors") or []]
        return " ".join(
            [str(detail.get("message") or ""), "; ".join(str(p) for p in problems[:3])]
        ).strip() or json.dumps(detail)
    return str(detail)


def _rows(answer: Any) -> list[dict[str, Any]]:
    if isinstance(answer, dict):
        answer = answer.get("data", answer.get("items", []))
    return [row for row in answer or [] if isinstance(row, dict)]


@dataclass
class Live:
    items: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)  #: kind -> key -> row
    unavailable: dict[str, str] = field(default_factory=dict)

    def revision(self) -> str:
        """Changes whenever anything the code describes does."""
        state = {
            word: {key: kinds.shape(kinds.BY_WORD[word], row) for key, row in rows.items()}
            for word, rows in self.items.items()
        }
        return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()[
            :20
        ]


async def gather(api: _Api) -> Live:
    live = Live()
    try:
        environment = await api.call("GET")
    except ServiceError as exc:
        raise DeployError(problem_text(exc), status=exc.status) from exc
    for kind in kinds.ALL:
        found: dict[str, dict[str, Any]] = {}
        try:
            if kind.style == "env":
                value = environment.get(kind.word) or {}
                if value:
                    found[kind.word] = value
            elif kind.style == "single":
                row = await api.call("GET", kind.path)
                row = row if isinstance(row, dict) else {}
                if kind.word == "status_page" and not row.get("enabled"):
                    row = {}
                if any(row.get(name) for name in kind.model.model_fields):
                    found[kind.word] = row
            else:
                for row in _rows(await api.call("GET", kind.path)):
                    if kinds.is_listed(kind, row):
                        found[kinds.key_of(kind, row)] = row
        except ServiceError as exc:
            # Not readable is not the same as empty: nothing of this kind is ever changed then.
            live.unavailable[kind.word] = problem_text(exc)
            continue
        live.items[kind.word] = found
    return live


# ── reading files ───────────────────────────────────────────────────────


@dataclass
class Declared:
    kind: kinds.Kind
    key: str
    data: dict[str, Any]
    file: str
    line: int


def _error(file: str, line: int, message: str, column: int = 1) -> dict[str, Any]:
    return {
        "severity": "error",
        "message": message,
        "file": file,
        "line": line,
        "column": column,
        "end_line": line,
        "end_column": column + 1,
    }


def read(files: dict[str, str]) -> tuple[dict[tuple[str, str], Declared], list[dict[str, Any]]]:
    declared: dict[tuple[str, str], Declared] = {}
    errors: list[dict[str, Any]] = []
    known = blocks()
    for file, text in sorted(files.items()):
        try:
            items = syntax.parse(text, known, file)
        except syntax.PwaError as exc:
            errors.append(exc.to_dict())
            continue
        for item in items:
            kind = kinds.BY_WORD[item.kind]
            data = dict(item.data)
            key = kinds.key_of(kind, data)
            if (item.kind, key) in declared:
                other = declared[item.kind, key]
                errors.append(
                    _error(
                        file,
                        item.line,
                        f"{item.kind} `{key}` is already declared in {other.file}, line {other.line}",
                    )
                )
                continue
            try:
                kinds.canonical(kind, data, strict=True)
            except ValidationError as exc:
                first = exc.errors()[0]
                where = ".".join(str(p) for p in first["loc"])
                errors.append(
                    _error(file, item.line, f"{item.kind} `{key}`: {where}: {first['msg']}")
                )
                continue
            declared[item.kind, key] = Declared(kind, key, data, file, item.line)
    return declared, errors


# ── pull ────────────────────────────────────────────────────────────────


def _print(kind: kinds.Kind, row: dict[str, Any], known: dict[str, list[str]]) -> str:
    data = kinds.canonical(kind, row)
    if kind.word == "route":
        data = {
            "method": data.pop("method", row.get("method", "POST")),
            "path": data.pop("path", row.get("path")),
            **data,
        }
    return syntax.print_declaration(kind.word, data, known)


def _feature(kind: kinds.Kind, key: str, row: dict[str, Any]) -> str:
    """The first word of a name: ``orders`` for ``orders.show`` or ``orders_refund``. A route goes
    by what handles it, so it sits in a file named like its flow's."""
    name = key
    if kind.word == "route":
        handler = row.get("handler")
        name = handler.split(":")[-1] if isinstance(handler, str) and handler else ""
        if not name:
            parts = str(row.get("path", "")).split("/")
            name = next((part for part in parts if part and not part.startswith("{")), "")
    words = [word for word in re.split(r"[^A-Za-z0-9]+", name) if word]
    return words[0].lower()[:40] if words else ""


def _named(files: dict[str, str], stem: str, block: str) -> str:
    """*stem*.pwa, or the next numbered file once that one is full."""
    name, n = f"{stem}.pwa", 1
    while files.get(name, "").strip() and len(files[name]) + len(block) > FULL:
        n += 1
        name = f"{stem}_{n}.pwa"
    return name


def _place(files: dict[str, str], new: list[tuple[kinds.Kind, str, dict[str, Any], str]]) -> None:
    """Write the declarations no file has yet into the files they belong in."""
    sizes: Counter[str] = Counter()
    alike: Counter[tuple[str, str]] = Counter()
    for kind, key, row, block in new:
        if len(block) <= ALONE:
            sizes[kind.file] += len(block)
            alike[kind.file, _feature(kind, key, row)] += 1
    for kind, key, row, block in new:
        feature = _feature(kind, key, row)
        if len(block) > ALONE:
            own = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{kind.file}_{key}").strip("_")[:60]
            name, n = f"{own}.pwa", 1
            while name in files:
                n += 1
                name = f"{own}_{n}.pwa"
        else:
            stem = kind.file
            grouped = f"{kind.file}_{feature}"
            large = sizes[kind.file] > SPLIT and alike[kind.file, feature] >= GROUP
            # A feature that already has a file keeps getting its new things there.
            if feature and (large or f"{grouped}.pwa" in files):
                stem = grouped
            name = _named(files, stem, block)
        files[name] = f"{files[name].rstrip()}\n\n{block}" if files.get(name, "").strip() else block


def render(live: Live, stored: dict[str, str]) -> dict[str, str]:
    """The files of an environment: *stored* text brought up to date with what is live."""
    known = blocks()
    written: set[tuple[str, str]] = set()
    files: dict[str, str] = {}
    for name, text in sorted(stored.items()):
        try:
            items = syntax.parse(text, known, name)
        except syntax.PwaError:
            files[name] = text
            continue
        out, at = [], 0
        for item in items:
            if item.kind in live.unavailable:
                continue
            kind = kinds.BY_WORD[item.kind]
            key = kinds.key_of(kind, item.data)
            row = live.items.get(item.kind, {}).get(key)
            if row is None or (item.kind, key) in written:
                # Gone from the environment: its comments go with it.
                out.append(text[at : item.start])
                at = item.end + (1 if text[item.end : item.end + 1] == "\n" else 0)
                continue
            written.add((item.kind, key))
            if kinds.shape(kind, item.data) != kinds.shape(kind, row):
                out.append(text[at : item.body_start])
                out.append(_print(kind, row, known).rstrip("\n"))
                at = item.end
        out.append(text[at:])
        body = "".join(out).strip("\n")
        files[name] = body + "\n" if body else ""

    new = [
        (kind, key, row, _print(kind, row, known))
        for kind in kinds.ALL
        for key, row in live.items.get(kind.word, {}).items()
        if (kind.word, key) not in written
    ]
    _place(files, new)
    return files


async def stored_files(environment: Environment) -> dict[str, str]:
    return {f"{row.name}.pwa": row.source for row in await CodeFile.filter(environment=environment)}


async def pull(platform: Platform, environment: Environment) -> dict[str, Any]:
    async with _Api(platform, environment.name) as api:
        live = await gather(api)
    return {
        "files": render(live, await stored_files(environment)),
        "revision": live.revision(),
        "unavailable": live.unavailable,
    }


# ── plan ────────────────────────────────────────────────────────────────


def problems(d: Declared) -> list[str]:
    """What would only fail when it runs: a flow the engine can't walk, a condition it can't read."""
    found: list[str] = []
    conditions: list[tuple[str, Any]] = []
    if d.kind.word == "flow":
        definition = d.data["definition"]
        if not definition["nodes"]:
            return [f"flow `{d.key}` has no steps"]
        found += [f"flow `{d.key}`: {problem}" for problem in validate_flow(definition)]
        conditions += [
            (f"flow `{d.key}`, step `{node['id']}`", node["data"]["config"].get("condition"))
            for node in definition["nodes"]
            if node["data"]["block"] in ("control.if", "control.while")
        ]
    elif d.kind.word in ("policy", "subscription"):
        conditions.append((f"{d.kind.word} `{d.key}`", d.data.get("condition")))
    for where, condition in conditions:
        if condition is None:
            continue
        try:
            validate_condition(condition)
        except PolicyError as exc:
            found.append(f"{where}: {exc}")
    return found


def _losses(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    before = {f.get("name"): f.get("type", "string") for f in old.get("fields") or []}
    after = {f.get("name"): f.get("type", "string") for f in new.get("fields") or []}
    lost = [f"removes the column `{n}` and its data" for n in before if n not in after]
    lost += [
        f"changes `{n}` from {before[n]} to {after[n]}"
        for n in before
        if n in after and before[n] != after[n]
    ]
    return lost


def changes(declared: dict[tuple[str, str], Declared], live: Live) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for (word, key), d in declared.items():
        if word in live.unavailable:
            continue
        row = live.items.get(word, {}).get(key)
        if row is None:
            if word == "secret":
                continue
            out.append(
                {
                    "action": "create",
                    "kind": word,
                    "key": key,
                    "file": d.file,
                    "line": d.line,
                    "destructive": False,
                }
            )
            continue
        if d.kind.style == "secret" or kinds.shape(d.kind, d.data) == kinds.shape(d.kind, row):
            continue
        old, new = kinds.canonical(d.kind, row), kinds.canonical(d.kind, d.data)
        lost = _losses(old, new) if word == "resource" else []
        fields = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        out.append(
            {
                "action": "update",
                "kind": word,
                "key": key,
                "file": d.file,
                "line": d.line,
                "fields": fields,
                "destructive": bool(lost),
                "loses": lost,
            }
        )
    for word, rows in live.items.items():
        kind = kinds.BY_WORD[word]
        if kind.style in ("env", "secret") or word == "mail_kit":
            continue  # never removed by leaving them out
        for key in rows:
            if (word, key) not in declared:
                out.append({"action": "delete", "kind": word, "key": key, "destructive": True})
    order = {kind.word: index for index, kind in enumerate(kinds.ALL)}
    out.sort(
        key=lambda c: (
            c["action"] == "delete",
            -order[c["kind"]] if c["action"] == "delete" else order[c["kind"]],
        )
    )
    return out


async def plan(
    platform: Platform, environment: Environment, files: dict[str, str]
) -> dict[str, Any]:
    declared, errors = read(files)
    async with _Api(platform, environment.name) as api:
        live = await gather(api)
    warnings: list[dict[str, Any]] = []
    if not errors:
        for (word, key), d in declared.items():
            if word == "secret" and key not in live.items.get("secret", {}):
                warnings.append(
                    {
                        **_error(
                            d.file, d.line, f"secret `{key}` has no value yet: set it in Studio"
                        ),
                        "severity": "warning",
                    }
                )
            if word in live.unavailable:
                errors.append(
                    _error(
                        d.file, d.line, f"{word} can't be read right now: {live.unavailable[word]}"
                    )
                )
            errors.extend(_error(d.file, d.line, problem) for problem in problems(d))
            if (
                word == "route"
                and d.data.get("handler_type", "flow") == "flow"
                and ("flow", d.data.get("handler")) not in declared
            ):
                errors.append(
                    _error(
                        d.file,
                        d.line,
                        f"route {key} runs the flow `{d.data.get('handler')}`, which isn't declared",
                    )
                )
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "changes": [] if errors else changes(declared, live),
        "revision": live.revision(),
    }


# ── deploy ──────────────────────────────────────────────────────────────


def _layout(definition: dict[str, Any], live: dict[str, Any] | None) -> dict[str, Any]:
    """Keep where the canvas had each step; lay new ones out below."""
    old = {n.get("id"): n for n in (live or {}).get("nodes") or []}
    depth: dict[str, int] = {}
    for edge in definition["edges"]:
        depth[edge["target"]] = depth.get(edge["source"], 0) + 1
    nodes, lanes = [], {}
    for node in definition["nodes"]:
        before = old.get(node["id"])
        if before:
            data = {**(before.get("data") or {}), **node["data"]}
            nodes.append({**before, "data": data})
            continue
        level = depth.get(node["id"], 0)
        lane = lanes.get(level, 0)
        lanes[level] = lane + 1
        nodes.append(
            {**node, "type": "block", "position": {"x": 80 + lane * 300, "y": 60 + level * 130}}
        )
    edges = [
        {"id": f"{e['source']}-{e.get('sourceHandle', 'next')}-{e['target']}", **e}
        for e in definition["edges"]
    ]
    return {"nodes": nodes, "edges": edges}


async def _secret_value(platform: Platform, env: str, reference: str) -> str:
    name = reference.removeprefix("secret:")
    state = await platform.state(env)
    value = state.secret_values.get(name)
    if not value:
        raise DeployError(f"the secret `{name}` has no value: set it in Studio first")
    return value


async def _apply(
    platform: Platform,
    api: _Api,
    change: dict[str, Any],
    d: Declared | None,
    row: dict[str, Any] | None,
    revealed: dict[str, Any],
) -> None:
    kind = kinds.BY_WORD[change["kind"]]
    action = change["action"]
    ident = None
    if row is not None:
        ident = row.get(kind.item_key) or change["key"]
    if action == "delete":
        if kind.word == "status_page":
            await api.call("PUT", kind.path, {**kinds.canonical(kind, row), "enabled": False})
        else:
            await api.call("DELETE", f"{kind.path}/{ident}")
        return
    assert d is not None
    if kind.style == "env":
        await api.call("PATCH", "", {kind.word: kinds.keep_credentials(d.data, row or {})})
        return
    body = kinds.canonical(kind, d.data)
    if kind.word == "flow":
        body["definition"] = _layout(body["definition"], (row or {}).get("definition"))
    if kind.word == "resource":
        body["provision_table" if action == "create" else "apply_schema"] = True
    if kind.word == "ai_provider" and str(d.data.get("key", "")).startswith("secret:"):
        body["key"] = await _secret_value(platform, api.env, d.data["key"])
    if kind.style == "put":
        name = kind.item_key
        target = kind.path if kind.word == "role" else f"{kind.path}/{change['key']}"
        if kind.word != "role":
            body.pop(name, None)
        await api.call("PUT", target, body)
        return
    if kind.style == "single":
        await api.call("PUT", kind.path, body)
        return
    if action == "create":
        made = await api.call("POST", kind.path, body)
    else:
        made = await api.call(kind.update, f"{kind.path}/{ident}", body)
    if isinstance(made, dict):
        for secret_key in ("secret", "key"):
            if (
                action == "create"
                and made.get(secret_key)
                and kind.word in ("webhook", "inbound_hook", "machine")
            ):
                revealed[f"{kind.word}:{change['key']}"] = made[secret_key]


async def _save_files(environment: Environment, files: dict[str, str]) -> None:
    keep = set()
    for name, text in files.items():
        stem = name.removesuffix(".pwa")
        keep.add(stem)
        row = await CodeFile.get_or_none(environment=environment, name=stem)
        if row is None:
            await CodeFile.create(environment=environment, name=stem, source=text)
        elif row.source != text:
            row.source = text
            await row.save()
    for row in await CodeFile.filter(environment=environment):
        if row.name not in keep:
            await row.delete()
    await bump(environment.id)


async def deploy(
    platform: Platform,
    environment: Environment,
    files: dict[str, str],
    *,
    revision: str | None = None,
    allow_destructive: bool = False,
    actor: str = "",
    note: str = "",
) -> dict[str, Any]:
    report = await plan(platform, environment, files)
    if not report["ok"]:
        raise DeployError(
            "the files have problems", code="invalid_code", details={"errors": report["errors"]}
        )
    if revision and revision != report["revision"]:
        raise DeployError(
            "the environment changed since you opened the code: reload it first",
            status=409,
            code="stale",
        )
    destructive = [c for c in report["changes"] if c["destructive"]]
    if destructive and not allow_destructive:
        raise DeployError(
            "this deploy deletes things or loses data: confirm it",
            status=409,
            code="confirm_destructive",
            details={"changes": destructive},
        )

    declared, _ = read(files)
    applied: list[dict[str, Any]] = []
    revealed: dict[str, Any] = {}
    async with _Api(platform, environment.name) as api:
        live = await gather(api)
        before = render(live, await stored_files(environment))
        relations: dict[str, list[Any]] = {}

        for change in report["changes"]:
            word, key = change["kind"], change["key"]
            d = declared.get((word, key))
            if (
                word == "resource"
                and d is not None
                and change["action"] == "create"
                and d.data.get("relations")
            ):
                relations[key] = d.data["relations"]
                d = Declared(d.kind, d.key, {**d.data, "relations": []}, d.file, d.line)
            try:
                await _apply(platform, api, change, d, live.items.get(word, {}).get(key), revealed)
            except ServiceError as exc:
                raise DeployError(
                    f"{change['action']} {word} `{key}` was refused: {problem_text(exc)}",
                    details={
                        "applied": applied,
                        "failed": change,
                        "errors": [_error(d.file, d.line, problem_text(exc))] if d else [],
                    },
                ) from exc
            applied.append({k: change[k] for k in ("action", "kind", "key")})
        for name, links in relations.items():
            # Tables may point at ones made after them, so they are linked once all exist.
            body = kinds.canonical(kinds.BY_WORD["resource"], declared["resource", name].data)
            await api.call("PUT", f"resources/{name}", {**body, "relations": links})
        await _save_files(environment, files)
        after = await gather(api)

    await CodeDeploy.create(
        environment=environment,
        files=files,
        previous=before,
        changes=applied,
        actor=actor,
        note=note,
    )
    for old in await CodeDeploy.filter(environment=environment).order_by("-id").offset(HISTORY):
        await old.delete()
    return {
        "ok": True,
        "applied": applied,
        "revealed": revealed,
        "revision": after.revision(),
        "files": render(after, files),
    }


async def history(environment: Environment) -> list[dict[str, Any]]:
    rows = await CodeDeploy.filter(environment=environment).order_by("-id").limit(HISTORY)
    return [
        {
            "id": r.id,
            "at": r.created_at.isoformat() if r.created_at else None,
            "actor": r.actor,
            "note": r.note,
            "changes": r.changes,
        }
        for r in rows
    ]
