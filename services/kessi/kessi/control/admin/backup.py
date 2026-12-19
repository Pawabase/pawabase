"""Backing up and restoring one environment's identities.

A backup is the part of an environment that lives in kessi: roles and their
permissions, users (password hashes included, so people keep their passwords),
the roles and permissions each user holds, linked sign-in identities, MFA
factors and recovery codes, and organizations with members and teams.

It leaves out what is only meaningful while it is live: sessions, tokens,
sign-in history and pending invitations. Everyone signs in again after a
restore.

User ids are kept. Application data refers to users by id (an ``owner_id``
column, an organization member), so a restore that renumbered people would
silently detach their rows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tortoise.transactions import in_transaction

from kessi.access.orgs import access as org_access
from kessi.access.orgs.models import (
    Membership,
    Organization,
    OrgDomain,
    OrgPermission,
    OrgRole,
    Team,
    TeamMember,
)
from kessi.access.rbac import service as rbac
from kessi.access.rbac.models import Permission, UserPermission
from kessi.federation.sso.models import SsoConnection
from kessi.identity.accounts.models import Identity, LoginEvent, User
from kessi.identity.links.models import OneTimeToken
from kessi.identity.sessions.models import SessionToken
from kessi.platform.fields import upsert
from kessi.platform.ids import is_ulid
from kessi.security.mfa.models import MfaFactor, RecoveryCode

FORMAT = 1


class BackupFormatError(ValueError):
    """The document is not an identities backup this version can apply."""


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


# ── export ───────────────────────────────────────────────────────────────────


async def export_identities(env: str) -> dict[str, Any]:
    roles = [
        {"name": r["name"], "description": r["description"], "permissions": r["permissions"]}
        for r in await rbac.list_roles(env)
    ]
    users: list[dict[str, Any]] = []
    for user in await User.filter(env=env, deleted_at=None).order_by("id"):
        identities = await Identity.filter(user=user)
        factors = await MfaFactor.filter(user=user)
        codes = await RecoveryCode.filter(user=user)
        direct = sorted(await UserPermission.filter(user=user).values_list("name", flat=True))
        users.append(
            {
                "id": user.id,
                "email": user.email,
                "username": user.username,
                "name": user.name,
                "avatar_url": user.avatar_url,
                "phone": user.phone,
                "password": user.password,
                "is_active": user.is_active,
                "is_staff": user.is_staff,
                "is_superuser": user.is_superuser,
                "email_verified_at": _iso(user.email_verified_at),
                "last_login": _iso(user.last_login),
                "created_at": _iso(user.created_at),
                "user_metadata": user.user_metadata or {},
                "app_metadata": user.app_metadata or {},
                "disabled_at": _iso(user.disabled_at),
                "mfa_enabled": user.mfa_enabled,
                "roles": await rbac.roles_of(user),
                "permissions": direct,
                "identities": [
                    {
                        "provider": i.provider,
                        "subject": i.subject,
                        "email": i.email,
                        "email_verified": i.email_verified,
                    }
                    for i in identities
                ],
                "mfa_factors": [
                    {
                        "kind": f.kind,
                        "secret_ciphertext": f.secret_ciphertext,
                        "confirmed_at": _iso(f.confirmed_at),
                        "friendly_name": f.friendly_name,
                    }
                    for f in factors
                ],
                "recovery_codes": [
                    {"code_hash": c.code_hash, "used_at": _iso(c.used_at)} for c in codes
                ],
            }
        )

    orgs: list[dict[str, Any]] = []
    for org in await Organization.filter(env=env).order_by("id"):
        memberships = await Membership.filter(organization=org)
        teams = []
        for team in await Team.filter(organization=org):
            members = await TeamMember.filter(team=team)
            teams.append(
                {
                    "slug": team.slug,
                    "name": team.name,
                    "description": team.description or "",
                    "role": team.role,
                    "members": [m.user_id for m in members],
                }
            )
        orgs.append(
            {
                "slug": org.slug,
                "name": org.name,
                "metadata": org.metadata or {},
                "app_metadata": org.app_metadata or {},
                "require_mfa": org.require_mfa,
                "max_members": org.max_members,
                "suspended": org.suspended_at is not None,
                "created_by": org.created_by,
                "members": [{"user_id": m.user_id, "role": m.role} for m in memberships],
                "teams": teams,
                "roles": [_role(r) for r in await OrgRole.filter(organization=org)],
                "domains": [
                    {
                        "domain": d.domain,
                        "token": d.token,
                        "verified": d.verified_at is not None,
                        "join": d.join,
                        "role": d.role,
                    }
                    for d in await OrgDomain.filter(organization=org)
                ],
                "sso": [
                    {
                        "name": c.name,
                        "type": c.type,
                        "settings": c.settings or {},
                        "enabled": c.enabled,
                        "trust_email": c.trust_email,
                        "default_role": c.default_role,
                        "groups_attribute": c.groups_attribute,
                        "role_mapping": c.role_mapping or {},
                        "required": c.required,
                    }
                    for c in await SsoConnection.filter(organization=org)
                ],
            }
        )
    return {
        "format": FORMAT,
        "roles": roles,
        "users": users,
        "orgs": orgs,
        "org_roles": [_role(r) for r in await OrgRole.filter(env=env, organization_id=None)],
        "org_permissions": [
            {"key": p.key, "description": p.description}
            for p in await OrgPermission.filter(env=env).order_by("key")
        ],
    }


def _role(row: OrgRole) -> dict[str, Any]:
    return {
        "key": row.key,
        "name": row.name,
        "description": row.description,
        "permissions": list(row.permissions or []),
    }


# ── restore ──────────────────────────────────────────────────────────────────


async def _wipe(env: str) -> None:
    await SsoConnection.filter(env=env).delete()
    await Organization.filter(env=env).delete()
    await OrgRole.filter(env=env).delete()
    await OrgPermission.filter(env=env).delete()
    await User.filter(env=env).delete()
    for role in await rbac.list_roles(env):
        await rbac.delete_role(env, role["name"])
    await Permission.filter(env=env).delete()


async def restore_identities(
    env: str, document: dict[str, Any], *, replace: bool
) -> dict[str, Any]:
    """Apply the identities of a backup. Returns counts and warnings.

    ``replace`` first removes every user, organization and role in the
    environment, so afterwards it holds exactly what the backup held. Without
    it, users are matched by email and updated, and anything the backup does
    not mention is left alone.
    """
    report: dict[str, Any] = {
        "roles": 0,
        "users": {"created": 0, "updated": 0},
        "organizations": 0,
        "warnings": [],
    }
    async with in_transaction():
        if replace:
            await _wipe(env)

        for role in document.get("roles", []):
            await rbac.define_role(
                env,
                role["name"],
                description=role.get("description", ""),
                permissions=role.get("permissions", []),
            )
            report["roles"] += 1

        id_map: dict[
            Any, str
        ] = {}  # the id a backup used (a ULID, or an integer in old backups) -> the restored user's
        taken = {u.email: u for u in await User.filter(env=env, deleted_at=None)}
        for source in document.get("users", []):
            existing = taken.get(source["email"])
            fields = {
                "username": source["username"],
                "name": source.get("name", ""),
                "avatar_url": source.get("avatar_url"),
                "phone": source.get("phone"),
                "password": source.get("password", ""),
                "is_active": source.get("is_active", True),
                "is_staff": source.get("is_staff", False),
                "is_superuser": source.get("is_superuser", False),
                "email_verified_at": _when(source.get("email_verified_at")),
                "last_login": _when(source.get("last_login")),
                "user_metadata": source.get("user_metadata") or {},
                "app_metadata": source.get("app_metadata") or {},
                "disabled_at": _when(source.get("disabled_at")),
                "mfa_enabled": source.get("mfa_enabled", False),
            }
            if existing is not None:
                for key, value in fields.items():
                    setattr(existing, key, value)
                await existing.save()
                user = existing
                report["users"]["updated"] += 1
            else:
                wanted_id = source.get("id")
                # A backup's ULID is kept when free. An old backup's integer id is not a key any more.
                wanted_id = wanted_id.upper() if is_ulid(wanted_id) else None
                id_free = wanted_id is not None and not await User.filter(id=wanted_id).exists()
                clash = await User.filter(env=env, username=fields["username"]).exists()
                if clash:
                    fields["username"] = f"{fields['username']}-restored"
                    report["warnings"].append(
                        f"{source['email']}: username was taken, restored as {fields['username']}"
                    )
                user = User(
                    env=env,
                    email=source["email"],
                    **({"id": wanted_id} if id_free else {}),
                    **fields,
                )
                await user.save(force_create=True)
                if wanted_id is not None and not id_free:
                    report["warnings"].append(
                        f"{source['email']}: id {wanted_id} is in use, restored as {user.id}; "
                        "records that refer to the old id will not follow"
                    )
                report["users"]["created"] += 1
            if source.get("id") is not None:
                id_map[source["id"]] = user.id

            await _restore_user_links(user, source)

        for item in document.get("org_permissions", []):
            await upsert(
                OrgPermission,
                env=env,
                key=item["key"],
                defaults={"description": item.get("description", "")},
            )
        for item in document.get("org_roles", []):
            await upsert(
                OrgRole, env=env, organization_id=None, key=item["key"], defaults=_role_fields(item)
            )

        for source in document.get("orgs", []):
            org = await Organization.filter(env=env, slug=source["slug"]).first()
            settings = {
                "metadata": source.get("metadata") or {},
                "app_metadata": source.get("app_metadata") or {},
                "require_mfa": bool(source.get("require_mfa")),
                "max_members": source.get("max_members"),
                "suspended_at": datetime.now(UTC) if source.get("suspended") else None,
            }
            if org is None:
                org = await Organization.create(
                    env=env,
                    slug=source["slug"],
                    name=source["name"],
                    created_by=id_map.get(source.get("created_by")),
                    **settings,
                )
            else:
                org.name = source["name"]
                for key, value in settings.items():
                    setattr(org, key, value)
                await org.save()
            for item in source.get("roles", []):
                await upsert(
                    OrgRole, env=env, organization=org, key=item["key"], defaults=_role_fields(item)
                )
            for item in source.get("domains", []):
                await upsert(
                    OrgDomain,
                    organization=org,
                    domain=item["domain"],
                    defaults={
                        "env": env,
                        "token": item.get("token") or org_access.new_domain_token(),
                        "verified_at": datetime.now(UTC) if item.get("verified") else None,
                        "join": item.get("join", "off"),
                        "role": item.get("role", "member"),
                    },
                )
            for item in source.get("sso", []):
                await upsert(
                    SsoConnection,
                    env=env,
                    name=item["name"],
                    defaults={
                        "organization": org,
                        "type": item["type"],
                        "settings": item.get("settings") or {},
                        "enabled": bool(item.get("enabled")),
                        "trust_email": item.get("trust_email", True),
                        "default_role": item.get("default_role", "member"),
                        "groups_attribute": item.get("groups_attribute", ""),
                        "role_mapping": item.get("role_mapping") or {},
                        "required": bool(item.get("required")),
                    },
                )
            for member in source.get("members", []):
                user_id = id_map.get(member["user_id"])
                if user_id is None:
                    continue
                await upsert(
                    Membership,
                    organization=org,
                    user_id=user_id,
                    defaults={"role": member.get("role", "member")},
                )
            for team_source in source.get("teams", []):
                team, _ = await upsert(
                    Team,
                    organization=org,
                    slug=team_source["slug"],
                    defaults={
                        "name": team_source["name"],
                        "description": team_source.get("description") or "",
                        "role": team_source.get("role"),
                    },
                )
                for member_id in team_source.get("members", []):
                    user_id = id_map.get(member_id)
                    if user_id is not None:
                        await TeamMember.get_or_create(team=team, user_id=user_id)
            report["organizations"] += 1
    return report


def _role_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": item.get("name") or item["key"],
        "description": item.get("description", ""),
        "permissions": list(item.get("permissions") or []),
    }


async def _restore_user_links(user: User, source: dict[str, Any]) -> None:
    current = set(await rbac.roles_of(user))
    for role in source.get("roles", []):
        if role not in current:
            await rbac.assign_role(user, role)
    wanted = list(source.get("permissions", []))
    if wanted:
        await rbac.grant(user, *wanted)

    for item in source.get("identities", []):
        await upsert(
            Identity,
            user=user,
            provider=item["provider"],
            subject=item["subject"],
            defaults={
                "env": user.env,
                "email": item.get("email"),
                "email_verified": item.get("email_verified", False),
            },
        )
    await MfaFactor.filter(user=user).delete()
    for item in source.get("mfa_factors", []):
        await MfaFactor.create(
            user=user,
            kind=item.get("kind", "totp"),
            secret_ciphertext=item["secret_ciphertext"],
            confirmed_at=_when(item.get("confirmed_at")),
            friendly_name=item.get("friendly_name", "Authenticator app"),
        )
    await RecoveryCode.filter(user=user).delete()
    for item in source.get("recovery_codes", []):
        await RecoveryCode.create(
            user=user, code_hash=item["code_hash"], used_at=_when(item.get("used_at"))
        )


def counts(document: dict[str, Any]) -> dict[str, int]:
    return {
        "roles": len(document.get("roles", [])),
        "users": len(document.get("users", [])),
        "organizations": len(document.get("orgs", [])),
    }


__all__ = ["FORMAT", "counts", "export_identities", "restore_identities"]


async def restore(
    env: str, document: dict[str, Any], *, replace: bool, dry_run: bool = False
) -> dict[str, Any]:
    """Validate and apply an identities backup, or only count what it holds (``dry_run``).

    Raises:
        BackupFormatError: Not a backup of this version, or one that does not hold together.
    """
    if document.get("format") != FORMAT:
        raise BackupFormatError("not an identities backup of this version")
    if dry_run:
        return {"dry_run": True, **counts(document), "replace": replace}
    try:
        return await restore_identities(env, document, replace=replace)
    except (KeyError, TypeError) as exc:
        raise BackupFormatError(f"the backup is malformed: {type(exc).__name__}: {exc}") from exc


async def purge(env: str) -> dict[str, int]:
    """Permanently remove every identity an environment holds. Returns what was removed."""
    users = await User.filter(env=env).values_list("id", flat=True)
    removed = {"users": len(users), "organizations": await Organization.filter(env=env).count()}
    if users:
        await SessionToken.filter(user_id__in=[str(user_id) for user_id in users]).delete()
    await OneTimeToken.filter(env=env).delete()
    await LoginEvent.filter(env=env).delete()
    # Cascades remove memberships, teams, invitations, identities, MFA, recovery codes and sessions linked to these rows.
    await Organization.filter(env=env).delete()
    await User.filter(env=env).delete()
    return removed
