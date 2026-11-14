"""Helpers shared by the management-plane routes."""

from __future__ import annotations

from typing import Any

from sillo import HttpContext
from sillo.exceptions import HTTPException

from pawabase_server.core.context import current_context
from pawabase_server.db.models import AuditEntry, Environment
from pawabase_server.environments.state import bump
from pawabase_server.policies import PolicyGate

KEY_OUTSIDE_ENVIRONMENT = "An environment's API key manages that environment only. This needs Studio or the server's operator."


class ManagementGate(PolicyGate):
    """The management-plane gate: Studio and scoped service API keys.

    Studio reaches the API with a service token. The CLI reaches it with a
    secret API key, which arrives from the gateway as a signed context. A key
    manages the environments of its project it reaches and nothing else: the
    gateway proves whose key it is and which those are, and this is where the
    path is held to them. Without that check a secret key of one project could
    administer another's.

    A route with no ``{env}`` in its path acts on the whole server (every environment, the audit log of all of them, the server's
    workers and code), so a key is refused there: on a shared server that would let one customer read or change another's. Only
    routes built with ``keys_outside_env=True`` take a key without an environment, and each of those either holds no environment's
    data (a catalogue, a validator), checks something stronger than the key (a signed instruction), or narrows what it returns to
    the key's own environment (see :func:`key_environment`).
    """

    def __init__(self, *args: Any, keys_outside_env: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.keys_outside_env = keys_outside_env

    async def authenticate(self, ctx: HttpContext) -> bool:
        platform = current_context(ctx)
        if platform is not None and platform.is_service:
            env = (ctx.path_params or {}).get("env")
            if env is None:
                if not self.keys_outside_env:
                    raise HTTPException(status_code=403, detail=KEY_OUTSIDE_ENVIRONMENT)
            elif not platform.reaches(env):
                raise HTTPException(
                    status_code=403, detail="This API key does not reach this environment"
                )
            return True
        await super().authenticate(ctx)
        return True


MANAGE = ManagementGate({"any": [{"kind": "service"}]}, schemes=None)
#: For routes without ``{env}`` that a key may still call: they hold no environment's data, check a stronger credential, or narrow
#: their answer to the key's own environment with :func:`key_environment`.
MANAGE_KEYS_OUTSIDE_ENV = ManagementGate(
    {"any": [{"kind": "service"}]}, schemes=None, keys_outside_env=True
)


def key_environment(ctx: HttpContext) -> str | None:
    """The environment the API key behind this request is serving, or ``None`` for Studio and the operator (who see the whole server)."""
    platform = current_context(ctx)
    return platform.env if platform is not None and platform.is_service else None


def key_environments(ctx: HttpContext) -> tuple[str, ...] | None:
    """Every environment the API key behind this request reaches (full names), or ``None`` for Studio and the operator."""
    platform = current_context(ctx)
    if platform is None or not platform.is_service:
        return None
    return platform.environments or (platform.env,)


NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"
ENV_PATTERN = NAME_PATTERN


def actor(ctx: HttpContext) -> str | None:
    """Who is acting: Studio's service identity, or the API key that was presented."""
    user = ctx.scope.get("user")
    if user is not None and getattr(user, "is_authenticated", False):
        claims = getattr(user, "claims", {}) or {}
        return claims.get("email") or user.identity
    platform = current_context(ctx)
    if platform is not None and platform.key_id:
        return f"key:{platform.key_id}"
    return None


async def get_environment(env: str) -> Environment:
    environment = await Environment.filter(name=env).first()
    if environment is None:
        raise HTTPException(status_code=404, detail=f"no environment {env!r}")
    return environment


async def get_sibling(environment: Environment, name: str) -> Environment:
    """Another environment of the same project: a request may read from or write to those, never to another project's."""
    other = await get_environment(name)
    if other.project_id != environment.project_id:
        raise HTTPException(status_code=403, detail=f"{name!r} belongs to a different project")
    return other


async def audit(
    ctx: HttpContext,
    action: str,
    *,
    env: str | None = None,
    target: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    await AuditEntry.create(
        env=env,
        actor=actor(ctx),
        action=action,
        target=target,
        details=details or {},
    )


async def changed(
    ctx: HttpContext,
    environment: Environment,
    action: str,
    target: str,
    details: dict[str, Any] | None = None,
) -> None:
    """A definition changed: bump the version and audit it."""
    await bump(environment.id)
    await audit(ctx, action, env=environment.name, target=target, details=details)


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def dump(instance: Any, *, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """A model as JSON-ready data, without soft-delete bookkeeping."""
    if hasattr(instance, "_meta"):
        # Columns only: to_dict() also walks relations, which are lazy
        # awaitables on an instance whose relations were not fetched.
        data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection}
    else:
        data = dict(instance)
    for key in ("deleted_at", *exclude):
        data.pop(key, None)
    if "fields_" in data:
        data["fields"] = data.pop("fields_")
    for key, value in list(data.items()):
        if hasattr(value, "isoformat"):
            data[key] = value.isoformat()
        elif value is not None and type(value).__name__ == "UUID":
            data[key] = str(value)
    return data
