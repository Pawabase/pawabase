"""Appwrite permissions, as Pawabase policies.

An Appwrite collection (or bucket) carries permission strings such as ``read("any")``, ``create("users")``,
``update("user:5e5ea5c16897e")``, ``delete("team:abc/owner")`` or ``read("label:admin")``. Each becomes a condition:

=====================  =======================================================================
``any``                anyone
``guests``             callers who are not signed in
``users``              anyone signed in (``users/verified``: the same; see the note it leaves)
``user:ID``            that person (their id turned into their Pawabase id)
``team:ID``            people holding the team's role (``team_<name>``)
``team:ID/ROLE``       people holding ``team_<name>_<role>``
``member:ID``          the person behind that team membership
``label:NAME``         people holding the role ``NAME``
=====================  =======================================================================

Teams and labels become roles because Appwrite checks them for the user, whatever they are doing, and Pawabase roles are
the same (an organization would need the person to be signed in to it). The teams are still copied as organizations, so
their members can be listed.

When a collection has document security on, every document carries its own permissions too. They are copied into the
fields ``acl_read``, ``acl_update`` and ``acl_delete`` (``any``, ``guests``, ``users``, a Pawabase user id, or
``role:NAME``), and the rule for each operation also lets in whoever a row's own list names.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pawabase_server.importer.model import Rule
from pawabase_server.importer.rules_sql import all_of, any_of

_PERMISSION = re.compile(r'^\s*(read|create|update|delete|write)\(\s*"(.+)"\s*\)\s*$')

#: Appwrite permission -> the Pawabase operations it covers.
ACTIONS: dict[str, tuple[str, ...]] = {
    "read": ("list", "get"),
    "create": ("create",),
    "update": ("update",),
    "delete": ("delete",),
    "write": ("create", "update", "delete"),
}

#: The per-row permission fields, by operation.
ACL_FIELDS = {"list": "acl_read", "get": "acl_read", "update": "acl_update", "delete": "acl_delete"}


def parse(permission: str) -> tuple[str, str] | None:
    """``("read", "user:abc")`` for ``read("user:abc")``; None for a string that isn't a permission."""
    m = _PERMISSION.match(permission or "")
    return (m.group(1), m.group(2)) if m else None


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_") or "x"


@dataclass
class Directory:
    """How Appwrite's ids turn into Pawabase's, for one migration."""

    user_id: Callable[[str], str]
    #: Team id -> the team's name, to name its roles.
    teams: dict[str, str] = field(default_factory=dict)
    #: Membership id -> the Appwrite user id it belongs to.
    memberships: dict[str, str] = field(default_factory=dict)
    roles: dict[str, str] = field(
        default_factory=dict
    )  #: every role a permission named, with a description

    def team_role(self, team: str, role: str | None = None) -> str:
        base = f"team_{_slug(self.teams.get(team, team))}"
        name = f"{base}_{_slug(role)}" if role else base
        name = name[:63]
        label = self.teams.get(team, team)
        self.roles.setdefault(
            name,
            f"Members of the Appwrite team {label}" + (f" with the role {role}" if role else ""),
        )
        return name

    def label_role(self, label: str) -> str:
        name = _slug(label)[:63]
        self.roles.setdefault(name, f"People with the Appwrite label {label}")
        return name


@dataclass
class Converted:
    condition: Any
    exact: bool = True
    notes: list[str] = field(default_factory=list)


def role_condition(role: str, directory: Directory) -> Converted:
    """The condition one Appwrite role string stands for."""
    role = role.strip()
    if role == "any":
        return Converted(True)
    if role == "guests":
        return Converted({"authenticated": False})
    if role == "users":
        return Converted({"authenticated": True})
    if role.startswith("users/"):
        return Converted(
            {"authenticated": True},
            exact=False,
            notes=[
                f"{role}: Pawabase rules don't see whether an email is confirmed; turn on 'require email "
                "verification' in Auth settings so unconfirmed people can't sign in at all"
            ],
        )
    if role.startswith("user:"):
        ident, _, status = role[5:].partition("/")
        notes = [f"{role}: the /{status} part is not checked"] if status else []
        return Converted(
            all_of([{"authenticated": True}, {"eq": ["$auth.user_id", directory.user_id(ident)]}]),
            exact=not status,
            notes=notes,
        )
    if role.startswith("team:"):
        team, _, sub = role[5:].partition("/")
        return Converted({"role": directory.team_role(team, sub or None)})
    if role.startswith("member:"):
        owner = directory.memberships.get(role[7:])
        if owner is None:
            return Converted(False, exact=False, notes=[f"{role}: no such team membership"])
        return Converted(
            all_of([{"authenticated": True}, {"eq": ["$auth.user_id", directory.user_id(owner)]}])
        )
    if role.startswith("label:"):
        return Converted({"role": directory.label_role(role[6:])})
    return Converted(False, exact=False, notes=[f"{role}: a role this migration doesn't know"])


def acl_token(role: str, directory: Directory) -> str | None:
    """What a document's own permission role is stored as in its ``acl_*`` field."""
    role = role.strip()
    if role in ("any", "guests", "users"):
        return role
    if role.startswith("users/"):
        return "users"
    if role.startswith("user:"):
        return directory.user_id(role[5:].partition("/")[0])
    if role.startswith("member:"):
        owner = directory.memberships.get(role[7:])
        return directory.user_id(owner) if owner else None
    if role.startswith("team:"):
        team, _, sub = role[5:].partition("/")
        return f"role:{directory.team_role(team, sub or None)}"
    if role.startswith("label:"):
        return f"role:{directory.label_role(role[6:])}"
    return None


def acl_lists(permissions: Iterable[str], directory: Directory) -> dict[str, list[str]]:
    """A document's ``$permissions`` as the values of its ``acl_read`` / ``acl_update`` / ``acl_delete`` fields."""
    out: dict[str, list[str]] = {"acl_read": [], "acl_update": [], "acl_delete": []}
    for permission in permissions or []:
        parsed = parse(permission)
        if parsed is None:
            continue
        action, role = parsed
        token = acl_token(role, directory)
        if token is None:
            continue
        targets = {
            "read": ("acl_read",),
            "update": ("acl_update",),
            "delete": ("acl_delete",),
            "write": ("acl_update", "acl_delete"),
        }.get(action, ())
        for name in targets:
            if token not in out[name]:
                out[name].append(token)
    return out


def _row_grants(field_name: str, roles: Iterable[str]) -> Any:
    """Who a row's own ``acl_*`` list lets in."""
    path = f"$record.{field_name}"
    parts: list[Any] = [
        {"contains": [path, "any"]},
        all_of([{"authenticated": False}, {"contains": [path, "guests"]}]),
        all_of([{"authenticated": True}, {"contains": [path, "users"]}]),
        all_of([{"authenticated": True}, {"contains": [path, "$auth.user_id"]}]),
    ]
    for role in sorted(roles):
        parts.append(all_of([{"role": role}, {"contains": [path, f"role:{role}"]}]))
    return any_of(parts)


def collection_rules(
    permissions: list[str], directory: Directory, *, document_security: bool, enabled: bool = True
) -> dict[str, Rule]:
    """The rule for each operation on a collection."""
    granted: dict[str, list[Any]] = {op: [] for op in ("list", "get", "create", "update", "delete")}
    notes: dict[str, list[str]] = {op: [] for op in granted}
    exact: dict[str, bool] = {op: True for op in granted}
    sources: dict[str, list[str]] = {op: [] for op in granted}
    for permission in permissions or []:
        parsed = parse(permission)
        if parsed is None:
            for op in granted:
                notes[op].append(f"not a permission: {permission}")
            continue
        action, role = parsed
        converted = role_condition(role, directory)
        for op in ACTIONS[action]:
            granted[op].append(converted.condition)
            exact[op] = exact[op] and converted.exact
            notes[op].extend(converted.notes)
            sources[op].append(permission)
    rules: dict[str, Rule] = {}
    for op, parts in granted.items():
        condition = any_of(parts)
        if document_security and op in ACL_FIELDS:
            condition = any_of([condition, _row_grants(ACL_FIELDS[op], directory.roles)])
            sources[op].append("each document's own permissions")
        if not enabled:
            condition = False
            sources[op].append("the collection was disabled")
        rules[op] = Rule(
            condition=condition,
            exact=exact[op],
            source="; ".join(sources[op]) or "no permission allows it",
            note="; ".join(dict.fromkeys(notes[op])),
        )
    return rules


def bucket_rules(
    permissions: list[str], directory: Directory, *, file_security: bool
) -> tuple[dict[str, Rule], bool]:
    """A bucket's rules (read, write, list, update, delete) and whether anyone may read (a public bucket)."""
    by_op = collection_rules(permissions, directory, document_security=False)
    rules = {
        "read": by_op["get"],
        "list": by_op["list"],
        "write": by_op["create"],
        "update": by_op["update"],
        "delete": by_op["delete"],
    }
    if file_security:
        for rule in rules.values():
            rule.exact = False
            rule.note = "; ".join(
                filter(
                    None,
                    [
                        rule.note,
                        "files carried their own permissions, which a bucket rule can't hold: only the bucket's "
                        "own permissions were kept, so people a file alone let in are now refused",
                    ],
                )
            )
    return rules, rules["read"].condition is True
