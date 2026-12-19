"""What the management routes share: the gate, the audit trail, and reporting a row as JSON."""

from __future__ import annotations

from typing import Any

from gatekit import actor, manage, require_service
from sillo import HttpContext
from sillo.auth import useAuth

from tablo.container import tablo_of

__all__ = ["MANAGE", "SERVICE", "NAME_PATTERN", "actor", "audit", "changed", "dump", "restoring"]

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"


class ManagementGate(useAuth):
    """A secret key that reaches the ``{env}`` of the path (any secret key when the path has none)."""

    async def authenticate(self, ctx: HttpContext) -> bool:
        env = (ctx.path_params or {}).get("env")
        if env is None:
            require_service(ctx)
        else:
            manage(ctx, env)
        return True


MANAGE = ManagementGate(required=False)
#: For ``/internal/v1``: another service of the instance, with its secret key.
SERVICE = ManagementGate(required=False)


def restoring(ctx: HttpContext) -> bool:
    """A secret-key call putting a backup (or an import) back: ids, nulls and integer keys stay as given."""
    require_service(ctx)
    return (ctx.headers.get("x-pawabase-origin") or "") == "restore"


async def audit(ctx: HttpContext, action: str, *, env: str | None = None, target: str = "", details: dict[str, Any] | None = None) -> None:
    await tablo_of(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


async def changed(ctx: HttpContext, env: str, action: str, target: str, details: dict[str, Any] | None = None) -> None:
    """A definition changed: drop what is loaded, say so on the event stream (``resources.created``), and audit it."""
    tablo = tablo_of(ctx)
    await tablo.envs.bump(env)
    await tablo.events.emit(env, action, {"name": target, **(details or {})}, actor=actor(ctx), subject=target)
    await audit(ctx, action, env=env, target=target, details=details)


def dump(instance: Any, *, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """A model as JSON-ready data, without soft-delete bookkeeping."""
    data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection}
    for key in ("deleted_at", *exclude):
        data.pop(key, None)
    if "fields_" in data:
        data["fields"] = data.pop("fields_")
    return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in data.items()}
