"""Organizations, for the signed-in user: members, roles, teams, invitations, domains, security and activity.

What a member may do is decided by their role's permissions (see :mod:`kessi.access.orgs.access`), not by a fixed list
of manager roles: an organization that gives its ``support`` role ``org:members.invite`` lets support invite people.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from kessi.access.orgs import access as org_access
from kessi.access.orgs import invitations as invites
from kessi.access.orgs.access import OWNER, Access
from kessi.access.orgs.models import (
    Invitation,
    Membership,
    Organization,
    OrgDomain,
    OrgRole,
    Team,
    TeamMember,
)
from kessi.container import kessi_of
from kessi.control.gate.deps import signed_in_user
from kessi.identity.accounts.models import User
from kessi.identity.links import service as links
from kessi.platform.fields import upsert

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
TAG = ["organizations"]


class OrgBody(BaseModel):
    slug: str = Field(pattern=SLUG.pattern)
    name: str = Field(min_length=1, max_length=200)
    metadata: dict = Field(default_factory=dict)


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    metadata: dict | None = None


class InviteBody(BaseModel):
    email: str
    role: str = "member"
    redirect_to: str | None = None


class RoleBody(BaseModel):
    role: str


class OrgRoleBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    permissions: list[str] = Field(default_factory=list)


class TeamBody(BaseModel):
    slug: str = Field(pattern=SLUG.pattern)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=500)
    role: str | None = None


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    role: str | None = None


class AcceptBody(BaseModel):
    token: str


class TransferBody(BaseModel):
    user_id: str
    #: What the current owner becomes; ``owner`` keeps them an owner alongside the new one.
    keep_role: str = "admin"


class OrgDomainBody(BaseModel):
    domain: str
    join: str = "off"
    role: str = "member"


class OrgDomainUpdate(BaseModel):
    join: str | None = None
    role: str | None = None


class SecurityBody(BaseModel):
    require_mfa: bool | None = None


def org_view(org: Organization, access: Access | None = None) -> dict:
    return {
        "id": org.id,
        "slug": org.slug,
        "name": org.name,
        "metadata": org.metadata or {},
        "app_metadata": org.app_metadata or {},
        "role": access.role if access else None,
        "permissions": access.permissions if access else [],
        "my_teams": access.teams if access else [],
        "require_mfa": org.require_mfa,
        "max_members": org.max_members,
        "suspended": org.suspended_at is not None,
        "created_at": org.created_at.isoformat() if org.created_at else None,
    }


def team_view(team: Team, members: int | None = None) -> dict:
    out = {
        "slug": team.slug,
        "name": team.name,
        "description": team.description or "",
        "role": team.role,
    }
    if members is not None:
        out["members"] = members
    return out


async def member_access(
    ctx: HttpContext, slug: str, permission: str | None = None, *, read_only: bool = False
) -> tuple[User, Access]:
    user, principal = await signed_in_user(ctx)
    access = await org_access.require(
        user, slug, permission, read_only=read_only, aal=principal.claims.get("aal")
    )
    return user, access


def user_id_of(ctx: HttpContext) -> str:
    principal = ctx.scope.get("user")
    return str(getattr(principal, "identity", "") or "").upper()


def _upper(user_id: str) -> str:
    return user_id.upper()  # ULIDs are case-insensitive


def register(r: Router) -> None:
    async def settings(ctx: HttpContext, env: str) -> dict:
        return (await kessi_of(ctx).config(env)).policy("organizations")

    async def log(access: Access, user: User, action: str, target=None, **data) -> None:
        await org_access.audit(
            access.org, action, actor=str(user.id), actor_email=user.email, target=target, data=data
        )

    # ── organizations ────────────────────────────────────────────────────

    @r.get("/orgs", tags=TAG, summary="Organizations I belong to")
    async def my_orgs(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        rows = await Membership.filter(user=user).prefetch_related("organization")
        return {"data": [{**org_view(m.organization), "role": m.role} for m in rows]}

    @r.post("/orgs", tags=TAG, request_model=OrgBody, summary="Create an organization")
    async def create_org(ctx: HttpContext, payload: OrgBody):
        user, _ = await signed_in_user(ctx)
        rules = await settings(ctx, user.env)
        if not rules["create"]:
            raise HTTPException(
                status_code=403, detail="this application creates organizations for you"
            )
        if (
            rules["max_per_user"]
            and await Organization.filter(env=user.env, created_by=user.id).count()
            >= rules["max_per_user"]
        ):
            raise HTTPException(
                status_code=409,
                detail=f"you can create at most {rules['max_per_user']} organizations",
            )
        if await Organization.filter(env=user.env, slug=payload.slug).exists():
            raise HTTPException(status_code=409, detail="that slug is taken")
        org = await Organization.create(
            env=user.env,
            slug=payload.slug,
            name=payload.name,
            metadata=payload.metadata,
            created_by=user.id,
        )
        member = await Membership.create(organization=org, user=user, role=OWNER)
        access = await org_access.access_for(org, member)
        await log(access, user, "org.created", org.slug)
        await kessi_of(ctx).emit(
            user.env,
            "organization.created",
            {"organization": org.slug, "user_id": str(user.id)},
            actor=str(user.id),
        )
        return created(org_view(org, access))

    @r.get("/orgs/{slug}", tags=TAG, summary="An organization, with what I may do in it")
    async def get_org(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, read_only=True)
        org = access.org
        return {
            **org_view(org, access),
            "members": await Membership.filter(organization=org).count(),
            "teams": await Team.filter(organization=org).count(),
        }

    @r.patch("/orgs/{slug}", tags=TAG, request_model=OrgUpdate, summary="Update an organization")
    async def update_org(ctx: HttpContext, slug: str, payload: OrgUpdate):
        user, access = await member_access(ctx, slug, "org:update")
        org = access.org
        changed = []
        if payload.name is not None:
            org.name = payload.name
            changed.append("name")
        if payload.metadata is not None:
            org.metadata = payload.metadata
            changed.append("metadata")
        await org.save()
        await log(access, user, "org.updated", org.slug, fields=changed)
        return org_view(org, access)

    @r.delete("/orgs/{slug}", tags=TAG, summary="Delete an organization")
    async def delete_org(ctx: HttpContext, slug: str):
        user, access = await member_access(ctx, slug, "org:delete")
        await access.org.delete()
        await kessi_of(ctx).emit(
            user.env, "organization.deleted", {"organization": slug}, actor=str(user.id)
        )
        return no_content()

    @r.post(
        "/orgs/{slug}/transfer",
        tags=TAG,
        request_model=TransferBody,
        summary="Hand ownership to another member (owners only)",
    )
    async def transfer(ctx: HttpContext, slug: str, payload: TransferBody):
        user, access = await member_access(ctx, slug)
        if not access.is_owner:
            raise HTTPException(status_code=403, detail="only an owner can hand over ownership")
        target_id = _upper(payload.user_id)
        if target_id == user.id:
            raise HTTPException(status_code=422, detail="you are already an owner")
        target = await Membership.get_or_none(organization=access.org, user_id=target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="not a member")
        await org_access.role_or_422(access.org, payload.keep_role)
        target.role = OWNER
        await target.save(update_fields=["role"])
        access.membership.role = payload.keep_role
        await access.membership.save(update_fields=["role"])
        await log(access, user, "owner.transferred", target_id, kept=payload.keep_role)
        await kessi_of(ctx).emit(
            user.env,
            "organization.ownership_transferred",
            {"organization": slug, "from": str(user.id), "to": target_id},
            actor=str(user.id),
        )
        return {"owner": target_id, "your_role": payload.keep_role}

    # ── members ──────────────────────────────────────────────────────────

    @r.get("/orgs/{slug}/members", tags=TAG, summary="Members")
    async def members(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, read_only=True)
        rows = await Membership.filter(organization=access.org).prefetch_related("user")
        teams: dict[str, list[str]] = {}
        for tm in await TeamMember.filter(team__organization=access.org).prefetch_related("team"):
            teams.setdefault(str(tm.user_id), []).append(tm.team.slug)
        return {
            "data": [
                {
                    "user_id": str(m.user.id),
                    "email": m.user.email,
                    "name": m.user.name,
                    "avatar_url": m.user.avatar_url,
                    "role": m.role,
                    "teams": sorted(teams.get(str(m.user.id), [])),
                    "joined_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in rows
            ]
        }

    @r.put(
        "/orgs/{slug}/members/{user_id}",
        tags=TAG,
        request_model=RoleBody,
        summary="Change a member's role",
    )
    async def set_role(ctx: HttpContext, slug: str, user_id: str, payload: RoleBody):
        user_id = _upper(user_id)
        user, access = await member_access(ctx, slug, "org:members.manage")
        org = access.org
        await org_access.role_or_422(org, payload.role)
        target = await Membership.get_or_none(organization=org, user_id=user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="not a member")
        if target.role == OWNER and not access.is_owner:
            raise HTTPException(status_code=403, detail="only owners can change an owner's role")
        await org_access.check_grant(access, org, payload.role)
        if not access.is_owner and not access.covers(
            await org_access.role_permissions(org, target.role)
        ):
            raise HTTPException(
                status_code=403,
                detail="that member's role has permissions you do not have yourself",
            )
        if (
            target.role == OWNER
            and payload.role != OWNER
            and await Membership.filter(organization=org, role=OWNER).count() <= 1
        ):
            raise HTTPException(status_code=409, detail="an organization keeps at least one owner")
        before = target.role
        target.role = payload.role
        await target.save(update_fields=["role"])
        await log(access, user, "member.role_changed", user_id, before=before, after=payload.role)
        await kessi_of(ctx).emit(
            user.env,
            "organization.member_role_changed",
            {"organization": slug, "user_id": user_id, "before": before, "after": payload.role},
            actor=str(user.id),
        )
        return {"user_id": str(user_id), "role": payload.role}

    @r.delete("/orgs/{slug}/members/{user_id}", tags=TAG, summary="Remove a member (or leave)")
    async def remove_member(ctx: HttpContext, slug: str, user_id: str):
        user_id = _upper(user_id)
        leaving = user_id == user_id_of(ctx)
        user, access = await member_access(
            ctx, slug, None if leaving else "org:members.manage", read_only=leaving
        )
        org = access.org
        target = await Membership.get_or_none(organization=org, user_id=user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="not a member")
        if not leaving:
            if target.role == OWNER and not access.is_owner:
                raise HTTPException(status_code=403, detail="only owners can remove an owner")
            if not access.is_owner and not access.covers(
                await org_access.role_permissions(org, target.role)
            ):
                raise HTTPException(
                    status_code=403,
                    detail="that member's role has permissions you do not have yourself",
                )
        if (
            target.role == OWNER
            and await Membership.filter(organization=org, role=OWNER).count() <= 1
        ):
            raise HTTPException(status_code=409, detail="an organization keeps at least one owner")
        await org_access.remove_member(org, user_id)
        await log(access, user, "member.left" if leaving else "member.removed", user_id)
        await kessi_of(ctx).emit(
            user.env,
            "organization.member_removed",
            {"organization": slug, "user_id": user_id, "left": leaving},
            actor=str(user.id),
        )
        return no_content()

    # ── roles and permissions ────────────────────────────────────────────

    @r.get("/orgs/{slug}/roles", tags=TAG, summary="The roles members can have here")
    async def roles(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, read_only=True)
        rows = await org_access.roles_of(access.org)
        counts: dict[str, int] = {}
        for role in await Membership.filter(organization=access.org).values_list("role", flat=True):
            counts[role] = counts.get(role, 0) + 1
        rules = await settings(ctx, access.org.env)
        return {
            "data": [role.view(members=counts.get(key, 0)) for key, role in rows.items()],
            "custom_roles": rules["custom_roles"],
        }

    @r.get(
        "/orgs/{slug}/permissions",
        tags=TAG,
        summary="The permissions a role here can grant",
    )
    async def permissions(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, read_only=True)
        known = await org_access.catalog(access.org.env)
        return {
            "data": [
                {"key": k, "description": v, "system": k in org_access.SYSTEM_PERMISSIONS}
                for k, v in known.items()
            ]
        }

    @r.put(
        "/orgs/{slug}/roles/{key}",
        tags=TAG,
        request_model=OrgRoleBody,
        summary="Create or change a role of this organization's own",
    )
    async def put_role(ctx: HttpContext, slug: str, key: str, payload: OrgRoleBody):
        user, access = await member_access(ctx, slug, "org:roles.manage")
        org = access.org
        rules = await settings(ctx, org.env)
        if not rules["custom_roles"]:
            raise HTTPException(
                status_code=403, detail="organizations cannot define roles in this application"
            )
        if not org_access.ROLE_KEY.fullmatch(key):
            raise HTTPException(
                status_code=422,
                detail="a role key is lowercase letters, digits, dashes and underscores",
            )
        if key in await org_access.environment_roles(org.env):
            raise HTTPException(
                status_code=409,
                detail=f"{key!r} is one of the application's roles; choose another key",
            )
        known = await org_access.catalog(org.env)
        try:
            perms, _ = org_access.clean_permissions(payload.permissions, known)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not access.covers(org_access.expand(perms, known)):
            raise HTTPException(
                status_code=403,
                detail="a role you make cannot grant permissions you do not have yourself",
            )
        row = await OrgRole.get_or_none(organization=org, key=key)
        if row is None:
            if await OrgRole.filter(organization=org).count() >= rules["max_custom_roles"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"an organization can have {rules['max_custom_roles']} roles of its own",
                )
            row = await OrgRole.create(
                env=org.env,
                organization=org,
                key=key,
                name=payload.name,
                description=payload.description,
                permissions=perms,
            )
            created_now = True
        else:
            row.name, row.description, row.permissions = payload.name, payload.description, perms
            await row.save()
            created_now = False
        await log(access, user, "role.saved", key, permissions=perms, created=created_now)
        role = (await org_access.roles_of(org))[key]
        return created(role.view()) if created_now else role.view()

    @r.delete(
        "/orgs/{slug}/roles/{key}", tags=TAG, summary="Delete one of this organization's roles"
    )
    async def delete_role(ctx: HttpContext, slug: str, key: str):
        user, access = await member_access(ctx, slug, "org:roles.manage")
        row = await OrgRole.get_or_none(organization=access.org, key=key)
        if row is None:
            raise HTTPException(status_code=404, detail="no such role of this organization's own")
        if used := await org_access.in_use(access.org, access.org.env, key):
            raise HTTPException(
                status_code=409,
                detail=f"{used} members, teams, invitations or domains still use this role; move them first",
            )
        await row.delete()
        await log(access, user, "role.deleted", key)
        return no_content()

    # ── invitations ──────────────────────────────────────────────────────

    @r.post(
        "/orgs/{slug}/invitations",
        tags=TAG,
        request_model=InviteBody,
        summary="Invite someone by email",
    )
    async def invite(ctx: HttpContext, slug: str, payload: InviteBody):
        user, access = await member_access(ctx, slug, "org:members.invite")
        await org_access.role_or_422(access.org, payload.role)
        await org_access.check_grant(access, access.org, payload.role)
        config = await kessi_of(ctx).config(user.env)
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        invitation = await invites.invite(
            kessi_of(ctx),
            config,
            access.org,
            email=payload.email,
            role=payload.role,
            invited_by=user.id,
            redirect_to=payload.redirect_to,
            actor=str(user.id),
        )
        return created(
            {
                "id": invitation.id,
                "email": invitation.email,
                "role": invitation.role,
                "expires_at": invitation.expires_at.isoformat(),
            }
        )

    @r.get("/orgs/{slug}/invitations", tags=TAG, summary="Pending invitations")
    async def invitations(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, "org:members.invite", read_only=True)
        rows = await Invitation.filter(
            organization=access.org,
            accepted_at=None,
            revoked_at=None,
            expires_at__gt=datetime.now(UTC),
        )
        return {
            "data": [
                {
                    "id": i.id,
                    "email": i.email,
                    "role": i.role,
                    "invited_by": i.invited_by,
                    "expires_at": i.expires_at.isoformat(),
                }
                for i in rows
            ]
        }

    @r.delete(
        "/orgs/{slug}/invitations/{invitation_id}",
        tags=TAG,
        summary="Withdraw an invitation",
    )
    async def revoke_invitation(ctx: HttpContext, slug: str, invitation_id: str):
        invitation_id = _upper(invitation_id)
        user, access = await member_access(ctx, slug, "org:members.invite")
        row = await Invitation.get_or_none(
            id=invitation_id, organization=access.org, accepted_at=None, revoked_at=None
        )
        if row is None:
            raise HTTPException(status_code=404, detail="no such invitation")
        row.revoked_at = datetime.now(UTC)
        await row.save(update_fields=["revoked_at"])
        await log(access, user, "invitation.revoked", row.email)
        return no_content()

    @r.post(
        "/invitations/accept",
        tags=TAG,
        request_model=AcceptBody,
        summary="Accept an invitation",
    )
    async def accept(ctx: HttpContext, payload: AcceptBody):
        user, _ = await signed_in_user(ctx)
        config = await kessi_of(ctx).config(user.env)
        row = await links.consume(kessi_of(ctx), config, "invite", payload.token, peek=True)
        invitation = (
            await Invitation.filter(token_id=row.id, revoked_at=None, accepted_at=None)
            .prefetch_related("organization")
            .first()
        )
        if invitation is None:
            raise HTTPException(status_code=400, detail="the invitation is no longer valid")
        if invitation.email != user.email:
            raise HTTPException(
                status_code=403, detail="this invitation was sent to another address"
            )
        org = invitation.organization
        if org.suspended_at is not None:
            raise HTTPException(status_code=423, detail="this organization is suspended")
        roles = await org_access.roles_of(org)
        role = invitation.role if invitation.role in roles else "member"
        already = await Membership.filter(organization=org, user=user).exists()
        if not already:
            await org_access.require_seat(org)
        await links.consume(kessi_of(ctx), config, "invite", payload.token)
        await upsert(Membership, organization=org, user=user, defaults={"role": role})
        invitation.accepted_at = datetime.now(UTC)
        await invitation.save(update_fields=["accepted_at"])
        await org_access.audit(
            org,
            "member.joined",
            actor=str(user.id),
            actor_email=user.email,
            target=str(user.id),
            data={"role": role, "via": "invitation"},
        )
        await kessi_of(ctx).emit(
            user.env,
            "invitation.accepted",
            {"organization": org.slug, "user_id": str(user.id)},
            actor=str(user.id),
        )
        member = await Membership.get(organization=org, user=user)
        return org_view(org, await org_access.access_for(org, member))

    # ── joining through an email domain ──────────────────────────────────

    @r.get(
        "/joinable-orgs",
        tags=TAG,
        summary="Organizations I can join because of my email domain",
    )
    async def joinable(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        rows = await org_access.joinable(user)
        return {
            "data": [
                {
                    "slug": row.organization.slug,
                    "name": row.organization.name,
                    "domain": row.domain,
                    "role": row.role,
                }
                for row in rows
            ]
        }

    @r.post(
        "/joinable-orgs/{slug}/join",
        tags=TAG,
        summary="Join an organization through my email domain",
    )
    async def join(ctx: HttpContext, slug: str):
        user, _ = await signed_in_user(ctx)
        row = next(
            (d for d in await org_access.joinable(user) if d.organization.slug == slug), None
        )
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="no organization here lets people with your email address join",
            )
        member = await org_access.join_through_domain(user, row, actor=str(user.id))
        await kessi_of(ctx).emit(
            user.env,
            "organization.member_joined",
            {"organization": slug, "user_id": str(user.id), "via": "domain"},
            actor=str(user.id),
        )
        return created(
            org_view(row.organization, await org_access.access_for(row.organization, member))
        )

    # ── teams ────────────────────────────────────────────────────────────

    async def team_or_404(org: Organization, slug: str) -> Team:
        team = await Team.get_or_none(organization=org, slug=slug)
        if team is None:
            raise HTTPException(status_code=404, detail="no such team")
        return team

    async def check_team_role(access: Access, role: str | None) -> None:
        if role is None:
            return
        if role == OWNER:
            raise HTTPException(status_code=422, detail="a team cannot make its members owners")
        await org_access.role_or_422(access.org, role)
        await org_access.check_grant(access, access.org, role)

    @r.get("/orgs/{slug}/teams", tags=TAG, summary="Teams")
    async def teams(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, read_only=True)
        rows = await Team.filter(organization=access.org).order_by("slug")
        return {"data": [team_view(t, await TeamMember.filter(team=t).count()) for t in rows]}

    @r.post("/orgs/{slug}/teams", tags=TAG, request_model=TeamBody, summary="Create a team")
    async def create_team(ctx: HttpContext, slug: str, payload: TeamBody):
        user, access = await member_access(ctx, slug, "org:teams.manage")
        if await Team.filter(organization=access.org, slug=payload.slug).exists():
            raise HTTPException(status_code=409, detail="that team exists")
        await check_team_role(access, payload.role)
        team = await Team.create(
            organization=access.org,
            slug=payload.slug,
            name=payload.name,
            description=payload.description,
            role=payload.role,
        )
        await log(access, user, "team.created", team.slug, role=team.role)
        return created(team_view(team, 0))

    @r.patch(
        "/orgs/{slug}/teams/{team}", tags=TAG, request_model=TeamUpdate, summary="Change a team"
    )
    async def update_team(ctx: HttpContext, slug: str, team: str, payload: TeamUpdate):
        user, access = await member_access(ctx, slug, "org:teams.manage")
        found = await team_or_404(access.org, team)
        given = payload.model_fields_set
        if "role" in given:
            await check_team_role(access, payload.role)
            if found.role and not access.covers(
                await org_access.role_permissions(access.org, found.role)
            ):
                raise HTTPException(
                    status_code=403,
                    detail="the team's role has permissions you do not have yourself",
                )
            found.role = payload.role
        if payload.name is not None:
            found.name = payload.name
        if payload.description is not None:
            found.description = payload.description
        await found.save()
        await log(access, user, "team.updated", found.slug, fields=sorted(given))
        return team_view(found, await TeamMember.filter(team=found).count())

    @r.delete("/orgs/{slug}/teams/{team}", tags=TAG, summary="Delete a team")
    async def delete_team(ctx: HttpContext, slug: str, team: str):
        user, access = await member_access(ctx, slug, "org:teams.manage")
        found = await team_or_404(access.org, team)
        await found.delete()
        await log(access, user, "team.deleted", team)
        return no_content()

    @r.get("/orgs/{slug}/teams/{team}/members", tags=TAG, summary="A team's members")
    async def team_members(ctx: HttpContext, slug: str, team: str):
        _, access = await member_access(ctx, slug, read_only=True)
        found = await team_or_404(access.org, team)
        rows = await TeamMember.filter(team=found).prefetch_related("user")
        return {
            "data": [
                {"user_id": str(t.user.id), "email": t.user.email, "name": t.user.name}
                for t in rows
            ]
        }

    @r.put(
        "/orgs/{slug}/teams/{team}/members/{user_id}",
        tags=TAG,
        summary="Add a member to a team",
    )
    async def add_to_team(ctx: HttpContext, slug: str, team: str, user_id: str):
        user_id = _upper(user_id)
        user, access = await member_access(ctx, slug, "org:teams.manage")
        found = await Team.get_or_none(organization=access.org, slug=team)
        if (
            found is None
            or not await Membership.filter(organization=access.org, user_id=user_id).exists()
        ):
            raise HTTPException(status_code=404, detail="no such team or member")
        if found.role:
            await org_access.check_grant(access, access.org, found.role)
        _, made = await TeamMember.get_or_create(team=found, user_id=user_id)
        if made:
            await log(access, user, "team.member_added", user_id, team=team)
        return {"team": team, "user_id": str(user_id)}

    @r.delete(
        "/orgs/{slug}/teams/{team}/members/{user_id}",
        tags=TAG,
        summary="Remove a member from a team",
    )
    async def remove_from_team(ctx: HttpContext, slug: str, team: str, user_id: str):
        user_id = _upper(user_id)
        user, access = await member_access(ctx, slug, "org:teams.manage")
        removed = await org_access.remove_from_team(access.org, team, user_id)
        if removed:
            await log(access, user, "team.member_removed", user_id, team=team)
        return no_content()

    # ── domains ──────────────────────────────────────────────────────────

    async def domain_or_404(org: Organization, domain: str) -> OrgDomain:
        row = await OrgDomain.get_or_none(organization=org, domain=domain.strip().lower())
        if row is None:
            raise HTTPException(status_code=404, detail="no such domain")
        return row

    async def check_join(access: Access, join: str | None, role: str | None) -> None:
        if join is not None and join not in org_access.JOIN_MODES:
            raise HTTPException(
                status_code=422, detail=f"join is one of {', '.join(org_access.JOIN_MODES)}"
            )
        if role is not None:
            if role == OWNER:
                raise HTTPException(
                    status_code=422, detail="people joining through a domain cannot be owners"
                )
            await org_access.role_or_422(access.org, role)
            await org_access.check_grant(access, access.org, role)

    @r.get("/orgs/{slug}/domains", tags=TAG, summary="Email domains the organization claims")
    async def domains(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, "org:domains.manage", read_only=True)
        rows = await OrgDomain.filter(organization=access.org).order_by("domain")
        return {"data": [org_access.domain_view(row) for row in rows]}

    @r.post(
        "/orgs/{slug}/domains",
        tags=TAG,
        request_model=OrgDomainBody,
        summary="Claim an email domain; verify it with the DNS record returned",
    )
    async def add_domain(ctx: HttpContext, slug: str, payload: OrgDomainBody):
        user, access = await member_access(ctx, slug, "org:domains.manage")
        if not (await settings(ctx, access.org.env))["domains"]:
            raise HTTPException(
                status_code=403, detail="organizations cannot claim domains in this application"
            )
        try:
            domain = org_access.normalise_domain(payload.domain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await check_join(access, payload.join, payload.role)
        if await OrgDomain.filter(organization=access.org, domain=domain).exists():
            raise HTTPException(
                status_code=409, detail="the organization already claims that domain"
            )
        row = await OrgDomain.create(
            env=access.org.env,
            organization=access.org,
            domain=domain,
            token=org_access.new_domain_token(),
            join=payload.join,
            role=payload.role,
        )
        await log(access, user, "domain.added", domain)
        return created(org_access.domain_view(row))

    @r.post(
        "/orgs/{slug}/domains/{domain}/verify",
        tags=TAG,
        summary="Check the domain's DNS record",
    )
    async def verify_domain(ctx: HttpContext, slug: str, domain: str):
        user, access = await member_access(ctx, slug, "org:domains.manage")
        row = await domain_or_404(access.org, domain)
        if row.verified_at is None:
            if not await org_access.verify_domain(row):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "dns_record_missing",
                        "message": "the TXT record was not found yet; DNS changes can take a while to appear",
                        "dns_record": org_access.dns_record(row),
                    },
                )
            await log(access, user, "domain.verified", row.domain)
        return org_access.domain_view(row)

    @r.patch(
        "/orgs/{slug}/domains/{domain}",
        tags=TAG,
        request_model=OrgDomainUpdate,
        summary="Choose who joins through a domain",
    )
    async def update_domain(ctx: HttpContext, slug: str, domain: str, payload: OrgDomainUpdate):
        user, access = await member_access(ctx, slug, "org:domains.manage")
        row = await domain_or_404(access.org, domain)
        await check_join(access, payload.join, payload.role)
        if payload.join is not None:
            row.join = payload.join
        if payload.role is not None:
            row.role = payload.role
        await row.save()
        await log(access, user, "domain.updated", row.domain, join=row.join, role=row.role)
        return org_access.domain_view(row)

    @r.delete("/orgs/{slug}/domains/{domain}", tags=TAG, summary="Stop claiming a domain")
    async def delete_domain(ctx: HttpContext, slug: str, domain: str):
        user, access = await member_access(ctx, slug, "org:domains.manage")
        row = await domain_or_404(access.org, domain)
        await row.delete()
        await log(access, user, "domain.removed", row.domain)
        return no_content()

    # ── security and activity ────────────────────────────────────────────

    @r.patch(
        "/orgs/{slug}/security",
        tags=TAG,
        request_model=SecurityBody,
        summary="Change the organization's security settings",
    )
    async def security(ctx: HttpContext, slug: str, payload: SecurityBody):
        user, principal = await signed_in_user(ctx)
        aal = principal.claims.get("aal")
        if payload.require_mfa and aal != "aal2":
            # Otherwise the person turning it on locks themselves out at once.
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "org_mfa_required",
                    "message": "sign in with a second factor before requiring one",
                },
            )
        access = await org_access.require(user, slug, "org:security.manage", aal=aal)
        org = access.org
        if payload.require_mfa is not None:
            org.require_mfa = payload.require_mfa
        await org.save()
        await log(access, user, "security.updated", org.slug, require_mfa=org.require_mfa)
        return {"require_mfa": org.require_mfa}

    @r.get("/orgs/{slug}/audit", tags=TAG, summary="What has changed in the organization")
    async def audit(ctx: HttpContext, slug: str):
        _, access = await member_access(ctx, slug, "org:audit.read", read_only=True)
        params = ctx.query_params
        return await org_access.audit_page(
            access.org,
            limit=max(1, min(int(params.get("limit", 50)), 200)),
            before=params.get("before"),
            action=params.get("action"),
        )
