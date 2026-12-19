"""What a member may do inside an organization.

Every organization has roles, and every role grants permissions. Three kinds of role exist:

* **Built-in**: ``owner``, ``admin``, ``member`` and ``viewer``. ``owner`` always grants everything and cannot change. An
  environment may give the other three different permissions.
* **Environment**: roles the application defines once (``billing``, ``support``) that every organization has.
* **Organization**: roles one organization defines for itself, when the environment allows it.

Permissions come from a catalog: the application's own (``invoices.write``, declared in Studio or by defining a role that grants it),
and the system permissions below, which decide who may manage the organization itself. A role may grant ``invoices.*`` to mean every
catalog permission under ``invoices.``. A member's permissions are their role's plus those of the roles their teams carry; the
access token carries the result as ``org_permissions``, so policies decide without a lookup.

A member never hands out more than they hold: someone who manages roles or members can only create or assign a role whose
permissions they have themselves. Owners are the exception, and only owners make owners.
"""

from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import dns.resolver
from sillo.exceptions import HTTPException

from kessi.access.orgs.models import (
    Invitation,
    Membership,
    Organization,
    OrgAuditEvent,
    OrgDomain,
    OrgPermission,
    OrgRole,
    Team,
    TeamMember,
)
from kessi.identity.accounts.models import User

OWNER = "owner"
WILDCARD = "*"

#: The permissions that govern the organization itself. Application permissions cannot start with ``org:``.
SYSTEM_PERMISSIONS: dict[str, str] = {
    "org:update": "Rename the organization and edit its details",
    "org:delete": "Delete the organization",
    "org:members.invite": "Invite people and withdraw invitations",
    "org:members.manage": "Change members' roles and remove members",
    "org:roles.manage": "Create and change the organization's own roles",
    "org:teams.manage": "Create teams and choose who is in them",
    "org:domains.manage": "Claim email domains and choose who joins through them",
    "org:security.manage": "Change the organization's security settings",
    "org:audit.read": "Read the organization's activity",
}

BUILTIN_ROLES: dict[str, dict[str, Any]] = {
    "owner": {
        "name": "Owner",
        "description": "Everything, including deleting the organization and making other owners.",
        "permissions": [WILDCARD],
    },
    "admin": {
        "name": "Admin",
        "description": "Manages members, roles, teams, domains and security.",
        "permissions": [p for p in SYSTEM_PERMISSIONS if p != "org:delete"],
    },
    "member": {"name": "Member", "description": "A regular member.", "permissions": []},
    "viewer": {"name": "Viewer", "description": "Can look but not change.", "permissions": []},
}

ROLE_KEY = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")
PERMISSION_KEY = re.compile(r"^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*$")
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
JOIN_MODES = ("off", "suggest", "join")

#: Mail providers anyone can have an address at: claiming one would let a stranger's organization collect half the internet.
PUBLIC_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "yahoo.com",
        "ymail.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "gmx.com",
        "gmx.de",
        "mail.com",
        "yandex.com",
        "yandex.ru",
        "zoho.com",
        "qq.com",
        "163.com",
        "fastmail.com",
        "hey.com",
    }
)

#: Where the domain-verification TXT record goes, and what it says.
DNS_PREFIX = "_pawabase-verification"
DNS_VALUE = "pawabase-verification={token}"


# ── roles ───────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Role:
    """A role as an organization sees it.

    Attributes:
        source: ``built-in``, ``environment`` or ``organization``.
        customized: A built-in role whose permissions the environment changed.
    """

    key: str
    name: str
    description: str
    permissions: tuple[str, ...]
    source: str
    customized: bool = False

    def view(self, *, members: int | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "permissions": list(self.permissions),
            "source": self.source,
            "editable": self.key != OWNER,
        }
        if self.source == "built-in":
            out["customized"] = self.customized
        if members is not None:
            out["members"] = members
        return out


async def catalog(env: str) -> dict[str, str]:
    """Every permission a role in *env* may grant, with what it means."""
    rows = await OrgPermission.filter(env=env).order_by("key")
    return {**SYSTEM_PERMISSIONS, **{row.key: row.description for row in rows}}


async def environment_roles(env: str) -> dict[str, Role]:
    """The roles every organization in *env* has: the built-ins (as the environment set them) and its own."""
    roles: dict[str, Role] = {
        key: Role(key, spec["name"], spec["description"], tuple(spec["permissions"]), "built-in")
        for key, spec in BUILTIN_ROLES.items()
    }
    for row in await OrgRole.filter(env=env, organization_id=None).order_by("key"):
        if row.key == OWNER:
            continue
        builtin = row.key in BUILTIN_ROLES
        roles[row.key] = Role(
            row.key,
            row.name,
            row.description,
            tuple(row.permissions or []),
            "built-in" if builtin else "environment",
            customized=builtin,
        )
    return roles


async def roles_of(org: Organization) -> dict[str, Role]:
    """Every role *org* can give a member."""
    roles = await environment_roles(org.env)
    for row in await OrgRole.filter(organization=org).order_by("key"):
        if row.key not in roles:
            roles[row.key] = Role(
                row.key, row.name, row.description, tuple(row.permissions or []), "organization"
            )
    return roles


async def role_or_422(org: Organization, key: str) -> Role:
    roles = await roles_of(org)
    if key not in roles:
        raise HTTPException(
            status_code=422,
            detail=f"{key!r} is not a role of this organization; it has {', '.join(roles)}",
        )
    return roles[key]


def expand(granted: tuple[str, ...] | list[str], known: dict[str, str]) -> set[str]:
    """The permissions *granted* stands for: ``*`` stays as it is, ``invoices.*`` becomes every known ``invoices.`` permission,
    and permissions no longer in the catalog are dropped."""
    out: set[str] = set()
    for perm in granted:
        if perm == WILDCARD:
            out.add(WILDCARD)
        elif perm.endswith(".*"):
            prefix = perm[:-1]
            out.update(k for k in known if k.startswith(prefix))
        elif perm in known:
            out.add(perm)
    return out


def clean_permissions(
    permissions: list[str], known: dict[str, str], *, declare: bool = False
) -> tuple[list[str], list[str]]:
    """Check a role's permissions. Returns them sorted, and the application permissions *declare* would add to the catalog.

    Raises:
        ValueError: A malformed or unknown permission, or ``*``.
    """
    kept: set[str] = set()
    new: list[str] = []
    for perm in permissions:
        if not isinstance(perm, str):
            raise ValueError("permissions are strings")
        if perm == WILDCARD:
            raise ValueError("only the owner role grants every permission")
        base = perm[:-2] if perm.endswith(".*") else perm
        if perm.startswith("org:"):
            if perm.endswith(".*") or perm == "org:*":
                if not any(k.startswith(perm[:-1]) for k in SYSTEM_PERMISSIONS):
                    raise ValueError(f"{perm!r} matches no organization permission")
            elif perm not in SYSTEM_PERMISSIONS:
                raise ValueError(
                    f"{perm!r} is not an organization permission; they are {', '.join(SYSTEM_PERMISSIONS)}"
                )
        elif not PERMISSION_KEY.fullmatch(base):
            raise ValueError(
                f"{perm!r} is not a permission name: lowercase words joined by dots, like invoices.write"
            )
        elif not perm.endswith(".*") and perm not in known:
            if not declare:
                raise ValueError(f"{perm!r} is not one of this application's permissions")
            new.append(perm)
        kept.add(perm)
    return sorted(kept), sorted(set(new))


# ── a member's access ───────────────────────────────────────────────────


@dataclass(slots=True)
class Access:
    """What one member may do in one organization."""

    org: Organization
    membership: Membership
    role: str
    permissions: list[str] = field(default_factory=list)
    teams: list[str] = field(default_factory=list)

    @property
    def is_owner(self) -> bool:
        return self.role == OWNER

    def can(self, permission: str) -> bool:
        return WILDCARD in self.permissions or permission in self.permissions

    def covers(self, permissions: set[str]) -> bool:
        """Whether this member holds every one of *permissions* (so may hand them out)."""
        if WILDCARD in self.permissions:
            return True
        if WILDCARD in permissions:
            return False
        return permissions <= set(self.permissions)

    def claims(self) -> dict[str, Any]:
        """What the access token carries about the organization."""
        return {
            "org": self.org.slug,
            "org_id": str(self.org.id),
            "org_role": self.role,
            "org_permissions": self.permissions,
            "org_teams": self.teams,
            "org_app": self.org.app_metadata or None,
        }

    def view(self) -> dict[str, Any]:
        return {"role": self.role, "permissions": self.permissions, "teams": self.teams}


async def access_for(org: Organization, member: Membership) -> Access:
    roles = await roles_of(org)
    known = await catalog(org.env)
    role = roles.get(member.role)
    granted = set(expand(role.permissions, known)) if role else set()
    teams = await Team.filter(
        organization=org,
        members__user_id=member.user_id,  # ty: ignore[unresolved-attribute]
    ).order_by("slug")
    for team in teams:
        if team.role and team.role in roles and team.role != OWNER:
            granted |= expand(roles[team.role].permissions, known)
    permissions = [WILDCARD] if WILDCARD in granted else sorted(granted)
    return Access(org, member, member.role, permissions, [t.slug for t in teams])


async def access_in(env: str, user: User, slug: str | None) -> Access | None:
    """*user*'s access to organization *slug*, or None when they are not a member or it is suspended."""
    if not slug:
        return None
    org = await Organization.get_or_none(env=env, slug=slug)
    if org is None or org.suspended_at is not None:
        return None
    member = await Membership.get_or_none(organization=org, user=user)
    return await access_for(org, member) if member else None


async def machine_claims(env: str, slug: str | None) -> dict[str, Any]:
    """What a machine attached to organization *slug* carries: the ``member`` role's permissions, as the organization sees them."""
    org = await Organization.get_or_none(env=env, slug=slug) if slug else None
    if org is None or org.suspended_at is not None:
        return {}
    roles = await roles_of(org)
    return {
        "org": org.slug,
        "org_id": str(org.id),
        "org_role": "member",
        "org_permissions": sorted(expand(roles["member"].permissions, await catalog(env))),
        "org_teams": [],
        "org_app": org.app_metadata or None,
    }


async def require(
    user: User,
    slug: str,
    permission: str | None = None,
    *,
    read_only: bool = False,
    aal: str | None = None,
) -> Access:
    """The signed-in user's access to *slug*, or 404 (not a member), 423 (suspended), or 403 (the organization requires a second
    factor the caller, at *aal*, lacks; or they lack *permission*)."""
    org = await Organization.get_or_none(env=user.env, slug=slug)
    member = await Membership.get_or_none(organization=org, user=user) if org else None
    if org is None or member is None:
        raise HTTPException(status_code=404, detail="no such organization")
    if org.suspended_at is not None and not read_only:
        raise HTTPException(status_code=423, detail="this organization is suspended")
    if org.require_mfa and aal != "aal2":
        raise HTTPException(
            status_code=403,
            detail={
                "code": "org_mfa_required",
                "message": "this organization requires signing in with a second factor",
                "organization": org.slug,
            },
        )
    access = await access_for(org, member)
    if permission and not access.can(permission):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "org_permission_required",
                "message": f"you need the {permission} permission in this organization",
                "permission": permission,
            },
        )
    return access


async def role_permissions(org: Organization, key: str) -> set[str]:
    roles = await roles_of(org)
    return expand(roles[key].permissions, await catalog(org.env)) if key in roles else set()


async def check_grant(access: Access, org: Organization, key: str) -> None:
    """Refuse to let *access* give someone role *key* when it grants more than they hold, or when it is ``owner``."""
    if key == OWNER and not access.is_owner:
        raise HTTPException(status_code=403, detail="only owners can make someone an owner")
    if not access.covers(await role_permissions(org, key)):
        raise HTTPException(
            status_code=403, detail="that role grants permissions you do not have yourself"
        )


async def in_use(org: Organization | None, env: str, key: str) -> int:
    """How many memberships, teams, invitations and domains use role *key*: in *org*, or across *env* when *org* is None."""
    scope: dict[str, Any] = {"organization": org} if org else {"organization__env": env}
    return (
        await Membership.filter(role=key, **scope).count()
        + await Team.filter(role=key, **scope).count()
        + await Invitation.filter(role=key, accepted_at=None, revoked_at=None, **scope).count()
        + await OrgDomain.filter(role=key, **scope).count()
    )


# ── seats ───────────────────────────────────────────────────────────────


async def seats_used(org: Organization, *, invitations: bool = False) -> int:
    used = await Membership.filter(organization=org).count()
    if invitations:
        used += await Invitation.filter(
            organization=org, accepted_at=None, revoked_at=None, expires_at__gt=datetime.now(UTC)
        ).count()
    return used


async def require_seat(org: Organization, *, invitations: bool = False) -> None:
    """409 when *org* has no seat left (counting pending invitations when *invitations*)."""
    if org.max_members is None:
        return
    if await seats_used(org, invitations=invitations) >= org.max_members:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "seat_limit",
                "message": f"this organization has all {org.max_members} of its seats taken",
                "max_members": org.max_members,
            },
        )


# ── domains ─────────────────────────────────────────────────────────────


def normalise_domain(value: str) -> str:
    domain = value.strip().lower().rstrip(".")
    if domain.startswith("@"):
        domain = domain[1:]
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("that is not a domain name") from exc
    if not DOMAIN.fullmatch(domain):
        raise ValueError("that is not a domain name, like example.com")
    if domain in PUBLIC_DOMAINS:
        raise ValueError("anyone can have an address at that domain, so it cannot be claimed")
    return domain


def email_domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return email.rsplit("@", 1)[1].strip().lower()


def new_domain_token() -> str:
    return secrets.token_hex(16)


def dns_record(row: OrgDomain) -> dict[str, str]:
    """The TXT record that proves *row*'s domain belongs to the organization."""
    return {
        "type": "TXT",
        "name": f"{DNS_PREFIX}.{row.domain}",
        "value": DNS_VALUE.format(token=row.token),
    }


async def lookup_txt(name: str) -> list[str]:
    """The TXT values at *name*. Tests replace this."""

    def resolve() -> list[str]:
        try:
            answer = dns.resolver.resolve(name, "TXT", lifetime=5)
        except Exception:  # noqa: BLE001 - no record, no domain or no answer all mean "not verified"
            return []
        return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]

    return await asyncio.to_thread(resolve)


async def verify_domain(row: OrgDomain) -> bool:
    """Look the TXT record up and mark the domain verified when it matches. Refuses a domain another organization verified."""
    taken = (
        await OrgDomain.filter(env=row.env, domain=row.domain, verified_at__not_isnull=True)
        .exclude(id=row.id)
        .exists()
    )
    if taken:
        raise HTTPException(
            status_code=409, detail="another organization has already verified that domain"
        )
    expected = DNS_VALUE.format(token=row.token)
    if expected not in [v.strip() for v in await lookup_txt(dns_record(row)["name"])]:
        return False
    row.verified_at = datetime.now(UTC)
    await row.save(update_fields=["verified_at"])
    return True


def domain_view(row: OrgDomain) -> dict[str, Any]:
    return {
        "id": row.id,
        "domain": row.domain,
        "verified": row.verified_at is not None,
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
        "join": row.join,
        "role": row.role,
        "dns_record": None if row.verified_at else dns_record(row),
    }


async def joinable(user: User) -> list[OrgDomain]:
    """Verified domains matching *user*'s confirmed email, of organizations they are not in, that let people join."""
    domain = email_domain(user.email)
    if not domain or user.email_verified_at is None:
        return []
    rows = await OrgDomain.filter(
        env=user.env,
        domain=domain,
        verified_at__not_isnull=True,
        join__in=["suggest", "join"],
        organization__suspended_at=None,
    ).prefetch_related("organization")
    mine = set(await Membership.filter(user=user).values_list("organization_id", flat=True))
    return [row for row in rows if row.organization_id not in mine]


async def join_through_domain(user: User, row: OrgDomain, *, actor: str) -> Membership:
    org = row.organization
    await require_seat(org)
    roles = await roles_of(org)
    member = await Membership.create(
        organization=org, user=user, role=row.role if row.role in roles else "member"
    )
    await audit(
        org,
        "member.joined",
        actor=actor,
        actor_email=user.email,
        target=str(user.id),
        data={"domain": row.domain, "role": member.role},
    )
    return member


async def auto_join(user: User) -> list[str]:
    """Add *user* to every organization whose verified domain says ``join``. Organizations with no free seat are skipped."""
    joined: list[str] = []
    for row in await joinable(user):
        if row.join != "join":
            continue
        try:
            await join_through_domain(user, row, actor=str(user.id))
        except HTTPException:
            continue
        joined.append(row.organization.slug)
    return joined


# ── activity ────────────────────────────────────────────────────────────


async def audit(
    org: Organization,
    action: str,
    *,
    actor: str,
    actor_email: str | None = None,
    target: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    await OrgAuditEvent.create(
        organization=org,
        actor=actor,
        actor_email=actor_email,
        action=action,
        target=target,
        data=data or {},
    )


async def audit_page(
    org: Organization, *, limit: int = 50, before: str | None = None, action: str | None = None
) -> dict[str, Any]:
    query = OrgAuditEvent.filter(organization=org)
    if before:
        query = query.filter(id__lt=before.upper())
    if action:
        query = query.filter(action__startswith=action)
    rows = await query.order_by("-id").limit(limit + 1)
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "data": [
            {
                "id": row.id,
                "action": row.action,
                "actor": row.actor,
                "actor_email": row.actor_email,
                "target": row.target,
                "data": row.data or {},
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
        "next": rows[-1].id if more and rows else None,
    }


async def remove_member(org: Organization, user_id: str) -> None:
    await Membership.filter(organization=org, user_id=user_id).delete()
    team_ids = await Team.filter(organization=org).values_list("id", flat=True)
    await TeamMember.filter(team_id__in=list(team_ids), user_id=user_id).delete()


async def remove_from_team(org: Organization, team: str, user_id: str) -> int:
    """Take *user_id* out of team *team*; how many rows went (0 or 1)."""
    found = await Team.get_or_none(organization=org, slug=team)
    return await TeamMember.filter(team=found, user_id=user_id).delete() if found else 0
