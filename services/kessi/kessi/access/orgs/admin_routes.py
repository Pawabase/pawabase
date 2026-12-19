"""Organizations, for Studio and the application's own servers: every organization of an environment, the roles and permissions
they all share, and what the application alone may change (seats, ``app_metadata``, suspension).

These routes act as the application, so they skip the rules members are held to (who may hand out which role), but not the
invariants (an organization keeps an owner, roles and permissions must exist).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from tortoise.functions import Count

from kessi.access.orgs import access as org_access
from kessi.access.orgs.access import BUILTIN_ROLES, OWNER
from kessi.access.orgs.models import (
    Membership,
    Organization,
    OrgDomain,
    OrgPermission,
    OrgRole,
    Team,
    TeamMember,
)
from kessi.container import kessi_of
from kessi.control.gate.deps import reach
from kessi.identity.accounts.models import User

SLUG = r"^[a-z0-9][a-z0-9-]{1,62}$"
ADMIN = "admin"


class AdminOrgCreate(BaseModel):
    slug: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=200)
    owner_email: str | None = None
    metadata: dict = Field(default_factory=dict)
    app_metadata: dict = Field(default_factory=dict)
    max_members: int | None = Field(default=None, ge=1)


class AdminOrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    metadata: dict | None = None
    app_metadata: dict | None = None
    require_mfa: bool | None = None
    #: Seats. ``null`` removes the limit.
    max_members: int | None = Field(default=None, ge=1)
    suspended: bool | None = None


class AdminMemberAdd(BaseModel):
    email: str
    role: str = "member"


class AdminMemberRole(BaseModel):
    role: str


class RoleDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    permissions: list[str] = Field(default_factory=list)


class PermissionDefinition(BaseModel):
    description: str = Field(default="", max_length=500)


class AdminTeam(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    role: str | None = None


class AdminDomain(BaseModel):
    domain: str
    join: str = "off"
    role: str = "member"
    #: Mark it verified without a DNS check, for a domain the application already knows is the organization's.
    verified: bool = False


class AdminDomainUpdate(BaseModel):
    join: str | None = None
    role: str | None = None
    verified: bool | None = None


def register_admin(r: Router, *, prefix: str, tag: str, internal: bool = False) -> None:
    base = prefix
    tags = [tag]

    async def org_or_404(env: str, slug: str) -> Organization:
        found = await Organization.get_or_none(env=env, slug=slug)
        if found is None:
            raise HTTPException(status_code=404, detail="no such organization")
        return found

    async def user_by_email(env: str, email: str) -> User:
        found = await User.get_or_none(env=env, email=email.strip().lower(), deleted_at=None)
        if found is None:
            raise HTTPException(status_code=404, detail=f"no user with email {email}")
        return found

    async def last_owner(org: Organization, user_id: str) -> bool:
        owners = await Membership.filter(organization=org, role=OWNER).values_list(
            "user_id", flat=True
        )
        return len(owners) == 1 and str(owners[0]) == str(user_id)

    async def log(org: Organization, action: str, target: str | None = None, **data) -> None:
        await org_access.audit(org, action, actor=ADMIN, target=target, data=data)

    def summary(o: Organization, members: int) -> dict:
        return {
            "id": o.id,
            "slug": o.slug,
            "name": o.name,
            "members": members,
            "max_members": o.max_members,
            "require_mfa": o.require_mfa,
            "suspended": o.suspended_at is not None,
            "created_at": o.created_at.isoformat() if o.created_at else None,
        }

    def check_join(join: str | None) -> None:
        if join is not None and join not in org_access.JOIN_MODES:
            raise HTTPException(
                status_code=422, detail=f"join is one of {', '.join(org_access.JOIN_MODES)}"
            )

    # ── roles and permissions every organization shares ──────────────────

    @r.get(f"{base}/org-roles", tags=tags, summary="The roles every organization has")
    async def env_roles(ctx: HttpContext, env: str):
        await reach(ctx, env)
        roles = await org_access.environment_roles(env)
        counts = dict(
            await Membership.filter(organization__env=env)
            .annotate(n=Count("id"))
            .group_by("role")
            .values_list("role", "n")
        )
        return {"data": [role.view(members=counts.get(k, 0)) for k, role in roles.items()]}

    @r.put(
        f"{base}/org-roles/{{key}}",
        tags=tags,
        request_model=RoleDefinition,
        summary="Define a role every organization has, or change a built-in one",
    )
    async def put_env_role(ctx: HttpContext, env: str, key: str, payload: RoleDefinition):
        await reach(ctx, env)
        if key == OWNER:
            raise HTTPException(status_code=422, detail="the owner role always grants everything")
        if not org_access.ROLE_KEY.fullmatch(key):
            raise HTTPException(
                status_code=422,
                detail="a role key is lowercase letters, digits, dashes and underscores",
            )
        known = await org_access.catalog(env)
        try:
            perms, new = org_access.clean_permissions(payload.permissions, known, declare=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Defining a role that grants invoices.write declares invoices.write.
        for perm in new:
            await OrgPermission.get_or_create(env=env, key=perm)
        clash = await OrgRole.filter(organization__env=env, key=key).values_list(
            "organization__slug", flat=True
        )
        if clash:
            raise HTTPException(
                status_code=409,
                detail=f"organization {clash[0]!r} has a role of its own called {key!r}",
            )
        row = await OrgRole.filter(env=env, organization_id=None, key=key).first()
        if row is None:
            row = await OrgRole.create(
                env=env,
                organization=None,
                key=key,
                name=payload.name,
                description=payload.description,
                permissions=perms,
            )
            made = True
        else:
            row.name, row.description, row.permissions = payload.name, payload.description, perms
            await row.save()
            made = False
        view = (await org_access.environment_roles(env))[key].view()
        return created(view) if made else view

    @r.delete(
        f"{base}/org-roles/{{key}}",
        tags=tags,
        summary="Delete a shared role, or put a built-in role back as it was",
    )
    async def delete_env_role(ctx: HttpContext, env: str, key: str):
        await reach(ctx, env)
        row = await OrgRole.filter(env=env, organization_id=None, key=key).first()
        if row is None:
            raise HTTPException(status_code=404, detail="no such role")
        if key not in BUILTIN_ROLES and (used := await org_access.in_use(None, env, key)):
            raise HTTPException(
                status_code=409,
                detail=f"{used} members, teams, invitations or domains still use this role; move them first",
            )
        await row.delete()
        return no_content()

    @r.get(
        f"{base}/org-permissions",
        tags=tags,
        summary="The permissions organization roles can grant",
    )
    async def env_permissions(ctx: HttpContext, env: str):
        await reach(ctx, env)
        known = await org_access.catalog(env)
        return {
            "data": [
                {"key": k, "description": v, "system": k in org_access.SYSTEM_PERMISSIONS}
                for k, v in known.items()
            ]
        }

    @r.put(
        f"{base}/org-permissions/{{key}}",
        tags=tags,
        request_model=PermissionDefinition,
        summary="Declare an application permission organization roles can grant",
    )
    async def put_permission(ctx: HttpContext, env: str, key: str, payload: PermissionDefinition):
        await reach(ctx, env)
        if key.startswith("org:"):
            raise HTTPException(
                status_code=422, detail="permissions starting with org: are the system's own"
            )
        if not org_access.PERMISSION_KEY.fullmatch(key) or len(key) > 100:
            raise HTTPException(
                status_code=422,
                detail="a permission is lowercase words joined by dots, like invoices.write",
            )
        row, made = await OrgPermission.get_or_create(
            env=env, key=key, defaults={"description": payload.description}
        )
        if not made and row.description != payload.description:
            row.description = payload.description
            await row.save(update_fields=["description"])
        view = {"key": row.key, "description": row.description, "system": False}
        return created(view) if made else view

    @r.delete(
        f"{base}/org-permissions/{{key}}",
        tags=tags,
        summary="Remove an application permission from every role",
    )
    async def delete_permission(ctx: HttpContext, env: str, key: str):
        await reach(ctx, env)
        row = await OrgPermission.get_or_none(env=env, key=key)
        if row is None:
            raise HTTPException(status_code=404, detail="no such permission")
        await row.delete()
        # Roles stop listing it, so nothing quietly regains it if it is declared again.
        for role in await OrgRole.filter(env=env):
            if key in (role.permissions or []):
                role.permissions = [p for p in role.permissions if p != key]
                await role.save(update_fields=["permissions"])
        return no_content()

    # ── organizations ────────────────────────────────────────────────────

    @r.get(f"{base}/orgs", tags=tags, summary="All organizations")
    async def orgs(ctx: HttpContext, env: str):
        await reach(ctx, env)
        rows = (
            await Organization.filter(env=env)
            .annotate(member_count=Count("memberships"))
            .order_by("slug")
        )
        return {"data": [summary(o, o.member_count) for o in rows]}

    @r.get(
        f"{base}/orgs/{{slug}}",
        tags=tags,
        summary="One organization with its members, roles, teams and domains",
    )
    async def org(ctx: HttpContext, env: str, slug: str):
        await reach(ctx, env)
        found = await org_or_404(env, slug)
        members = await Membership.filter(organization=found).prefetch_related("user")
        teams = await Team.filter(organization=found).order_by("slug")
        team_members: dict[str, list[str]] = {}
        for tm in await TeamMember.filter(team__organization=found).prefetch_related("team"):
            team_members.setdefault(tm.team.slug, []).append(str(tm.user_id))
        roles = await org_access.roles_of(found)
        counts: dict[str, int] = {}
        for m in members:
            counts[m.role] = counts.get(m.role, 0) + 1
        return {
            **summary(found, len(members)),
            "metadata": found.metadata or {},
            "app_metadata": found.app_metadata or {},
            "seats_used": await org_access.seats_used(found, invitations=True),
            "members": [
                {
                    "user_id": str(m.user.id),
                    "email": m.user.email,
                    "name": m.user.name,
                    "role": m.role,
                    "joined_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in members
            ],
            "roles": [role.view(members=counts.get(k, 0)) for k, role in roles.items()],
            "teams": [
                {
                    "slug": t.slug,
                    "name": t.name,
                    "description": t.description or "",
                    "role": t.role,
                    "members": team_members.get(t.slug, []),
                }
                for t in teams
            ],
            "domains": [
                org_access.domain_view(d)
                for d in await OrgDomain.filter(organization=found).order_by("domain")
            ],
        }

    @r.post(
        f"{base}/orgs",
        tags=tags,
        request_model=AdminOrgCreate,
        summary="Create an organization, optionally with an owner",
    )
    async def create_org(ctx: HttpContext, env: str, payload: AdminOrgCreate):
        await reach(ctx, env)
        if await Organization.filter(env=env, slug=payload.slug).exists():
            raise HTTPException(status_code=409, detail="that slug is taken")
        owner = await user_by_email(env, payload.owner_email) if payload.owner_email else None
        org = await Organization.create(
            env=env,
            slug=payload.slug,
            name=payload.name,
            metadata=payload.metadata,
            app_metadata=payload.app_metadata,
            max_members=payload.max_members,
            created_by=None,
        )
        if owner is not None:
            await Membership.create(organization=org, user=owner, role=OWNER)
        await log(org, "org.created", org.slug)
        await kessi_of(ctx).emit(
            env,
            "organization.created",
            {"organization": org.slug, "user_id": str(owner.id) if owner else None},
            actor=ADMIN,
        )
        return created({"slug": org.slug, "name": org.name, "id": org.id})

    @r.patch(
        f"{base}/orgs/{{slug}}",
        tags=tags,
        request_model=AdminOrgUpdate,
        summary="Change an organization: details, seats, security, suspension",
    )
    async def update_org(ctx: HttpContext, env: str, slug: str, payload: AdminOrgUpdate):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        given = payload.model_fields_set
        if payload.name is not None:
            org.name = payload.name
        if payload.metadata is not None:
            org.metadata = payload.metadata
        if payload.app_metadata is not None:
            org.app_metadata = payload.app_metadata
        if payload.require_mfa is not None:
            org.require_mfa = payload.require_mfa
        if "max_members" in given:
            org.max_members = payload.max_members
        if payload.suspended is not None and payload.suspended != (org.suspended_at is not None):
            org.suspended_at = datetime.now(UTC) if payload.suspended else None
            await kessi_of(ctx).emit(
                env,
                "organization.suspended" if payload.suspended else "organization.restored",
                {"organization": slug},
                actor=ADMIN,
            )
        await org.save()
        await log(org, "org.updated", slug, fields=sorted(given))
        return {
            **summary(org, await Membership.filter(organization=org).count()),
            "metadata": org.metadata or {},
            "app_metadata": org.app_metadata or {},
        }

    @r.delete(
        f"{base}/orgs/{{slug}}",
        tags=tags,
        summary="Delete an organization with its memberships, teams and invitations",
    )
    async def delete_org(ctx: HttpContext, env: str, slug: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        await org.delete()
        await kessi_of(ctx).emit(env, "organization.deleted", {"organization": slug}, actor=ADMIN)
        return no_content()

    @r.get(
        f"{base}/orgs/{{slug}}/audit", tags=tags, summary="An organization's activity"
    )
    async def audit(ctx: HttpContext, env: str, slug: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        params = ctx.query_params
        return await org_access.audit_page(
            org,
            limit=max(1, min(int(params.get("limit", 50)), 200)),
            before=params.get("before"),
            action=params.get("action"),
        )

    # ── members ──────────────────────────────────────────────────────────

    @r.post(
        f"{base}/orgs/{{slug}}/members",
        tags=tags,
        request_model=AdminMemberAdd,
        summary="Add an existing user to an organization",
    )
    async def add_member(ctx: HttpContext, env: str, slug: str, payload: AdminMemberAdd):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        await org_access.role_or_422(org, payload.role)
        user = await user_by_email(env, payload.email)
        if await Membership.filter(organization=org, user=user).exists():
            raise HTTPException(status_code=409, detail="already a member")
        # Pending invitations hold a seat, as they do when inviting.
        await org_access.require_seat(org, invitations=True)
        await Membership.create(organization=org, user=user, role=payload.role)
        await log(org, "member.added", str(user.id), role=payload.role)
        return created({"user_id": str(user.id), "email": user.email, "role": payload.role})

    @r.patch(
        f"{base}/orgs/{{slug}}/members/{{user_id}}",
        tags=tags,
        request_model=AdminMemberRole,
        summary="Change a member's role",
    )
    async def set_member_role(
        ctx: HttpContext, env: str, slug: str, user_id: str, payload: AdminMemberRole
    ):
        org = await org_or_404(env, slug)
        await org_access.role_or_422(org, payload.role)
        member = await Membership.get_or_none(organization=org, user_id=user_id.upper())
        if member is None:
            raise HTTPException(status_code=404, detail="not a member")
        if member.role == OWNER and payload.role != OWNER and await last_owner(org, member.user_id):
            raise HTTPException(status_code=422, detail="an organization needs at least one owner")
        before = member.role
        member.role = payload.role
        await member.save()
        await log(org, "member.role_changed", str(member.user_id), before=before, after=payload.role)
        return {"user_id": str(member.user_id), "role": member.role}

    @r.delete(
        f"{base}/orgs/{{slug}}/members/{{user_id}}",
        tags=tags,
        summary="Remove a member from an organization",
    )
    async def remove_member(ctx: HttpContext, env: str, slug: str, user_id: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        member = await Membership.get_or_none(organization=org, user_id=user_id.upper())
        if member is None:
            raise HTTPException(status_code=404, detail="not a member")
        if member.role == OWNER and await last_owner(org, member.user_id):
            raise HTTPException(status_code=422, detail="an organization needs at least one owner")
        await org_access.remove_member(org, member.user_id)
        await log(org, "member.removed", str(member.user_id))
        return no_content()

    # ── an organization's own roles ──────────────────────────────────────

    @r.put(
        f"{base}/orgs/{{slug}}/roles/{{key}}",
        tags=tags,
        request_model=RoleDefinition,
        summary="Create or change a role of one organization's own",
    )
    async def put_org_role(ctx: HttpContext, env: str, slug: str, key: str, payload: RoleDefinition):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        if not org_access.ROLE_KEY.fullmatch(key):
            raise HTTPException(
                status_code=422,
                detail="a role key is lowercase letters, digits, dashes and underscores",
            )
        if key in await org_access.environment_roles(env):
            raise HTTPException(status_code=409, detail=f"{key!r} is a role every organization has")
        try:
            perms, _ = org_access.clean_permissions(payload.permissions, await org_access.catalog(env))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row = await OrgRole.get_or_none(organization=org, key=key)
        made = row is None
        if row is None:
            await OrgRole.create(
                env=env,
                organization=org,
                key=key,
                name=payload.name,
                description=payload.description,
                permissions=perms,
            )
        else:
            row.name, row.description, row.permissions = payload.name, payload.description, perms
            await row.save()
        await log(org, "role.saved", key, permissions=perms, created=made)
        view = (await org_access.roles_of(org))[key].view()
        return created(view) if made else view

    @r.delete(
        f"{base}/orgs/{{slug}}/roles/{{key}}",
        tags=tags,
        summary="Delete one organization's own role",
    )
    async def delete_org_role(ctx: HttpContext, env: str, slug: str, key: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        row = await OrgRole.get_or_none(organization=org, key=key)
        if row is None:
            raise HTTPException(status_code=404, detail="no such role of this organization's own")
        if used := await org_access.in_use(org, env, key):
            raise HTTPException(
                status_code=409,
                detail=f"{used} members, teams, invitations or domains still use this role; move them first",
            )
        await row.delete()
        await log(org, "role.deleted", key)
        return no_content()

    # ── teams ────────────────────────────────────────────────────────────

    @r.put(
        f"{base}/orgs/{{slug}}/teams/{{team}}",
        tags=tags,
        request_model=AdminTeam,
        summary="Create or change a team",
    )
    async def put_team(ctx: HttpContext, env: str, slug: str, team: str, payload: AdminTeam):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        if payload.role == OWNER:
            raise HTTPException(status_code=422, detail="a team cannot make its members owners")
        if payload.role:
            await org_access.role_or_422(org, payload.role)
        found = await Team.get_or_none(organization=org, slug=team)
        made = found is None
        if found is None:
            if not re.fullmatch(SLUG, team):
                raise HTTPException(
                    status_code=422, detail="a team slug is lowercase letters, digits and dashes"
                )
            found = await Team.create(
                organization=org,
                slug=team,
                name=payload.name,
                description=payload.description,
                role=payload.role,
            )
        else:
            found.name, found.description, found.role = payload.name, payload.description, payload.role
            await found.save()
        await log(org, "team.created" if made else "team.updated", team, role=payload.role)
        view = {
            "slug": found.slug,
            "name": found.name,
            "description": found.description,
            "role": found.role,
        }
        return created(view) if made else view

    @r.delete(f"{base}/orgs/{{slug}}/teams/{{team}}", tags=tags, summary="Delete a team")
    async def delete_team(ctx: HttpContext, env: str, slug: str, team: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        if not await Team.filter(organization=org, slug=team).delete():
            raise HTTPException(status_code=404, detail="no such team")
        await log(org, "team.deleted", team)
        return no_content()

    @r.put(
        f"{base}/orgs/{{slug}}/teams/{{team}}/members/{{user_id}}",
        tags=tags,
        summary="Put a member in a team",
    )
    async def add_to_team(ctx: HttpContext, env: str, slug: str, team: str, user_id: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        user_id = user_id.upper()
        found = await Team.get_or_none(organization=org, slug=team)
        if found is None or not await Membership.filter(organization=org, user_id=user_id).exists():
            raise HTTPException(status_code=404, detail="no such team or member")
        _, made = await TeamMember.get_or_create(team=found, user_id=user_id)
        if made:
            await log(org, "team.member_added", user_id, team=team)
        return {"team": team, "user_id": user_id}

    @r.delete(
        f"{base}/orgs/{{slug}}/teams/{{team}}/members/{{user_id}}",
        tags=tags,
        summary="Take a member out of a team",
    )
    async def remove_from_team(ctx: HttpContext, env: str, slug: str, team: str, user_id: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        user_id = user_id.upper()
        if await org_access.remove_from_team(org, team, user_id):
            await log(org, "team.member_removed", user_id, team=team)
        return no_content()

    # ── domains ──────────────────────────────────────────────────────────

    async def domain_or_404(org: Organization, domain: str) -> OrgDomain:
        row = await OrgDomain.get_or_none(organization=org, domain=domain.strip().lower())
        if row is None:
            raise HTTPException(status_code=404, detail="no such domain")
        return row

    async def mark_verified(row: OrgDomain) -> None:
        if (
            await OrgDomain.filter(env=row.env, domain=row.domain, verified_at__not_isnull=True)
            .exclude(id=row.id)
            .exists()
        ):
            raise HTTPException(
                status_code=409, detail="another organization has already verified that domain"
            )
        row.verified_at = datetime.now(UTC)

    @r.post(
        f"{base}/orgs/{{slug}}/domains",
        tags=tags,
        request_model=AdminDomain,
        summary="Claim an email domain for an organization",
    )
    async def add_domain(ctx: HttpContext, env: str, slug: str, payload: AdminDomain):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        try:
            domain = org_access.normalise_domain(payload.domain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        check_join(payload.join)
        if payload.role == OWNER:
            raise HTTPException(
                status_code=422, detail="people joining through a domain cannot be owners"
            )
        await org_access.role_or_422(org, payload.role)
        if await OrgDomain.filter(organization=org, domain=domain).exists():
            raise HTTPException(
                status_code=409, detail="the organization already claims that domain"
            )
        row = OrgDomain(
            env=env,
            organization=org,
            domain=domain,
            token=org_access.new_domain_token(),
            join=payload.join,
            role=payload.role,
        )
        if payload.verified:
            await mark_verified(row)
        await row.save()
        await log(org, "domain.added", domain, verified=payload.verified)
        return created(org_access.domain_view(row))

    @r.patch(
        f"{base}/orgs/{{slug}}/domains/{{domain}}",
        tags=tags,
        request_model=AdminDomainUpdate,
        summary="Change who joins through a domain, or mark it verified",
    )
    async def update_domain(
        ctx: HttpContext, env: str, slug: str, domain: str, payload: AdminDomainUpdate
    ):
        org = await org_or_404(env, slug)
        row = await domain_or_404(org, domain)
        check_join(payload.join)
        if payload.role is not None:
            if payload.role == OWNER:
                raise HTTPException(
                    status_code=422, detail="people joining through a domain cannot be owners"
                )
            await org_access.role_or_422(org, payload.role)
            row.role = payload.role
        if payload.join is not None:
            row.join = payload.join
        if payload.verified is True and row.verified_at is None:
            await mark_verified(row)
        elif payload.verified is False:
            row.verified_at = None
        await row.save()
        await log(org, "domain.updated", row.domain, join=row.join, role=row.role)
        return org_access.domain_view(row)

    @r.post(
        f"{base}/orgs/{{slug}}/domains/{{domain}}/verify",
        tags=tags,
        summary="Check a domain's DNS record",
    )
    async def verify_domain(ctx: HttpContext, env: str, slug: str, domain: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        row = await domain_or_404(org, domain)
        if row.verified_at is None and not await org_access.verify_domain(row):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "dns_record_missing",
                    "message": "the TXT record was not found yet",
                    "dns_record": org_access.dns_record(row),
                },
            )
        return org_access.domain_view(row)

    @r.delete(
        f"{base}/orgs/{{slug}}/domains/{{domain}}",
        tags=tags,
        summary="Stop an organization claiming a domain",
    )
    async def delete_domain(ctx: HttpContext, env: str, slug: str, domain: str):
        await reach(ctx, env)
        org = await org_or_404(env, slug)
        row = await domain_or_404(org, domain)
        await row.delete()
        await log(org, "domain.removed", row.domain)
        return no_content()
