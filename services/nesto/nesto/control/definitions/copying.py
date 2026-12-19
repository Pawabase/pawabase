"""Definitions as a set: read, compared, and written into an environment, each kind through the service that owns it.

Promotion, new environments, previews and API versions are all this: take one environment's definitions and make another's match.
Secrets and keys are never copied: they belong to the environment they were created in. Signing secrets of hooks are carried, so a sender
set up once keeps working.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from nesto.container import Nesto
from nesto.control.code.models import CodeFile
from nesto.control.definitions import bodies
from nesto.control.definitions.client import PlatformApi, problem_text, rows_of
from nesto.control.services import ServiceError
from nesto.platform.fields import upsert

#: A resource with this tag is a knowledge base's own table, which it makes the first time it is used.
KNOWLEDGE_TAG = "knowledge"


@dataclass(frozen=True)
class Kind:
    name: str
    path: str  #: under ``/platform/v1/envs/{env}``
    model: type[BaseModel] | None
    natural: tuple[str, ...] = ("name",)  #: what makes two rows the same thing
    item: str = "name"  #: the field that addresses a row in its URL


CODE_FILES = "code_files"
#: In the order things are made: what is named comes before what names it.
KINDS: dict[str, Kind] = {
    kind.name: kind
    for kind in (
        Kind("schemas", "schemas", bodies.SchemaBody),
        Kind("transformers", "transformers", None),
        Kind("policies", "policies", bodies.PolicyBody),
        Kind("resources", "resources", bodies.ResourceBody),
        Kind("routes", "routes", bodies.RouteBody, ("method", "path"), "id"),
        Kind("flows", "flows", bodies.FlowBody),
        Kind("buckets", "buckets", bodies.BucketBody),
        Kind("mail_templates", "mail-templates", bodies.MailTemplateBody),
        Kind("subscriptions", "subscriptions", bodies.SubscriptionBody),
        Kind("webhooks", "webhooks", bodies.WebhookBody),
        Kind("inbound_hooks", "inbound-hooks", bodies.InboundHookBody, ("slug",), "slug"),
        Kind("schedules", "schedules", bodies.ScheduleBody),
        Kind(CODE_FILES, "", None),
        Kind("connections", "connections", bodies.AgentConnectionBody),
        Kind("knowledge_bases", "knowledge-bases", bodies.KnowledgeBaseBody),
        Kind("agents", "agents", bodies.AgentBody),
    )
}
#: Kinds that may not exist on an instance: not found there means none.
OPTIONAL = ("transformers",)
#: What a row has that is not its definition.
SKIP = {
    "id", "env", "environment", "created_at", "updated_at", "deleted_at", "received", "last_received_at", "last_run_at", "last_status", "run_count",
    "version", "url",
}  # fmt: skip
HOOKS = ("webhooks", "inbound_hooks")

Rowset = dict[str, list[dict[str, Any]]]


def kinds_for(include: list[str] | None) -> list[str] | None:
    """Kind names as the API and Studio spell them (``mail-templates`` or ``mail_templates``)."""
    return None if include is None else [name.replace("-", "_") for name in include]


def label(kind: str, row: dict[str, Any]) -> str:
    return " ".join(str(row.get(part)) for part in KINDS[kind].natural)


def values(kind: str, row: dict[str, Any]) -> dict[str, Any]:
    """The definition alone, in the shape its owner takes, with every default written out."""
    model = KINDS[kind].model
    if model is None:
        return {k: v for k, v in row.items() if k not in SKIP}
    known = {k: v for k, v in row.items() if k in model.model_fields and v is not None and k not in ("provision_table", "apply_schema")}
    if kind != "connections":  # there it is the name of an environment secret
        known.pop("secret", None)
    try:
        out = model.model_validate(known).model_dump(mode="json", by_alias=True)
    except ValidationError:
        out = known
    for flag in ("provision_table", "apply_schema"):
        out.pop(flag, None)
    if kind in HOOKS:
        out.pop("secret", None)
    return out


async def read(n: Nesto, env: str, *, include: list[str] | None = None) -> Rowset:
    """Every definition of *env*, by kind, as :func:`values` gives them plus ``id`` where the owner addresses the row by it."""
    api = PlatformApi(n, env)
    out: Rowset = {}
    for name, kind in KINDS.items():
        if include is not None and name not in include:
            continue
        if name == CODE_FILES:
            rows = [{"name": f.name, "description": f.description, "source": f.source} for f in await CodeFile.filter(env=env)]
        else:
            try:
                rows = rows_of(await api.call("GET", kind.path))
            except ServiceError as exc:
                if name in OPTIONAL and exc.status == 404:
                    rows = []
                else:
                    raise
        if name == "resources":
            rows = [row for row in rows if KNOWLEDGE_TAG not in (row.get("tags") or [])]
        out[name] = [{**values(name, row), **({"id": row["id"]} if row.get("id") else {})} for row in rows]
    return out


async def hook_secrets(n: Nesto, env: str) -> dict[str, dict[str, str]]:
    """The signing secrets of an environment's hooks, by kind and name. Empty when hustl can't give them: hooks then get new ones."""
    api = PlatformApi(n, env)
    try:
        answer = await api.services.call("GET", "/internal/v1/hook-secrets", env=env, params={"env": env})
    except ServiceError as exc:
        if exc.status == 404:
            return {}
        raise
    return {kind: dict((answer or {}).get(kind) or {}) for kind in HOOKS}


def _index(kind: str, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {label(kind, row): row for row in rows}


def _bare(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k != "id"}


def difference(source: Rowset, target: Rowset) -> dict[str, dict[str, Any]]:
    """What copying would do, per kind: names it would add, names it would change, and how many stay as they are."""
    result: dict[str, dict[str, Any]] = {}
    for kind, rows in source.items():
        before = _index(kind, target.get(kind, []))
        created, updated, same = [], [], 0
        for name, row in _index(kind, rows).items():
            if name not in before:
                created.append(name)
            elif _bare(row) == _bare(before[name]):
                same += 1
            else:
                updated.append(name)
        result[kind] = {"created": sorted(created), "updated": sorted(updated), "unchanged": same}
    return result


class Refused(Exception):
    """An owner would not take a definition. ``status`` is its answer's."""

    def __init__(self, kind: str, name: str, exc: ServiceError) -> None:
        super().__init__(f"{kind} {name!r} was refused: {problem_text(exc)}")
        self.status = exc.status if exc.status in (403, 409, 422, 502, 504) else 422


async def write(
    n: Nesto,
    env: str,
    wanted: Rowset,
    current: Rowset,
    *,
    secrets: dict[str, dict[str, str]] | None = None,
    had: dict[str, dict[str, str]] | None = None,
    remove: bool = False,
    tables: bool = False,
) -> dict[str, int]:
    """Make *env* hold *wanted*, given what it holds now. Returns how many of each kind it was given.

    Only what differs is sent. *secrets* are the hooks' signing secrets to set, *had* the ones there now. *remove* also deletes what *wanted*
    lacks. *tables* makes the table of every resource added; otherwise no table is touched.
    """
    api = PlatformApi(n, env)
    counts: dict[str, int] = {}
    links: list[tuple[str, dict[str, Any]]] = []
    for kind, rows in wanted.items():
        spec, before = KINDS[kind], _index(kind, current.get(kind, []))
        for name, row in _index(kind, rows).items():
            body, old = _bare(row), before.get(name)
            signing = (secrets or {}).get(kind, {}).get(name)
            resign = signing is not None and signing != (had or {}).get(kind, {}).get(name)
            if old is not None and _bare(old) == body and not resign:
                continue
            if kind == CODE_FILES:
                await upsert(CodeFile, {"description": body.get("description") or "", "source": body.get("source") or ""}, env=env, name=name)
                continue
            if resign:
                body["secret"] = signing
            if kind == "resources":
                body["provision_table" if old is None else "apply_schema"] = tables and old is None
                if old is None and body.get("relations"):
                    # It may point at a table made after it: linked once all exist.
                    links.append((name, {**body, "provision_table": False}))
                    body = {**body, "relations": []}
            try:
                if old is None:
                    await api.call("POST", spec.path, body)
                else:
                    await api.call("PUT", f"{spec.path}/{old.get(spec.item) or name}", body)
            except ServiceError as exc:
                raise Refused(kind, name, exc) from exc
        counts[kind] = len(rows)
    for name, body in links:
        try:
            await api.call("PUT", f"resources/{name}", body)
        except ServiceError as exc:
            raise Refused("resources", name, exc) from exc
    if remove:
        for kind in reversed(list(wanted)):
            spec, keep = KINDS[kind], set(_index(kind, wanted[kind]))
            for name, row in _index(kind, current.get(kind, [])).items():
                if name in keep:
                    continue
                if kind == CODE_FILES:
                    await CodeFile.filter(env=env, name=name).delete()
                    continue
                try:
                    await api.call("DELETE", f"{spec.path}/{row.get(spec.item) or name}")
                except ServiceError as exc:
                    if exc.status != 404:
                        raise Refused(kind, name, exc) from exc
    return counts


async def deleted_tables(n: Nesto, env: str, resources: list[dict[str, Any]]) -> set[str]:
    """Resources whose table somebody deliberately dropped."""
    api = PlatformApi(n, env)
    return {r["name"] for r in resources if (await api.call("GET", f"resources/{r['name']}/schema")).get("state") == "dropped"}


async def copy_environment(n: Nesto, source: str, target: str) -> dict[str, Any]:
    """Everything *source* defines, into the new environment *target*, with empty tables. Returns counts per kind and, under ``tables``, how
    many tables were made and which could not be, with why: the environment is still usable and Studio's Tables page offers to apply them.
    """
    wanted = await read(n, source)
    gone = await deleted_tables(n, source, wanted["resources"])
    wanted["resources"] = [r for r in wanted["resources"] if r["name"] not in gone]
    current = await read(n, target)
    copied: dict[str, Any] = await write(
        n, target, wanted, current, secrets=await hook_secrets(n, source), had=await hook_secrets(n, target), tables=True
    )
    api, made, failed = PlatformApi(n, target), 0, []
    for resource in wanted["resources"]:
        try:
            report = await api.call("GET", f"resources/{resource['name']}/schema")
        except ServiceError as exc:
            failed.append({"resource": resource["name"], "error": problem_text(exc)})
            continue
        missing = [c for c in report.get("changes") or [] if c.get("op") == "create_table"]
        if missing:
            failed.append({"resource": resource["name"], "error": missing[0].get("blocked") or "the table was not made"})
        else:
            made += 1
    copied["tables"] = {"created": made, "failed": failed}
    return copied
