"""What definitions that tablo does not hold yet need of an environment's tables, and making it so."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from nesto.container import Nesto
from nesto.control.definitions.fields import compile_schemas
from nesto.control.services import services_of

#: What may be done to tables the live definitions use.
ADDITIVE = ("create_table", "add_column", "add_index")
#: Changes that only tidy what the new definitions no longer use: left alone, not applied.
IGNORED = ("drop_column", "drop_index", "replace_index", "drop_table")


async def plan(n: Nesto, env: str, resources: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """``([{"resource", "changes"}], problems)``: every table change each definition asks for, as tablo shows them."""
    if not resources:
        return [], []
    answer = await services_of(n).call("POST", "/internal/v1/schema/plan", env=env, json={"env": env, "resources": resources})
    return answer["data"], list(answer.get("problems") or [])


async def apply(n: Nesto, env: str, resource: dict[str, Any], changes: list[str], *, origin: str, actor: str | None) -> bool:
    """Run the chosen changes as one recorded migration. Raises :class:`ServiceError` when tablo refuses. Whether one ran."""
    body = {"env": env, "resource": resource, "changes": changes, "origin": origin, "actor": actor}
    return bool((await services_of(n).call("POST", "/internal/v1/schema/apply", env=env, json=body)).get("migration"))


@dataclass
class Report:
    """What serving definitions over an environment's tables would do to them, and what stops it."""

    #: ``[{"resource", "id", "op", "column", "detail"}]``: additions that will be made.
    changes: list[dict[str, Any]] = field(default_factory=list)
    #: Plain-language reasons it cannot go ahead.
    problems: list[str] = field(default_factory=list)
    #: ``[(definition, [change ids])]``: what to apply, per resource.
    plan: list[tuple[dict[str, Any], list[str]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def view(self) -> dict[str, Any]:
        return {"ok": self.ok, "problems": self.problems, "changes": self.changes}


async def check(n: Nesto, env: str, definitions: dict[str, list[dict[str, Any]]]) -> Report:
    """Whether *definitions* can be served over *env*'s tables with additions alone."""
    report = Report()
    schema_problems: list[Any] = []
    compile_schemas({s["name"]: s.get("fields") or [] for s in definitions.get("schemas", [])}, problems=schema_problems)
    report.problems += [f"schema: {problem}" for problem in schema_problems]
    resources = definitions.get("resources", [])
    planned, problems = await plan(n, env, resources)
    report.problems += problems
    by_name = {r["name"]: r for r in resources}
    for table in planned:
        name, chosen = table["resource"], []
        for change in table["changes"]:
            if change["op"] in IGNORED:
                continue
            if change.get("blocked"):
                report.problems.append(f"{name}: {change['blocked']}")
            elif change["op"] in ADDITIVE:
                chosen.append(change["id"])
                report.changes.append({"resource": name, **{k: change.get(k) for k in ("id", "op", "column", "detail")}})
            else:
                report.problems.append(
                    f"{name}: {change['detail']}. The live version still uses that column, so a side-by-side version can only add to tables."
                )
        if chosen:
            report.plan.append((by_name[name], chosen))
    return report


async def apply_additions(n: Nesto, env: str, report: Report, *, actor: str | None) -> int:
    """Make the additions a checked report listed. Returns how many table changes ran."""
    return sum([await apply(n, env, resource, ids, origin="version", actor=actor) for resource, ids in report.plan])
