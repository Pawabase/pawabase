"""What makes a set of files an app rather than one environment's definitions::

    project "Storefront" {
        description: "An online shop backend"
        version: "2.0.0"
        environments: ["development", "production"]
    }

    variable SITE_URL { default: "https://example.com", values: { production: "https://shop.example" } }
    variable PAYSTACK_KEY { secret: true }

    secret PAYSTACK_KEY { value: "${PAYSTACK_KEY}" }

    seed products {
        rows: [{ name: "Tee", price: 5000 }]
    }

``${NAME}`` in any other declaration is replaced, at plan and deploy, by the value the variable has
for that environment: the one given now, else the one it was last deployed with, else ``values`` for
that environment (by its name in the project, ``production``, or its full name), else ``default``.
Secret values are never kept and never written back.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pawabase_server.pwa import syntax

#: Declarations that describe the app itself; nothing in the environment mirrors them.
WORDS = ("project", "variable", "seed")
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
ENVIRONMENT = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
#: Kinds with a signing secret that code may give, from a variable: written, never read back.
WRITE_ONLY = {"webhook": "secret", "inbound_hook": "secret"}
#: A secret's value in code: one variable and nothing else, so no credential is ever written down.
ONLY_REFERENCE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")

PROPERTIES = {
    "project": {"name", "description", "version", "environments"},
    "variable": {"name", "description", "default", "secret", "values"},
    "seed": {"name", "rows"},
}


@dataclass
class Variable:
    name: str
    description: str = ""
    secret: bool = False
    default: str | None = None
    values: dict[str, str] = field(default_factory=dict)  #: by environment name
    file: str = ""
    line: int = 1


@dataclass
class Seed:
    table: str
    rows: list[dict[str, Any]]
    file: str = ""
    line: int = 1


@dataclass
class App:
    name: str = ""
    description: str = ""
    version: str = ""
    environments: list[str] = field(default_factory=list)
    variables: dict[str, Variable] = field(default_factory=dict)
    seeds: dict[str, Seed] = field(default_factory=dict)

    def describe(self, values: Mapping[str, str]) -> dict[str, Any]:
        """What someone installing needs to know. Never carries a secret's value."""
        return {
            "project": {
                "name": self.name,
                "description": self.description,
                "version": self.version,
                "environments": self.environments,
            },
            "variables": [
                {
                    "name": v.name,
                    "description": v.description,
                    "secret": v.secret,
                    "default": None if v.secret else v.default,
                    "set": v.name in values,
                }
                for v in self.variables.values()
            ],
        }


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def read(
    files: Mapping[str, str], blocks: dict[str, list[str]]
) -> tuple[App, list[tuple[str, int, str]]]:
    """The app declarations of the files, and the problems in them as ``(file, line, message)``.
    Files that do not parse are left to the definitions reader to report."""
    app = App()
    problems: list[tuple[str, int, str]] = []
    seen_project = False
    for file, text in sorted(files.items()):
        try:
            items = syntax.parse(text, blocks, file)
        except syntax.PwaError:
            continue
        for item in items:
            if item.kind not in WORDS:
                continue
            data, key = item.data, item.key

            def wrong(message: str, *, file: str = file, line: int = item.line) -> None:
                problems.append((file, line, message))

            unknown = sorted(set(data) - PROPERTIES[item.kind])
            if unknown:
                wrong(f"{item.kind} has no property `{unknown[0]}`")
                continue
            if item.kind == "project":
                if seen_project:
                    wrong("there is already a project declaration: one set of files is one app")
                    continue
                seen_project = True
                envs = data.get("environments") or []
                if not isinstance(envs, list) or not all(
                    isinstance(e, str) and ENVIRONMENT.match(e) for e in envs
                ):
                    wrong("environments is a list of lowercase names, such as `production`")
                    envs = []
                app.name = str(key)
                app.description = str(data.get("description") or "")
                app.version = str(data.get("version") or "")
                app.environments = list(dict.fromkeys(envs))
            elif item.kind == "variable":
                values = data.get("values") or {}
                if not NAME.match(str(key)):
                    wrong("variable names are letters, digits and _")
                elif key in app.variables:
                    wrong(f"variable `{key}` is already declared")
                elif not isinstance(values, dict):
                    wrong("values is a mapping of environment name to value")
                elif data.get("secret") and (data.get("default") not in (None, "") or values):
                    wrong(f"variable `{key}` is secret, so its value can't be written in code")
                else:
                    default = data.get("default")
                    app.variables[key] = Variable(
                        key,
                        str(data.get("description") or ""),
                        bool(data.get("secret")),
                        None if default is None else _text(default),
                        {k: _text(v) for k, v in values.items()},
                        file,
                        item.line,
                    )
            else:
                rows = data.get("rows")
                if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                    wrong("seed takes `rows: [ { … } ]`")
                elif key in app.seeds:
                    wrong(f"seed `{key}` is already declared")
                else:
                    app.seeds[key] = Seed(key, rows, file, item.line)
    return app, problems


def resolve(
    app: App,
    env: str | Sequence[str],
    given: Mapping[str, Any] | None,
    stored: Mapping[str, str] | None,
) -> dict[str, str]:
    """The value of every variable that has one, for environment *env*: its names, the short one
    first (``production``, as the project knows it) and then the full one (``acme-shop-production``)."""
    names = [env] if isinstance(env, str) else [n for n in env if n]
    values: dict[str, str] = {}
    for name, variable in app.variables.items():
        found = _first(given or {}, [name])
        if found is None:
            found = _first(stored or {}, [name])
        if found is None:
            found = _first(variable.values, names)
        if found is None:
            found = variable.default
        if found is not None:
            values[name] = found
    return values


def _first(source: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    for key in keys:
        if source.get(key) not in (None, ""):
            return _text(source[key])
    return None


def keep(app: App, values: Mapping[str, str]) -> dict[str, str]:
    """The values worth remembering for the next pull and deploy: never a secret's."""
    return {n: v for n, v in values.items() if n in app.variables and not app.variables[n].secret}


def references(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(REFERENCE.findall(value))
    if isinstance(value, dict):
        return set().union(*(references(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(references(v) for v in value)) if value else set()
    return set()


def fill(value: Any, values: Mapping[str, str]) -> Any:
    """*value* with every ``${NAME}`` that has a value replaced. Other ``${…}`` text is left alone."""
    if isinstance(value, str):
        return REFERENCE.sub(lambda m: values.get(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: fill(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, values) for v in value]
    return value
