"""An environment as a ``.pwa`` project.

* :func:`pull` writes the environment as files. Text already stored keeps its comments and layout;
  only declarations whose meaning changed (in Studio, say) are written again.
* :func:`plan` reads files and says what deploying them would add, change and delete.
* :func:`deploy` does it, through the Platform API, and remembers the files for rolling back.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from jinja2 import TemplateSyntaxError
from pydantic import ValidationError
from sillo.exceptions import HTTPException
from sillo.work.scheduler import CronTrigger

from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.core.schemas import SchemaError, validate_fields
from pawabase_server.dashboards.engine import validate_dashboard
from pawabase_server.db.models import CodeDeploy, CodeFile, Environment
from pawabase_server.environments import env_settings
from pawabase_server.environments.state import bump
from pawabase_server.flows import validate_flow
from pawabase_server.flows.registry import default_registry
from pawabase_server.infra.mail import _jinja
from pawabase_server.observability.insights import METRICS
from pawabase_server.policies.engine import PolicyError, validate_condition
from pawabase_server.pwa import app as apps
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


def check(files: dict[str, str], variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """What an app declares and needs, read from its files alone, before any environment exists."""
    app, wrong = apps.read(files, blocks())
    values = apps.resolve(app, "", variables, None)
    declared, errors = read(files, {**{n: "x" for n in app.variables}, **values})
    errors += [_error(file, line, message) for file, line, message in wrong]
    warnings: list[dict[str, Any]] = []
    if not errors:
        for d in declared.values():
            errors.extend(_error(d.file, d.line, problem) for problem in problems(d))
            warnings.extend(_warning(d.file, d.line, caution) for caution in cautions(d))
        errors.extend(dangling(declared))
    counts: dict[str, int] = {}
    for word, _ in declared:
        counts[word] = counts.get(word, 0) + 1
    if app.seeds:
        counts["seed_rows"] = sum(len(s.rows) for s in app.seeds.values())
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": counts,
        **app.describe(values),
    }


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


class PlatformApi:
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

    async def __aenter__(self) -> PlatformApi:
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


async def gather(api: PlatformApi) -> Live:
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


def _warning(file: str, line: int, message: str) -> dict[str, Any]:
    return {**_error(file, line, message), "severity": "warning"}


def read(
    files: dict[str, str], values: dict[str, str] | None = None
) -> tuple[dict[tuple[str, str], Declared], list[dict[str, Any]]]:
    """The definitions in the files, as written. Each is checked with *values* filled in."""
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
            if item.kind in apps.WORDS:
                continue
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
                checked = data if kind.style == "secret" else apps.fill(data, values or {})
                kinds.canonical(kind, checked, strict=True)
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


def render(
    live: Live, stored: dict[str, str], values: dict[str, str] | None = None
) -> dict[str, str]:
    """The files of an environment: *stored* text brought up to date with what is live. A declaration
    that matches once its ``${VARIABLES}`` are filled with *values* keeps them as written."""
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
            if item.kind in apps.WORDS or item.kind in live.unavailable:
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
            if kinds.shape(kind, apps.fill(item.data, values or {})) != kinds.shape(kind, row):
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


async def stored_values(environment: Environment) -> dict[str, str]:
    """The variables the environment was last deployed with (secrets are never among them)."""
    last = await CodeDeploy.filter(environment=environment).order_by("-id").first()
    return dict(last.variables or {}) if last else {}


def values_for(
    files: dict[str, str], env: str | list[str], given: dict[str, Any] | None
) -> dict[str, str]:
    """The variables as environment *env* (its names, the short one first) would see them."""
    return apps.resolve(apps.read(files, blocks())[0], env, given, None)


def _values(
    environment: Environment, files: dict[str, str], given: Any, stored: dict[str, str]
) -> tuple[apps.App, dict[str, str], list[tuple[str, int, str]]]:
    app, problems = apps.read(files, blocks())
    names = [environment.slug or "", environment.name]
    return app, apps.resolve(app, names, given, stored), problems


async def _seed_rows(platform: Platform, environment: Environment, files: dict[str, str]) -> str:
    """The rows of every table, as ``seed`` declarations, for taking an app with its sample data."""
    state = await platform.state(environment.name)
    out = []
    for name in sorted(state.resources):
        try:
            store = await state.store(name)
            rows, _ = await store.list(limit=200, count=False)
        except Exception:
            continue
        if rows:
            plain = json.loads(json.dumps(rows, default=str))
            out.append(syntax.print_declaration("seed", {"name": name, "rows": plain}, blocks()))
    return "\n".join(out)


async def pull(
    platform: Platform, environment: Environment, *, data: bool = False
) -> dict[str, Any]:
    async with PlatformApi(platform, environment.name) as api:
        live = await gather(api)
    stored = await stored_files(environment)
    _, values, _ = _values(environment, stored, None, await stored_values(environment))
    files = render(live, stored, values)
    if data:
        # Seeds already written stay as they are; tables without one are added from what is there.
        written = apps.read(files, blocks())[0].seeds
        rows = await _seed_rows(platform, environment, files)
        extra = [d for d in syntax.parse(rows, blocks()) if d.key not in written]
        if extra:
            files["data.pwa"] = (
                files.get("data.pwa", "") + "\n".join(rows[d.start : d.end] for d in extra) + "\n"
            )
    return {"files": files, "revision": live.revision(), "unavailable": live.unavailable}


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
    elif d.kind.word in syntax.FIELD_KINDS:
        try:
            validate_fields(d.data.get("fields") or [])
        except SchemaError as exc:
            found.append(f"{d.kind.word} `{d.key}`: {exc}")
    elif d.kind.word == "dashboard":
        found += [
            f"dashboard `{d.key}`: {problem}"
            for problem in validate_dashboard(d.data.get("definition") or {"pages": []})
        ]
    elif d.kind.word == "alarm" and d.data.get("metric") not in METRICS:
        found.append(f"alarm `{d.key}`: metric is one of {', '.join(METRICS)}")
    elif d.kind.word == "settings":
        try:
            env_settings.validate(dict(d.data))
        except HTTPException as exc:
            found.append(str(exc.detail))
    elif d.kind.word == "schedule":
        found += [f"schedule `{d.key}`: {problem}" for problem in _schedule_problems(d.data)]
    elif d.kind.word == "mail_template":
        for part in ("subject", "preheader", "html", "text"):
            try:
                _jinja.parse(d.data.get(part) or "")
            except TemplateSyntaxError as exc:
                found.append(f"mail_template `{d.key}`: {part}, line {exc.lineno}: {exc.message}")
    for where, condition in conditions:
        if condition is None:
            continue
        try:
            validate_condition(condition)
        except PolicyError as exc:
            found.append(f"{where}: {exc}")
    return found


def _schedule_problems(data: dict[str, Any]) -> list[str]:
    """The checks the schedules API makes, so a plan refuses what a deploy would."""
    if bool(data.get("cron")) == bool(data.get("interval_seconds")):
        return ["give exactly one of cron or interval_seconds"]
    if data.get("cron"):
        try:
            CronTrigger(data["cron"], timezone=data.get("timezone") or None)
        except Exception as exc:  # the scheduler's own errors say what is wrong
            return [f"cron: {exc}"]
    elif data.get("timezone"):
        return ["timezone applies to a cron schedule"]
    return []


def cautions(d: Declared) -> list[str]:
    """What is likely a mistake but doesn't stop a deploy: a property the kind doesn't have (it would be
    ignored), a block setting that isn't one, or a required one left out. Flows drawn on the canvas may
    be unfinished, so these only warn."""
    found: list[str] = []
    model = d.kind.model
    if model is not None:
        known = {f.alias or name for name, f in model.model_fields.items()}
        for key in sorted(set(d.data) - known - {syntax.NAME_PROPERTY.get(d.kind.word, "name")}):
            names = ", ".join(sorted(known - kinds.NEVER))
            found.append(
                f"{d.kind.word} `{d.key}`: `{key}` isn't one of its properties (it has {names})"
            )
    if d.kind.word != "flow":
        return found
    for node in d.data["definition"]["nodes"]:
        block = node["data"]["block"]
        spec = _block_settings().get(block)
        if spec is None:
            continue
        config = node["data"].get("config") or {}
        where = f"flow `{d.key}`, step `{node['id']}`"
        for key in sorted(set(config) - set(spec)):
            names = ", ".join(spec) or "none"
            found.append(f"{where}: `{block}` has no setting `{key}` (it has {names})")
        for key, setting in spec.items():
            if setting.get("required") and "default" not in setting and key not in config:
                found.append(f"{where}: `{block}` needs `{key}`")
    return found


def dangling(declared: dict[tuple[str, str], Declared]) -> list[dict[str, Any]]:
    """Subscriptions, schedules and inbound hooks that start a flow no file declares."""
    out = []
    for (word, key), d in declared.items():
        if (
            word in ("subscription", "schedule", "inbound_hook")
            and d.data.get("target_type") == "flow"
        ):
            target = d.data.get("target")
            if ("flow", target) not in declared:
                out.append(
                    _error(
                        d.file,
                        d.line,
                        f"{word} `{key}` starts the flow `{target}`, which isn't declared",
                    )
                )
    return out


@functools.cache
def _block_settings() -> dict[str, dict[str, dict[str, Any]]]:
    return {
        block["key"]: {setting["name"]: setting for setting in block["config"]}
        for block in default_registry().catalogue()
    }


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


def changes(
    declared: dict[tuple[str, str], Declared], live: Live, secrets: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """*secrets* are the values to write, for secrets whose value would differ."""
    out: list[dict[str, Any]] = []
    for (word, key), d in declared.items():
        if word in live.unavailable:
            continue
        row = live.items.get(word, {}).get(key)
        if word == "secret":
            if key in (secrets or {}):
                out.append(
                    {
                        "action": "update" if row is not None else "create",
                        "kind": word,
                        "key": key,
                        "file": d.file,
                        "line": d.line,
                        "destructive": False,
                    }
                )
            continue
        if row is None:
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
        if kinds.shape(d.kind, d.data) == kinds.shape(d.kind, row):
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


@dataclass
class Prepared:
    """The files read for one environment, variables filled in, with everything a deploy needs."""

    app: apps.App
    values: dict[str, str]
    declared: dict[tuple[str, str], Declared]
    live: Live
    secrets: dict[str, str]  #: secret name -> the value to write
    signing: dict[tuple[str, str], str]  #: hook -> the signing secret its code gave
    seeds: list[apps.Seed]  #: those whose table is empty
    report: dict[str, Any]


async def _empty(platform: Platform, environment: Environment, table: str) -> bool:
    state = await platform.state(environment.name)
    try:
        store = await state.store(table)
        rows, _ = await store.list(limit=1, count=False)
    except Exception:
        return True  # not provisioned yet
    return not rows


async def prepare(
    platform: Platform,
    environment: Environment,
    files: dict[str, str],
    variables: dict[str, Any] | None = None,
) -> Prepared:
    stored = await stored_values(environment)
    app, values, wrong = _values(environment, files, variables, stored)
    declared, errors = read(files, values)
    errors += [_error(file, line, message) for file, line, message in wrong]
    hidden = {name for name, variable in app.variables.items() if variable.secret}
    async with PlatformApi(platform, environment.name) as api:
        live = await gather(api)
    current = (await platform.state(environment.name)).secret_values

    warnings: list[dict[str, Any]] = []
    secrets: dict[str, str] = {}
    signing: dict[tuple[str, str], str] = {}
    for (word, key), d in declared.items():
        missing = [
            n
            for n in sorted(apps.references(d.data) - hidden)
            if n in app.variables and n not in values
        ]
        if word == "secret":
            reference = d.data.get("value")
            match = apps.ONLY_REFERENCE.match(str(reference)) if reference is not None else None
            if reference is not None and (match is None or match.group(1) not in app.variables):
                errors.append(
                    _error(
                        d.file,
                        d.line,
                        f'secret `{key}`: a value is written as "${{NAME}}", naming a declared variable',
                    )
                )
                continue
            value = values.get(match.group(1)) if match else None
            if value is not None:
                if value != current.get(key):
                    secrets[key] = value
            elif key not in live.items.get("secret", {}):
                warnings.append(
                    {
                        **_error(
                            d.file, d.line, f"secret `{key}` has no value yet: set it in Studio"
                        ),
                        "severity": "warning",
                    }
                )
            continue
        given = d.data.get(apps.WRITE_ONLY.get(word, ""))
        if given is not None:
            match = apps.ONLY_REFERENCE.match(str(given))
            if match is None or match.group(1) not in app.variables:
                errors.append(
                    _error(
                        d.file,
                        d.line,
                        f'{word} `{key}`: its secret is written as "${{NAME}}", naming a declared variable',
                    )
                )
                continue
            if match.group(1) in values:
                signing[word, key] = values[match.group(1)]
            d.data = {k: v for k, v in d.data.items() if k != apps.WRITE_ONLY[word]}
        errors.extend(
            _error(
                d.file,
                d.line,
                f"`{name}` is a secret variable: only a `secret` may take it; refer to that as `secret:NAME`",
            )
            for name in sorted(apps.references(d.data) & hidden)
        )
        errors.extend(
            _error(d.file, d.line, f"variable `{name}` has no value: give one to deploy")
            for name in missing
        )
        d.data = apps.fill(d.data, values)

    if not errors:
        for (word, _), d in declared.items():
            if word in live.unavailable:
                errors.append(
                    _error(
                        d.file, d.line, f"{word} can't be read right now: {live.unavailable[word]}"
                    )
                )
            errors.extend(_error(d.file, d.line, problem) for problem in problems(d))
            warnings.extend(_warning(d.file, d.line, caution) for caution in cautions(d))
            if (
                word == "route"
                and d.data.get("handler_type", "flow") == "flow"
                and ("flow", d.data.get("handler")) not in declared
            ):
                errors.append(
                    _error(
                        d.file,
                        d.line,
                        f"route {d.key} runs the flow `{d.data.get('handler')}`, which isn't declared",
                    )
                )
        errors.extend(dangling(declared))
        for seed in app.seeds.values():
            if ("resource", seed.table) not in declared:
                errors.append(
                    _error(
                        seed.file,
                        seed.line,
                        f"seed `{seed.table}`: no table of that name is declared",
                    )
                )

    found: list[dict[str, Any]] = []
    seeds: list[apps.Seed] = []
    if not errors:
        found = changes(declared, live, secrets)
        new = {c["key"] for c in found if c["kind"] == "resource" and c["action"] == "create"}
        for seed in app.seeds.values():
            if seed.rows and (seed.table in new or await _empty(platform, environment, seed.table)):
                seeds.append(seed)
                found.append(
                    {
                        "action": "create",
                        "kind": "seed",
                        "key": seed.table,
                        "file": seed.file,
                        "line": seed.line,
                        "rows": len(seed.rows),
                        "destructive": False,
                    }
                )
    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "changes": found,
        "revision": live.revision(),
        **app.describe({**{k: "" for k in current}, **values}),
    }
    return Prepared(app, values, declared, live, secrets, signing, seeds, report)


async def plan(
    platform: Platform,
    environment: Environment,
    files: dict[str, str],
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return (await prepare(platform, environment, files, variables)).report


async def _insert(
    platform: Platform, environment: Environment, seed: apps.Seed, values: dict[str, str]
) -> None:
    """Insert the rows as written, ids included, without events."""
    state = await platform.state(environment.name)
    store = await state.store(seed.table)
    rows = apps.fill(seed.rows, values)
    for index, row in enumerate(rows):
        try:
            await store.create(row)
        except Exception as exc:
            raise DeployError(
                f"seed `{seed.table}`, row {index + 1} was refused: {exc}",
                details={"errors": [_error(seed.file, seed.line, str(exc))]},
            ) from exc
    spec = store.spec
    if (
        store.source.dialect == "postgres"
        and spec.id_type == "integer"
        and any(spec.primary_key in r for r in rows)
    ):
        await store.source.execute(
            f"SELECT setval(pg_get_serial_sequence('{spec.table}', '{spec.primary_key}'), "
            f'COALESCE((SELECT MAX("{spec.primary_key}") FROM "{spec.table}"), 1))',
            [],
        )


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
    api: PlatformApi,
    change: dict[str, Any],
    d: Declared | None,
    row: dict[str, Any] | None,
    revealed: dict[str, Any],
    signing: str | None = None,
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
    if signing is not None:
        body[apps.WRITE_ONLY[kind.word]] = signing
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
                and signing is None  # a secret that was given is not news to whoever gave it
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
    variables: dict[str, Any] | None = None,
    seed: bool = True,
) -> dict[str, Any]:
    """*seed* off leaves the ``seed`` declarations out: sample rows go into one environment only."""
    ready = await prepare(platform, environment, files, variables)
    report = ready.report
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

    declared = ready.declared
    applied: list[dict[str, Any]] = []
    revealed: dict[str, Any] = {}
    async with PlatformApi(platform, environment.name) as api:
        live = await gather(api)
        stored = await stored_files(environment)
        was = await stored_values(environment)
        before = render(live, stored, _values(environment, stored, None, was)[1])
        relations: dict[str, list[Any]] = {}

        for change in report["changes"]:
            word, key = change["kind"], change["key"]
            if word == "seed":
                continue  # rows go in last, once every table and link exists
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
                if word == "secret" and change["action"] != "delete":
                    await api.call(
                        "PUT",
                        f"secrets/{key}",
                        {"value": ready.secrets[key], "description": d.data.get("description", "")},
                    )
                else:
                    await _apply(
                        platform,
                        api,
                        change,
                        d,
                        live.items.get(word, {}).get(key),
                        revealed,
                        ready.signing.get((word, key)),
                    )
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
        if ready.seeds:
            await bump(environment.id)
        if not seed:
            ready.seeds.clear()
        for seed_ in ready.seeds:
            await _insert(platform, environment, seed_, ready.values)
            applied.append({"action": "create", "kind": "seed", "key": seed_.table})
        await _save_files(environment, files)
        after = await gather(api)

    await CodeDeploy.create(
        environment=environment,
        files=files,
        previous=before,
        variables=apps.keep(ready.app, ready.values),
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
        "files": render(after, files, ready.values),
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
