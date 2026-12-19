"""Defining roles, assigning them, granting permissions, and resolving what a person holds."""

from __future__ import annotations

from typing import Any

from kessi.access.rbac.models import Permission, Role, UserPermission, UserRole
from kessi.identity.accounts.models import User


async def _define_permissions(env: str, names: list[str]) -> None:
    existing = set(await Permission.filter(env=env, name__in=names).values_list("name", flat=True))
    for name in sorted(set(names) - existing):
        await Permission.get_or_create(env=env, name=name)


async def define_role(env: str, name: str, *, description: str = "", permissions: list[str] | None = None) -> Role:
    role, _ = await Role.get_or_create(env=env, name=name, defaults={"description": description})
    changed: list[str] = []
    if permissions is not None:
        wanted = sorted(set(permissions))
        await _define_permissions(env, wanted)
        if sorted(role.permissions or []) != wanted:
            role.permissions = wanted
            changed.append("permissions")
    if description and role.description != description:
        role.description = description
        changed.append("description")
    if changed:
        await role.save(update_fields=[*changed, "updated_at"])
    return role


async def delete_role(env: str, name: str) -> bool:
    return bool(await Role.filter(env=env, name=name).delete())


async def list_roles(env: str) -> list[dict[str, Any]]:
    roles = []
    for role in await Role.filter(env=env).order_by("name"):
        roles.append(
            {
                "name": role.name,
                "description": role.description or "",
                "permissions": sorted(role.permissions or []),
                "members": await UserRole.filter(role=role).count(),
            }
        )
    return roles


async def assign_role(user: User, name: str) -> None:
    role = await Role.get_or_none(env=user.env, name=name) or await define_role(user.env, name)
    await UserRole.get_or_create(user=user, role=role)


async def revoke_role(user: User, name: str) -> None:
    role = await Role.get_or_none(env=user.env, name=name)
    if role is not None:
        await UserRole.filter(user=user, role=role).delete()


async def grant(user: User, *permissions: str) -> None:
    await _define_permissions(user.env, list(permissions))
    for name in permissions:
        await UserPermission.get_or_create(user=user, name=name)


async def revoke(user: User, *permissions: str) -> None:
    await UserPermission.filter(user=user, name__in=list(permissions)).delete()


async def roles_of(user: User) -> list[str]:
    return sorted(await Role.filter(user_links__user_id=user.id).values_list("name", flat=True))


async def permissions_of(user: User) -> list[str]:
    direct = await UserPermission.filter(user=user).values_list("name", flat=True)
    via_roles: list[str] = []
    for permissions in await Role.filter(user_links__user_id=user.id).values_list("permissions", flat=True):
        via_roles.extend(permissions or [])
    return sorted({*direct, *via_roles})


async def list_permissions(env: str) -> list[str]:
    return sorted(await Permission.filter(env=env).values_list("name", flat=True))
