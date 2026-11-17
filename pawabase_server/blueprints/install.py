"""Installing a blueprint: building new environments from it, part by part.

Every part goes through the Platform API's own handlers (called in-process), or for definitions through the same validators the API
uses, so a blueprint can set exactly what the API can and is checked exactly as strictly. Parts are applied in dependency order:
settings and sign-in first, then secrets and roles, schemas and policies, AI models (which name policies), the remaining definitions
(which may name models, policies and roles), and last what reads them (channels, alarms, machines, keys) and the sample data.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pawabase_server.blueprints.document import DEFINITIONS, BlueprintError, Document
from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.data import schema
from pawabase_server.data.store import SqlError
from pawabase_server.db.models import Environment, Resource
from pawabase_server.environments import blueprints as legacy
from pawabase_server.environments.state import bump

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

SECTION_BY_PATH = {path: section for section, path, _ in DEFINITIONS}
FIRST = ("schemas", "policies")


def _detail(exc: ServiceError) -> str:
    body = exc.body
    if isinstance(body, dict):
        detail = body.get("detail", body.get("message", body))
        if isinstance(detail, list) and detail and isinstance(detail[0], dict):
            first = detail[0]
            return (
                f"{'.'.join(str(p) for p in first.get('loc', [])[1:])}: {first.get('msg')}".lstrip(
                    ": "
                )
            )
        if isinstance(detail, dict):
            return str(detail.get("message") or detail.get("problem") or detail)
        return str(detail)
    return str(body)


class _Api:
    """The Platform API, called in-process with the installation's own service credential."""

    def __init__(self, platform: Platform) -> None:
        self.client = ServiceClient(
            "http://blueprint.internal",
            secret=platform.settings.internal_secret,
            issuer="blueprint",
            app=platform.app,
            timeout=60,
        )

    async def call(self, method: str, path: str, where: str, body: Any = None) -> Any:
        try:
            return await self.client.request(method, f"/platform/v1{path}", json=body)
        except ServiceError as exc:
            raise BlueprintError(where, _detail(exc)) from exc

    async def close(self) -> None:
        await self.client.close()


async def _definitions(
    platform: Platform,
    environment: Environment,
    doc: Document,
    paths: tuple[str, ...],
    report: dict[str, Any],
) -> None:
    relations: dict[str, list[dict[str, Any]]] = {}
    for path in paths:
        section = SECTION_BY_PATH[path]
        for index, raw in enumerate(doc.definitions.get(path, [])):
            item = dict(raw)
            if path == "resources":
                # Relations may name tables that come later, so tables are made first and linked after.
                relations[item.get("name", "")] = item.pop("relations", []) or []
            try:
                row, reveal = await legacy._create(platform, environment, path, index, item)
            except legacy.BlueprintError as exc:
                label = item.get("name") or item.get("slug") or item.get("path") or index
                raise BlueprintError(f"{section}[{label}]", exc.message) from exc
            if reveal:
                key = getattr(row, "slug", None) or getattr(row, "name", str(index))
                report["secrets"].setdefault(environment.name, {})[f"{section}:{key}"] = reveal
    for name, links in relations.items():
        if links:
            await Resource.filter(environment=environment, name=name).update(relations=links)
    await bump(environment.id)
    if "resources" in paths and doc.definitions.get("resources"):
        state = await platform.state(environment.name)
        for table in doc.definitions["resources"]:
            try:
                store = await state.store(table["name"])
                await schema.apply_safe(
                    environment.name, store.source, store.spec, actor=None, origin="blueprint"
                )
            except SqlError as exc:
                raise BlueprintError(
                    f"tables[{table['name']}]", f"could not create its table: {exc}"
                ) from exc


async def install(
    platform: Platform, environments: list[Environment], doc: Document
) -> dict[str, Any]:
    """Build each of the **new** *environments* from *doc* (variables already filled in).

    Raises :class:`BlueprintError` at the first problem; the caller removes the half-built environments.
    """
    report: dict[str, Any] = {"installed": doc.counts(), "secrets": {}, "keys": {}, "warnings": []}
    api = _Api(platform)
    try:
        for environment in environments:
            env = environment.name
            patch = {
                k: v
                for k, v in (("settings", doc.settings), ("infra", doc.infra), ("auth", doc.auth))
                if v
            }
            if patch:
                await api.call("PATCH", f"/envs/{env}", "settings/infra/auth", patch)
            for name, spec in doc.secrets.items():
                await api.call(
                    "PUT",
                    f"/envs/{env}/secrets/{name}",
                    f"secrets.{name}",
                    {k: v for k, v in spec.items() if v is not None},
                )
            for role in doc.roles:
                await api.call("PUT", f"/envs/{env}/auth/roles", f"roles[{role.get('name')}]", role)
            for perm in doc.org_permissions:
                body = {k: v for k, v in perm.items() if k != "key"}
                await api.call(
                    "PUT",
                    f"/envs/{env}/auth/org-permissions/{perm['key']}",
                    f"org_permissions[{perm['key']}]",
                    body,
                )
            for role in doc.org_roles:
                body = {k: v for k, v in role.items() if k != "key"}
                await api.call(
                    "PUT",
                    f"/envs/{env}/auth/org-roles/{role['key']}",
                    f"org_roles[{role['key']}]",
                    body,
                )

            await _definitions(platform, environment, doc, FIRST, report)
            for provider in doc.ai_providers:
                await api.call(
                    "POST",
                    f"/envs/{env}/ai/providers",
                    f"ai.providers[{provider.get('name')}]",
                    provider,
                )
            for model in doc.ai_models:
                await api.call(
                    "POST", f"/envs/{env}/ai/models", f"ai.models[{model.get('alias')}]", model
                )
            rest = tuple(path for _, path, _ in DEFINITIONS if path not in FIRST)
            await _definitions(platform, environment, doc, rest, report)

            if doc.mail_kit is not None:
                await api.call("PUT", f"/envs/{env}/mail/kit", "mail.kit", doc.mail_kit)
            for channel in doc.realtime_channels:
                await api.call(
                    "POST",
                    f"/envs/{env}/realtime-channels",
                    f"realtime_channels[{channel.get('pattern')}]",
                    channel,
                )
            if doc.status_page is not None:
                await api.call("PUT", f"/envs/{env}/status-page", "status_page", doc.status_page)
            for alarm in doc.alarms:
                await api.call("POST", f"/envs/{env}/alarms", f"alarms[{alarm.get('name')}]", alarm)
            for machine in doc.machines:
                made = await api.call(
                    "POST",
                    f"/envs/{env}/auth/machines",
                    f"machines[{machine.get('name')}]",
                    machine,
                )
                if isinstance(made, dict):
                    report["keys"].setdefault(env, {})[f"machine:{machine.get('name')}"] = made
            for key in doc.keys:
                made = await api.call(
                    "POST",
                    f"/envs/{env}/keys",
                    f"keys[{key.get('name')}]",
                    {**key, "environments": None},
                )
                if isinstance(made, dict):
                    report["keys"].setdefault(env, {})[f"key:{key.get('name')}"] = made
    finally:
        await api.close()

    if doc.definitions.get("webhooks"):
        report["warnings"].append(
            "Webhooks were installed switched off. Review their URLs, then enable them."
        )
    if doc.data and environments:
        await _load_data(platform, environments[0], doc)
        if len(environments) > 1:
            report["warnings"].append(
                f"Sample data was loaded into {environments[0].name} only; the other environments start empty."
            )
    return report


async def _load_data(platform: Platform, environment: Environment, doc: Document) -> None:
    """Insert the sample rows as written, ids included, without events."""
    state = await platform.state(environment.name)
    for name, rows in doc.data.items():
        try:
            store = await state.store(name)
        except Exception as exc:
            raise BlueprintError(f"data.{name}", "no table of that name") from exc
        for index, row in enumerate(rows):
            try:
                await store.create(row)
            except Exception as exc:
                raise BlueprintError(f"data.{name}[{index}]", str(exc)) from exc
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
