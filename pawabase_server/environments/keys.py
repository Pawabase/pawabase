"""A project's API keys: minting them, and which of the project's environments a key reaches.

A key belongs to a project. It reaches every environment of that project, or only those listed in ``ApiKey.environments`` (by id).
A request names the environment it means by its name inside the project (``production``) or, as clients did before, by its full
name across the installation (``acme-production``); naming none means the project's default environment.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import UTC, datetime

from sillo.auth.apikey import generate_api_key
from sillo.exceptions import HTTPException

from pawabase_server.db import tenancy
from pawabase_server.db.models import ApiKey, Environment, Project
from pawabase_server.projects import quotas


class NoEnvironment(Exception):
    """The request cannot be served by any environment the key reaches. The message is safe to show the caller."""


def short_name(environment: Environment) -> str:
    """The environment's name inside its project (``production``), which is what people use."""
    return environment.slug or environment.name


def limited_to(key: ApiKey) -> set[str]:
    """The ids of the environments *key* is limited to; empty when it reaches its whole project."""
    return {str(e) for e in (key.environments or [])}


def reaches(key: ApiKey, environment: Environment) -> bool:
    """Whether *key* may be used against *environment*."""
    if key.project_id is None or environment.project_id != key.project_id:
        return False
    limits = limited_to(key)
    return not limits or str(environment.id) in limits


async def reachable(key: ApiKey) -> list[Environment]:
    """Every environment *key* reaches, oldest first. Empty when a limited key's environments have all been deleted."""
    if key.project_id is None:
        return []
    environments = await Environment.filter(project_id=key.project_id).order_by(
        "created_at", "name"
    )
    limits = limited_to(key)
    return [e for e in environments if not limits or str(e.id) in limits]


def choose(
    environments: list[Environment], wanted: str | None, *, project_id: str | None
) -> Environment:
    """The environment a request means, among those its key reaches.

    *wanted* is what the caller named: the environment's name in the project, its full name, or nothing (also when it is the
    project's id, as clients sent before environments had names of their own). Naming nothing gives the project's default
    environment, or the key's only one.

    Raises:
        NoEnvironment: The named environment is not one the key reaches, or nothing was named and the key reaches several
            environments, none of them the default.
    """
    if not environments:
        raise NoEnvironment("this key no longer reaches any environment")
    if wanted and wanted != project_id:
        for environment in environments:
            if wanted in (environment.name, environment.slug):
                return environment
        raise NoEnvironment(f"this key does not reach environment {wanted!r}")
    for environment in environments:
        if environment.is_default:
            return environment
    if len(environments) == 1:
        return environments[0]
    raise NoEnvironment(
        "this key reaches several environments and none is the project's default: name one (x-environment)"
    )


async def keys_reaching(environment: Environment, *, active: bool = False) -> list[ApiKey]:
    """The keys that may be used against *environment*, newest first."""
    query = ApiKey.filter(project_id=environment.project_id)
    if active:
        query = query.filter(revoked_at=None)
    return [k for k in await query.order_by("-created_at") if reaches(k, environment)]


async def limits_for(project: Project, names: Iterable[str]) -> list[str]:
    """The ids of the project's environments called *names* (short or full names), for ``ApiKey.environments``.

    Raises:
        HTTPException: 422 when a name is not an environment of the project.
    """
    wanted = [n for n in names if n]
    if not wanted:
        return []
    environments = await Environment.filter(project_id=project.id)
    ids = []
    for name in wanted:
        found = next((e for e in environments if name in (e.name, e.slug)), None)
        if found is None:
            raise HTTPException(
                status_code=422, detail=f"{name!r} is not an environment of this project"
            )
        if str(found.id) not in ids:
            ids.append(str(found.id))
    return ids


async def create_key(
    project: Project,
    name: str,
    role: str,
    *,
    environments: list[str] | None = None,
    home: Environment | None = None,
    scopes: list[str] | None = None,
    expires_at: datetime | None = None,
    allowed_ips: list[str] | None = None,
    allowed_routes: list[str] | None = None,
    created_by: str | None = None,
    max_keys: int = 0,
) -> tuple[str, ApiKey]:
    """Mint a project key with Sillo's API-key generator. A secret key is stored only as a hash; a publishable one, made to be public,
    keeps its value too so it can be shown again.

    Args:
        environments: Ids of the environments it is limited to; empty or ``None`` for the whole project.
        home: An environment the key goes with (a preview's keys): it is deleted with it. Access never depends on it.
        max_keys: The most active keys the project may hold (``0``: no limit).
    """
    if max_keys and await ApiKey.filter(project_id=project.id, revoked_at=None).count() >= max_keys:
        raise HTTPException(status_code=403, detail="the project's API key limit has been reached")
    await quotas.check_project_count(project, "max_api_keys")
    full, _raw, digest = generate_api_key(prefix="pb_pk" if role == "publishable" else "pb_sk")
    key = await ApiKey.create(
        project=project,
        environments=list(environments or []),
        environment=home,
        name=name,
        role=role,
        prefix=full[:14],
        key_hash=digest,
        publishable_value=full if role == "publishable" else None,
        scopes=scopes or [],
        expires_at=expires_at,
        allowed_ips=allowed_ips or [],
        allowed_routes=allowed_routes or [],
        created_by=created_by,
    )
    return full, key


async def project_of(environment: Environment) -> Project:
    """The environment's project. Every environment has one once the default project exists."""
    project = (
        await Project.get_or_none(id=environment.project_id) if environment.project_id else None
    )
    if project is None:
        raise HTTPException(
            status_code=409, detail=f"environment {environment.name!r} belongs to no project"
        )
    return project


async def ensure_default_keys(
    project: Project, *, created_by: str | None = None, max_keys: int = 0
) -> dict[str, str | None]:
    """Give the project a publishable and a secret key that reach all of it, unless it has them. Returns new plaintexts (once).

    A new environment needs no keys of its own: the project's keys reach it. Only a project without whole-project keys (a new
    one, or one whose keys all predate project keys and are each limited to one environment) gets them here.
    """
    made: dict[str, str | None] = {"publishable": None, "secret": None}
    for role, label in (
        ("publishable", "Default publishable key"),
        ("secret", "Default secret key"),
    ):
        held = await ApiKey.filter(project_id=project.id, role=role, revoked_at=None)
        if any(
            not k.environments and (k.expires_at is None or k.expires_at > datetime.now(UTC))
            for k in held
        ):
            continue
        made[role], _ = await create_key(
            project, label, role, created_by=created_by, max_keys=max_keys
        )
    return made


async def adopt_default(environment: Environment) -> None:
    """Make *environment* its project's default when the project has none yet (its first environment)."""
    if environment.project_id is None or environment.is_default:
        return
    if await Environment.filter(project_id=environment.project_id, is_default=True).exists():
        return
    environment.is_default = True
    await environment.save(update_fields=["is_default", "updated_at"])


async def make_default(environment: Environment) -> None:
    """Make *environment* the default of its project, and no other environment of it."""
    await (
        Environment.filter(project_id=environment.project_id)
        .exclude(id=environment.id)
        .update(is_default=False)
    )
    environment.is_default = True


async def hand_on_default(environment: Environment) -> None:
    """Before *environment* goes: pass its project's default to the oldest other environment of the project."""
    if not environment.is_default or environment.project_id is None:
        return
    heir = (
        await Environment.filter(project_id=environment.project_id)
        .exclude(id=environment.id)
        .order_by("created_at", "name")
        .first()
    )
    if heir is not None:
        heir.is_default = True
        await heir.save(update_fields=["is_default", "updated_at"])


#: (segment) -> (full name or None, monotonic expiry). File URLs are hot, so the answer is kept a minute.
_NAMES: dict[str, tuple[str | None, float]] = {}
NAME_TTL = 60.0


async def full_name(segment: str) -> str | None:
    """The full name of the environment a keyless URL names, or ``None``.

    A file URL names its environment by its full name (``acme-production``, as it always has), by its project and its name in
    the project (``<project id>.production``), or by its project alone (``<project id>``: the project's default environment).
    """
    now = time.monotonic()
    held = _NAMES.get(segment)
    if held is not None and held[1] > now:
        return held[0]
    # Looked up where the project keeps its environments, which is its own database for a project that has one.
    async with tenancy.use_env(segment):
        found: Environment | None = await Environment.get_or_none(name=segment)
        if found is None:
            project, _, slug = segment.rpartition(".") if "." in segment else (segment, "", "")
            if slug:
                found = await Environment.get_or_none(project_id=project, slug=slug)
                found = found or await Environment.get_or_none(project_id=project, name=slug)
            else:
                found = await Environment.filter(project_id=project, is_default=True).first()
    name = found.name if found is not None else None
    if len(_NAMES) > 10_000:
        _NAMES.clear()
    _NAMES[segment] = (name, now + NAME_TTL)
    return name
