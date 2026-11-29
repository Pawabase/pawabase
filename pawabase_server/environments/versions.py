"""Serve another environment's definitions as ``/rest/<name>``, next to the live ``v1``, over this environment's tables.

Two versions share one set of tables, so a version can only be released when it needs nothing but additions to them: new tables,
new columns, new indexes. A change that would rename, retype or drop something the live definitions use is refused, and says which.
Columns the new version no longer mentions are simply left where they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pawabase_server.core.schemas import compile_schemas
from pawabase_server.data import schema as table_schema
from pawabase_server.data.store import ResourceSpec
from pawabase_server.db.models import Environment, Secret
from pawabase_server.environments.snapshots import DEFINITIONS
from pawabase_server.environments.state import EnvironmentState, attach_project
from pawabase_server.policies import Policy, PolicyEngine, python_policies

#: ``v1`` is the live definitions and cannot be released over; any other number can.
NAME = re.compile(r"^v([2-9]|[1-9][0-9]+)$")
#: What a version may ask of tables the live definitions use.
ADDITIVE = ("create_table", "add_column", "add_index")
#: Table changes that only tidy what the new version no longer uses: left alone, not applied.
IGNORED = ("drop_column", "drop_index", "replace_index", "drop_table")


async def state_from_snapshot(
    platform: Any,
    environment: Environment,
    snapshot: dict[str, Any],
    *,
    name: str | None = None,
    scope: str | None = None,
) -> EnvironmentState:
    """An executable state for *environment* built from frozen definitions, without copying them into its live rows."""
    state = EnvironmentState(
        platform=platform,
        environment=environment,
        env_name=environment.name,
        version=environment.version,
        version_name=name,
        cache_scope=scope,
    )
    definitions = snapshot.get("definitions") or {}
    materialized = {
        kind: [model(**dict(row)) for row in definitions.get(kind, [])]
        for kind, (model, _columns) in DEFINITIONS.items()
    }
    state.resources = {item.name: item for item in materialized["resources"]}
    state.specs = {item.name: ResourceSpec.from_model(item) for item in materialized["resources"]}
    state.routes = [item for item in materialized["routes"] if item.enabled]
    state.flows = {item.name: item for item in materialized["flows"]}
    state.schemas = {item.name: list(item.fields_ or []) for item in materialized["schemas"]}
    state.transformers = {
        item.name: dict(item.definition or {}) for item in materialized["transformers"]
    }
    state.policies = {
        item.name: Policy(item.name, item.condition, item.description)
        for item in materialized["policies"]
    }
    state.buckets = {item.name: item for item in materialized["buckets"]}
    state.mail_templates = {item.name: item for item in materialized["mail_templates"]}
    state.subscriptions = [item for item in materialized["subscriptions"] if item.enabled]
    state.webhooks = [item for item in materialized["webhooks"] if item.enabled]
    state.inbound_hooks = {item.slug: item for item in materialized["inbound_hooks"]}
    state.schedules = list(materialized["schedules"])
    state.code_files = {item.name: item for item in materialized.get("code_files", [])}
    await attach_project(platform, state)
    for secret in await Secret.filter(environment_id=environment.id):
        try:
            state.secret_values[secret.name] = platform.box.open(secret.ciphertext, state.env_name)
        except Exception:  # sealed under another master key
            continue
    state.engine = PolicyEngine(state.policies, python=python_policies())
    state.schema_problems = []
    state.compiled_schemas = compile_schemas(state.schemas, problems=state.schema_problems)
    return state


@dataclass
class Report:
    """What releasing a snapshot would do to the environment's tables, and what stops it."""

    #: ``[{"resource", "id", "op", "column", "detail"}]``: additions that will be made.
    changes: list[dict[str, Any]] = field(default_factory=list)
    #: Plain-language reasons the release cannot go ahead.
    problems: list[str] = field(default_factory=list)
    #: ``[(spec, [change ids])]``: what to apply, per resource.
    plan: list[tuple[ResourceSpec, list[str]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def view(self) -> dict[str, Any]:
        return {"ok": self.ok, "problems": self.problems, "changes": self.changes}


async def check(platform: Any, environment: Environment, snapshot: dict[str, Any]) -> Report:
    """Whether *snapshot* can be served over *environment*'s tables with additions alone."""
    report = Report()
    state = await state_from_snapshot(platform, environment, snapshot)
    for problem in state.schema_problems:
        report.problems.append(f"schema: {problem}")
    platform.ensure_code()
    try:
        app = await state.compiled()
        report.problems += [str(p) for p in (app.state.get("problems") or [])]
    except Exception as exc:  # a definition that does not compile cannot be served
        report.problems.append(f"the definitions do not compile: {exc}")
        return report
    source = await state.source()
    for spec in state.specs.values():
        seen = await table_schema.observe(source, spec)
        chosen: list[str] = []
        for change in table_schema.plan(source.dialect, spec, seen, "check", detect_renames=False):
            if change.op in IGNORED:
                continue
            if change.blocked:
                report.problems.append(f"{spec.name}: {change.blocked}")
            elif change.op in ADDITIVE:
                chosen.append(change.id)
                report.changes.append(
                    {
                        "resource": spec.name,
                        "id": change.id,
                        "op": change.op,
                        "column": change.column,
                        "detail": change.detail,
                    }
                )
            else:
                report.problems.append(
                    f"{spec.name}: {change.detail}. The live version still uses that column, so a side-by-side version can only add to tables."
                )
        if chosen:
            report.plan.append((spec, chosen))
    return report


async def apply_additions(
    env: str, platform: Any, environment: Environment, report: Report, *, actor: str | None
) -> int:
    """Make the additions a checked report listed. Returns how many table changes ran."""
    state = await platform.envs.get(env)
    source = await state.source()
    ran = 0
    for spec, ids in report.plan:
        migration = await table_schema.apply(
            env, source, spec, select=ids, actor=actor, origin="version", detect_renames=False
        )
        ran += 1 if migration else 0
    return ran
