"""Machine identities: services and AI agents that call your API as themselves.

A **machine** is a caller that is not a person. It has no password, email or sign-in; it has a name, a ``kind`` (``service`` or ``agent``),
roles and permissions of its own, and optionally an organization. It authenticates with **keys** (``pbm_…``), which an administrator
creates for it, in either of two ways:

* as a bearer credential, ``Authorization: Bearer pbm_…`` (each service's gate swaps it for a short-lived access token, as it does for a person's
  ``pbu_`` key); or
* by exchanging ``client_id`` (the machine's id) and ``client_secret`` (the key) at ``POST /auth/v1/token`` with
  ``grant_type=client_credentials``, which returns an access token of the environment's configured lifetime.

The token is an ordinary user access token for the environment, with ``actor = {"type": "machine", …}`` so policies (``auth.actor_type``),
logs and audit can tell a machine from a person. Only a hash of a key is stored. A key stops working when it is revoked or expires, when its
machine is disabled or deleted, or when the environment turns machines off.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sillo.auth.apikey import generate_api_key, hash_api_key
from tortoise.exceptions import IntegrityError

from kessi.access.orgs import access as org_access
from kessi.access.orgs.models import Organization
from kessi.access.rbac.models import Role
from kessi.container import Kessi
from kessi.control.environments.config import AuthConfig
from kessi.credentials.machines.models import Machine, MachineKey
from kessi.identity.sessions import tokens

PREFIX = "pbm"
KINDS = ("service", "agent")
#: Marks a session id as a machine's, so routes that need a signed-in *person* can refuse it.
SESSION_PREFIX = "machine:"
#: How long the access token an edge mints for a bearer key lives.
EDGE_TOKEN_TTL = 300


class MachineRefused(Exception):
    """The key is unknown, revoked, expired, its machine is unavailable, or the environment does not allow machines."""


def looks_like_key(value: str) -> bool:
    return value.startswith(PREFIX + "_") and 20 <= len(value) <= 120


def covers(scope: str, permission: str) -> bool:
    """``storage:*`` covers ``storage:read``."""
    return scope.endswith(":*") and permission.startswith(scope[:-1])


def _narrow(permissions: list[str], scopes: list[str]) -> list[str]:
    if not scopes:
        return permissions
    return [p for p in permissions if p in scopes or any(covers(s, p) for s in scopes)]


def _clean_names(values: list[str] | None) -> list[str]:
    return sorted({v.strip() for v in values or [] if v and v.strip()})


# ── machines ────────────────────────────────────────────────────────────────


async def create(
    config: AuthConfig,
    *,
    name: str,
    kind: str = "service",
    description: str = "",
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    org: str | None = None,
    app_metadata: dict[str, Any] | None = None,
    created_by: str = "admin",
) -> Machine:
    """Make a machine. Raises ``ValueError`` when the directory's rules refuse it."""
    policy = config.policy("machines")
    if not policy["enabled"]:
        raise ValueError("machine identities are not turned on for this environment")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    held = await Machine.filter(env=config.env).count()
    if held >= policy["max_machines"]:
        raise ValueError(
            f"this environment can have at most {policy['max_machines']} machines; delete one first"
        )
    if org and await Organization.get_or_none(env=config.env, slug=org) is None:
        raise ValueError("no such organization")
    try:
        return await Machine.create(
            env=config.env,
            name=name,
            kind=kind,
            description=description,
            roles=_clean_names(roles),
            permissions=_clean_names(permissions),
            org=org,
            app_metadata=app_metadata or {},
            created_by=created_by,
        )
    except IntegrityError as exc:
        raise ValueError(f"a machine named {name!r} already exists") from exc


async def update(
    config: AuthConfig,
    machine: Machine,
    *,
    name: str | None = None,
    description: str | None = None,
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    org: str | None = None,
    clear_org: bool = False,
    app_metadata: dict[str, Any] | None = None,
    disabled: bool | None = None,
) -> Machine:
    """Change what is given. ``roles`` and ``permissions`` replace the existing lists; ``disabled`` blocks every key at once."""
    if name is not None:
        machine.name = name
    if description is not None:
        machine.description = description
    if roles is not None:
        machine.roles = _clean_names(roles)
    if permissions is not None:
        machine.permissions = _clean_names(permissions)
    if clear_org:
        machine.org = None
    elif org is not None:
        if await Organization.get_or_none(env=config.env, slug=org) is None:
            raise ValueError("no such organization")
        machine.org = org
    if app_metadata is not None:
        machine.app_metadata = app_metadata
    if disabled is not None:
        machine.disabled_at = datetime.now(UTC) if disabled else None
    try:
        await machine.save()
    except IntegrityError as exc:
        raise ValueError(f"a machine named {machine.name!r} already exists") from exc
    return machine


async def permissions_of(machine: Machine) -> list[str]:
    """The machine's own permissions plus those of each of its roles."""
    found = set(machine.permissions or [])
    for permissions in await Role.filter(env=machine.env, name__in=list(machine.roles or [])).values_list("permissions", flat=True):
        found.update(permissions or [])
    return sorted(found)


def view(machine: Machine, *, keys: int | None = None) -> dict[str, Any]:
    out = {
        "id": str(machine.id),
        "name": machine.name,
        "kind": machine.kind,
        "description": machine.description,
        "roles": machine.roles or [],
        "permissions": machine.permissions or [],
        "org": machine.org,
        "app_metadata": machine.app_metadata or {},
        "status": "disabled" if machine.disabled_at else "active",
        "created_by": machine.created_by,
        "created_at": machine.created_at.isoformat() if machine.created_at else None,
    }
    if keys is not None:
        out["keys"] = keys
    return out


# ── keys ────────────────────────────────────────────────────────────────────


async def create_key(
    config: AuthConfig,
    machine: Machine,
    *,
    name: str = "",
    scopes: list[str] | None = None,
    expires_in_days: int | None = None,
) -> tuple[str, MachineKey]:
    """Make a key for *machine*. Returns the plaintext (shown once) and the row. Raises ``ValueError`` when the directory's rules refuse it."""
    policy = config.policy("machines")
    if not policy["enabled"]:
        raise ValueError("machine identities are not turned on for this environment")
    held = await MachineKey.filter(machine=machine, revoked_at=None).count()
    if held >= policy["max_keys_per_machine"]:
        raise ValueError(
            f"a machine can have at most {policy['max_keys_per_machine']} keys; revoke one first"
        )
    longest = policy["max_days"]
    days = expires_in_days
    if longest:
        if days is None:
            days = longest
        elif days > longest:
            raise ValueError(f"a key may live at most {longest} days")
    if days is not None and days < 1:
        raise ValueError("expires_in_days must be at least 1")
    full, _raw, digest = generate_api_key(prefix=PREFIX)
    row = await MachineKey.create(
        machine=machine,
        name=name,
        prefix=full[:12],
        key_hash=digest,
        scopes=_clean_names(scopes),
        expires_at=datetime.now(UTC) + timedelta(days=days) if days else None,
    )
    return full, row


def key_view(row: MachineKey) -> dict[str, Any]:
    now = datetime.now(UTC)
    status = (
        "revoked"
        if row.revoked_at
        else "expired"
        if row.expires_at and row.expires_at <= now
        else "active"
    )
    return {
        "id": str(row.id),
        "machine_id": str(row.machine_id),
        "name": row.name,
        "prefix": row.prefix,
        "scopes": row.scopes or [],
        "status": status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "last_ip": row.last_ip,
        "use_count": row.use_count,
    }


# ── signing in ──────────────────────────────────────────────────────────────


async def authenticate(
    raw: str, *, env: str, config: AuthConfig, ip: str | None = None, machine_id: str | None = None
) -> tuple[Machine, MachineKey]:
    """The machine and key for *raw*. Raises :class:`MachineRefused` with one message for every reason, so a caller learns nothing about why."""
    row = await MachineKey.filter(key_hash=hash_api_key(raw)).select_related("machine").first()
    now = datetime.now(UTC)
    if (
        row is None
        or row.revoked_at is not None
        or (row.expires_at is not None and row.expires_at <= now)
    ):
        raise MachineRefused("invalid credentials")
    machine = row.machine
    if (
        machine.env != env
        or machine.disabled_at is not None
        or machine.deleted_at is not None
        or (machine_id is not None and str(machine.id) != machine_id)
    ):
        raise MachineRefused("invalid credentials")
    if not config.policy("machines")["enabled"]:
        raise MachineRefused("machine identities are not turned on for this environment")
    if row.last_used_at is None or now - row.last_used_at > timedelta(seconds=60):
        await MachineKey.filter(id=row.id).update(
            last_used_at=now, last_ip=ip, use_count=row.use_count + 1
        )
    return machine, row


async def token_for(
    k: Kessi, machine: Machine, key: MachineKey, *, ttl: int, scope: list[str] | None = None
) -> tuple[str, list[str]]:
    """The access token for *machine*, and the permissions it carries. ``scope`` narrows them further than the key's own scopes."""
    permissions = _narrow(await permissions_of(machine), key.scopes or [])
    if scope:
        permissions = _narrow(permissions, scope)
    org_claims = await org_access.machine_claims(machine.env, machine.org)
    claims: dict[str, Any] = {
        "aal": "aal1",
        "email": None,
        "roles": list(machine.roles or []),
        "perms": permissions,
        "org": org_claims.get("org"),
        "org_role": org_claims.get("org_role"),
        "app": machine.app_metadata or None,
        "actor": {"type": "machine", "kind": machine.kind, "name": machine.name},
    }
    if org_claims.get("org"):
        claims.update(
            {
                "org_id": org_claims.get("org_id"),
                "org_perms": org_claims.get("org_permissions") or [],
                "org_teams": [],
                "org_app": org_claims.get("org_app"),
            }
        )
    token = await tokens.access_token(
        k, env=machine.env, subject=str(machine.id), jti=secrets.token_hex(12), family=f"{SESSION_PREFIX}{key.id}", ttl=ttl, claims=claims
    )
    return token, permissions


async def mint(k: Kessi, raw: str, *, env: str, config: AuthConfig, ip: str | None = None) -> str:
    """The short-lived access token a bearer key stands for. Raises :class:`MachineRefused`."""
    machine, key = await authenticate(raw, env=env, config=config, ip=ip)
    token, _ = await token_for(k, machine, key, ttl=EDGE_TOKEN_TTL)
    return token


async def client_credentials(
    k: Kessi,
    client_id: str,
    client_secret: str,
    *,
    env: str,
    config: AuthConfig,
    ip: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """The OAuth ``client_credentials`` grant: exchange a machine's id and key for an access token. Raises :class:`MachineRefused`."""
    if not looks_like_key(client_secret):
        raise MachineRefused("invalid credentials")
    machine, key = await authenticate(
        client_secret, env=env, config=config, ip=ip, machine_id=client_id
    )
    ttl = config.policy("machines")["token_minutes"] * 60
    wanted = [s for s in (scope or "").split() if s]
    token, granted = await token_for(k, machine, key, ttl=ttl, scope=wanted or None)
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "scope": " ".join(granted),
        "machine": {"id": str(machine.id), "name": machine.name, "kind": machine.kind},
    }
