"""Administering an environment's identities: Studio, secret keys and other services.

Every route takes the environment from its path and requires a service token
(Studio, or the API). This is the whole of "Studio must
provide complete operational management of Accounts".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from tortoise.expressions import Q
from tortoise.functions import Count

from pawabase_server.core.service import SERVICE_ONLY
from pawabase_server.db.models import (
    AuthUser,
    Identity,
    LoginEvent,
    Membership,
    MfaFactor,
    Organization,
    SessionInfo,
    Team,
)
from pawabase_server.db.models.framework import JWTToken
from pawabase_server.db.models.orgs import ORG_ROLES, Invitation
from pawabase_server.identity import backup as backup
from pawabase_server.identity import invitations as invites
from pawabase_server.identity import mfa, rbac
from pawabase_server.identity.accounts import (
    Accounts,
    create_account,
    get_user,
    set_password,
    user_view,
)
from pawabase_server.identity.environment import load_config
from pawabase_server.identity.sessions import list_sessions, revoke_all, revoke_session


class AdminUserCreate(BaseModel):
    email: str
    password: str | None = None
    username: str | None = None
    name: str = ""
    user_metadata: dict[str, Any] = Field(default_factory=dict)
    app_metadata: dict[str, Any] = Field(default_factory=dict)
    email_verified: bool = True
    roles: list[str] = Field(default_factory=list)


class AdminUserUpdate(BaseModel):
    name: str | None = None
    email_verified: bool | None = None
    disabled: bool | None = None
    password: str | None = None
    user_metadata: dict[str, Any] | None = None
    app_metadata: dict[str, Any] | None = None
    roles: list[str] | None = None
    unlock: bool | None = None


class RoleBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_:-]{0,62}$")
    description: str = ""
    permissions: list[str] = Field(default_factory=list)


class AdminOrgCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = Field(min_length=1, max_length=200)
    owner_email: str | None = None
    metadata: dict = Field(default_factory=dict)


class AdminOrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    metadata: dict | None = None


class AdminMemberAdd(BaseModel):
    email: str
    role: str = "member"


class AdminMemberRole(BaseModel):
    role: str


class AdminInvite(BaseModel):
    email: str
    role: str = "member"
    redirect_to: str | None = None


class AdminResend(BaseModel):
    redirect_to: str | None = None


class GrantBody(BaseModel):
    permissions: list[str]


class RestoreBody(BaseModel):
    identities: dict[str, Any]
    replace: bool = False
    dry_run: bool = False


def register(
    r: Router,
    accounts: Accounts,
    *,
    gate: Any = SERVICE_ONLY,
    prefix: str = "/envs/{env}",
    tag: str = "admin",
    internal: bool = True,
) -> None:
    """The user-administration routes. ``gate`` decides who may call them: other services (``SERVICE_ONLY``, mounted at ``/admin/v1``, never public)
    or an environment's secret key (``MANAGE``, mounted under the management plane); ``internal`` adds the routes meant only for other services."""
    base = prefix
    from pawabase_server.routes.identity.token_profiles import register_admin

    register_admin(r, accounts, gate=gate, prefix=prefix, tag=tag)

    async def user_or_404(env: str, user_id: Any) -> AuthUser:
        user = await get_user(env, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="no such user")
        return user

    # ── users ────────────────────────────────────────────────────────────

    @r.get(f"{base}/users", auth=gate, tags=[tag], summary="Search users")
    async def users(ctx: HttpContext, env: str):
        q = ctx.query_params
        limit = max(1, min(int(q.get("limit", 50)), 200))
        offset = max(0, int(q.get("offset", 0)))
        query = AuthUser.filter(env=env, deleted_at=None)
        if q.get("search"):
            term = q["search"]
            query = query.filter(
                Q(email__icontains=term) | Q(username__icontains=term) | Q(name__icontains=term)
            )
        if q.get("status") == "disabled":
            query = query.filter(disabled_at__not_isnull=True)
        elif q.get("status") == "unverified":
            query = query.filter(email_verified_at=None)
        elif q.get("status") == "locked":
            query = query.filter(locked_until__gt=datetime.now(UTC))
        elif q.get("status") == "mfa":
            query = query.filter(mfa_enabled=True)
        elif q.get("status") == "no_mfa":
            query = query.filter(mfa_enabled=False)
        total = await query.count()
        rows = await query.order_by("-id").offset(offset).limit(limit)
        kinds: dict[str, list[str]] = {}
        for owner, kind in (
            await MfaFactor.filter(user_id__in=[u.id for u in rows])
            .exclude(confirmed_at=None)
            .values_list("user_id", "kind")
        ):
            kinds.setdefault(str(owner), []).append(kind)
        return {
            "data": [
                {**await user_view(u, admin=True), "mfa_factors": kinds.get(str(u.id), [])}
                for u in rows
            ],
            "total": total,
        }

    @r.delete(
        f"{base}",
        auth=gate,
        tags=[tag],
        summary="Permanently purge one environment's identities",
    )
    async def purge_environment(ctx: HttpContext, env: str):
        """Remove all identity data belonging to an environment.

        This endpoint is intentionally service-only: Studio never calls it
        directly; the API's environment-purge worker does after confirmation.
        """
        counts = await backup.purge(env)
        return {"purged": counts}

    @r.post(
        f"{base}/users",
        auth=gate,
        tags=[tag],
        request_model=AdminUserCreate,
        summary="Create a user",
    )
    async def create_user(ctx: HttpContext, env: str, body: AdminUserCreate):
        config = await load_config(accounts, env)
        user = await create_account(
            config,
            email=body.email,
            password=body.password,
            username=body.username,
            name=body.name,
            user_metadata=body.user_metadata,
            app_metadata=body.app_metadata,
            verified=body.email_verified,
            max_users=accounts.max_users(config.env),
            enforce_restrictions=False,
        )
        for role in body.roles:
            await rbac.assign_role(user, role)
        await accounts.emit(
            env,
            "user.created",
            {"user_id": str(user.id), "email": user.email, "method": "admin"},
            actor="admin",
        )
        return created(await user_view(user, admin=True))

    @r.get(f"{base}/users/{{user_id}}", auth=gate, tags=[tag], summary="One user")
    async def get_one(ctx: HttpContext, env: str, user_id: str):
        user = await user_or_404(env, user_id)
        return {**await user_view(user, admin=True), "sessions": await list_sessions(user)}

    @r.patch(
        f"{base}/users/{{user_id}}",
        auth=gate,
        tags=[tag],
        request_model=AdminUserUpdate,
        summary="Update, disable, verify or unlock a user",
    )
    async def update(ctx: HttpContext, env: str, user_id: str, body: AdminUserUpdate):
        user = await user_or_404(env, user_id)
        config = await load_config(accounts, env)
        if body.name is not None:
            user.name = body.name
        if body.email_verified is not None:
            user.email_verified_at = datetime.now(UTC) if body.email_verified else None
        if body.user_metadata is not None:
            user.user_metadata = body.user_metadata
        if body.app_metadata is not None:
            user.app_metadata = body.app_metadata
        if body.password:
            await set_password(config, user, body.password)
        if body.unlock:
            user.failed_logins, user.locked_until = 0, None
        if body.disabled is not None:
            user.disabled_at = datetime.now(UTC) if body.disabled else None
            if body.disabled:
                await revoke_all(user)
        await user.save()
        if body.roles is not None:
            current = set(await rbac.roles_of(user))
            for role in set(body.roles) - current:
                await rbac.assign_role(user, role)
            for role in current - set(body.roles):
                await rbac.revoke_role(user, role)
        if body.disabled is not None:
            await accounts.emit(
                env,
                "user.disabled" if body.disabled else "user.enabled",
                {"user_id": str(user.id)},
                actor="admin",
            )
        return await user_view(user, admin=True)

    @r.delete(f"{base}/users/{{user_id}}", auth=gate, tags=[tag], summary="Delete a user")
    async def delete(ctx: HttpContext, env: str, user_id: str):
        user = await user_or_404(env, user_id)
        await revoke_all(user)
        await Identity.filter(user=user).delete()
        await mfa.disable(user)
        # Soft delete keeps history attributable; the address is released for re-use.
        user.deleted_at = datetime.now(UTC)
        user.email = f"deleted+{user.id}@pawabase.invalid"
        user.username = f"deleted-{user.id}"
        user.is_active = False
        await user.save()
        await accounts.emit(env, "user.deleted", {"user_id": str(user.id)}, actor="admin")
        return no_content()

    @r.post(
        f"{base}/users/{{user_id}}/sessions/revoke",
        auth=gate,
        tags=[tag],
        summary="Sign a user out everywhere",
    )
    async def sign_out(ctx: HttpContext, env: str, user_id: str):
        user = await user_or_404(env, user_id)
        return {"revoked": await revoke_all(user)}

    @r.delete(
        f"{base}/users/{{user_id}}/sessions/{{session_id}}",
        auth=gate,
        tags=[tag],
        summary="End one session",
    )
    async def end_session(ctx: HttpContext, env: str, user_id: str, session_id: str):
        user = await user_or_404(env, user_id)
        if not await revoke_session(user, session_id):
            raise HTTPException(status_code=404, detail="no such session")
        return no_content()

    @r.post(
        f"{base}/users/{{user_id}}/mfa/reset",
        auth=gate,
        tags=[tag],
        summary="Remove a user's second factors",
    )
    async def reset_mfa(ctx: HttpContext, env: str, user_id: str):
        user = await user_or_404(env, user_id)
        await mfa.disable(user)
        await accounts.emit(env, "user.mfa_reset", {"user_id": str(user.id)}, actor="admin")
        return {"mfa_enabled": False}

    @r.get(
        f"{base}/users/{{user_id}}/history",
        auth=gate,
        tags=[tag],
        summary="A user's sign-in history",
    )
    async def user_history(ctx: HttpContext, env: str, user_id: str):
        user = await user_or_404(env, user_id)
        rows = await LoginEvent.filter(env=env, user_id=user.id).order_by("-id").limit(100)
        return {"data": [_event(e) for e in rows]}

    @r.post(
        f"{base}/users/{{user_id}}/permissions",
        auth=gate,
        tags=[tag],
        request_model=GrantBody,
        summary="Grant permissions directly",
    )
    async def grant(ctx: HttpContext, env: str, user_id: str, body: GrantBody):
        user = await user_or_404(env, user_id)
        await rbac.grant(user, *body.permissions)
        return {"permissions": await rbac.permissions_of(user)}

    @r.delete(
        f"{base}/users/{{user_id}}/permissions",
        auth=gate,
        tags=[tag],
        request_model=GrantBody,
        summary="Revoke direct permissions",
    )
    async def revoke_perms(ctx: HttpContext, env: str, user_id: str, body: GrantBody):
        user = await user_or_404(env, user_id)
        await rbac.revoke(user, *body.permissions)
        return {"permissions": await rbac.permissions_of(user)}

    # ── roles and permissions ────────────────────────────────────────────

    @r.get(f"{base}/roles", auth=gate, tags=[tag], summary="Roles with their permissions")
    async def roles(ctx: HttpContext, env: str):
        return {
            "data": await rbac.list_roles(env),
            "permissions": await rbac.list_permissions(env),
        }

    @r.put(
        f"{base}/roles",
        auth=gate,
        tags=[tag],
        request_model=RoleBody,
        summary="Create or replace a role",
    )
    async def put_role(ctx: HttpContext, env: str, body: RoleBody):
        await rbac.define_role(
            env, body.name, description=body.description, permissions=body.permissions
        )
        return next(role for role in await rbac.list_roles(env) if role["name"] == body.name)

    @r.delete(f"{base}/roles/{{name}}", auth=gate, tags=[tag], summary="Delete a role")
    async def delete_role(ctx: HttpContext, env: str, name: str):
        if not await rbac.delete_role(env, name):
            raise HTTPException(status_code=404, detail="no such role")
        return no_content()

    # ── backup and restore ───────────────────────────────────────────────

    @r.get(
        f"{base}/backup",
        auth=gate,
        tags=[tag],
        summary="Every role, user (with password hashes), and organization",
    )
    async def export_backup(ctx: HttpContext, env: str):
        return await backup.export_identities(env)

    @r.post(
        f"{base}/restore",
        auth=gate,
        tags=[tag],
        request_model=RestoreBody,
        summary="Apply the identities of a backup",
    )
    async def restore_backup(ctx: HttpContext, env: str, body: RestoreBody):
        try:
            return await backup.restore(
                env, body.identities, replace=body.replace, dry_run=body.dry_run
            )
        except backup.BackupFormatError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ── organizations ────────────────────────────────────────────────────

    @r.get(f"{base}/orgs", auth=gate, tags=[tag], summary="All organizations")
    async def orgs(ctx: HttpContext, env: str):
        rows = (
            await Organization.filter(env=env)
            .annotate(member_count=Count("memberships"))
            .order_by("slug")
        )
        return {
            "data": [
                {
                    "id": o.id,
                    "slug": o.slug,
                    "name": o.name,
                    "members": o.member_count,
                    "created_at": o.created_at.isoformat() if o.created_at else None,
                }
                for o in rows
            ]
        }

    @r.get(
        f"{base}/orgs/{{slug}}",
        auth=gate,
        tags=[tag],
        summary="One organization with members and teams",
    )
    async def org(ctx: HttpContext, env: str, slug: str):
        found = await Organization.get_or_none(env=env, slug=slug)
        if found is None:
            raise HTTPException(status_code=404, detail="no such organization")
        members = await Membership.filter(organization=found).prefetch_related("user")
        teams = await Team.filter(organization=found)
        return {
            "slug": found.slug,
            "name": found.name,
            "metadata": found.metadata,
            "members": [
                {"user_id": str(m.user.id), "email": m.user.email, "role": m.role} for m in members
            ],
            "teams": [{"slug": t.slug, "name": t.name} for t in teams],
        }

    async def org_or_404(env: str, slug: str) -> Organization:
        found = await Organization.get_or_none(env=env, slug=slug)
        if found is None:
            raise HTTPException(status_code=404, detail="no such organization")
        return found

    def check_org_role(role: str) -> None:
        if role not in ORG_ROLES:
            raise HTTPException(status_code=422, detail=f"role is one of {', '.join(ORG_ROLES)}")

    async def user_by_email(env: str, email: str) -> AuthUser:
        found = await AuthUser.get_or_none(env=env, email=email.strip().lower(), deleted_at=None)
        if found is None:
            raise HTTPException(status_code=404, detail=f"no user with email {email}")
        return found

    async def last_owner(org: Organization, user_id: str) -> bool:
        owners = await Membership.filter(organization=org, role="owner").values_list(
            "user_id", flat=True
        )
        return len(owners) == 1 and str(owners[0]) == str(user_id)

    @r.post(
        f"{base}/orgs",
        auth=gate,
        tags=[tag],
        request_model=AdminOrgCreate,
        summary="Create an organization, optionally with an owner",
    )
    async def create_org(ctx: HttpContext, env: str, body: AdminOrgCreate):
        if await Organization.filter(env=env, slug=body.slug).exists():
            raise HTTPException(status_code=409, detail="that slug is taken")
        owner = await user_by_email(env, body.owner_email) if body.owner_email else None
        org = await Organization.create(
            env=env, slug=body.slug, name=body.name, metadata=body.metadata, created_by=None
        )
        if owner is not None:
            await Membership.create(organization=org, user=owner, role="owner")
        await accounts.emit(
            env,
            "organization.created",
            {"organization": org.slug, "user_id": str(owner.id) if owner else None},
            actor="admin",
        )
        return created({"slug": org.slug, "name": org.name, "id": org.id})

    @r.patch(
        f"{base}/orgs/{{slug}}",
        auth=gate,
        tags=[tag],
        request_model=AdminOrgUpdate,
        summary="Rename an organization or change its metadata",
    )
    async def update_org(ctx: HttpContext, env: str, slug: str, body: AdminOrgUpdate):
        org = await org_or_404(env, slug)
        if body.name is not None:
            org.name = body.name
        if body.metadata is not None:
            org.metadata = body.metadata
        await org.save()
        return {"slug": org.slug, "name": org.name, "metadata": org.metadata}

    @r.delete(
        f"{base}/orgs/{{slug}}",
        auth=gate,
        tags=[tag],
        summary="Delete an organization with its memberships, teams and invitations",
    )
    async def delete_org(ctx: HttpContext, env: str, slug: str):
        org = await org_or_404(env, slug)
        await org.delete()
        await accounts.emit(env, "organization.deleted", {"organization": slug}, actor="admin")
        return no_content()

    @r.post(
        f"{base}/orgs/{{slug}}/members",
        auth=gate,
        tags=[tag],
        request_model=AdminMemberAdd,
        summary="Add an existing user to an organization",
    )
    async def add_member(ctx: HttpContext, env: str, slug: str, body: AdminMemberAdd):
        org = await org_or_404(env, slug)
        check_org_role(body.role)
        user = await user_by_email(env, body.email)
        if await Membership.filter(organization=org, user=user).exists():
            raise HTTPException(status_code=409, detail="already a member")
        await Membership.create(organization=org, user=user, role=body.role)
        return created({"user_id": str(user.id), "email": user.email, "role": body.role})

    @r.patch(
        f"{base}/orgs/{{slug}}/members/{{user_id}}",
        auth=gate,
        tags=[tag],
        request_model=AdminMemberRole,
        summary="Change a member's role",
    )
    async def set_member_role(
        ctx: HttpContext, env: str, slug: str, user_id: str, body: AdminMemberRole
    ):
        org = await org_or_404(env, slug)
        check_org_role(body.role)
        member = await Membership.get_or_none(organization=org, user_id=user_id)
        if member is None:
            raise HTTPException(status_code=404, detail="not a member")
        if member.role == "owner" and body.role != "owner" and await last_owner(org, user_id):
            raise HTTPException(status_code=422, detail="an organization needs at least one owner")
        member.role = body.role
        await member.save()
        return {"user_id": user_id, "role": member.role}

    @r.delete(
        f"{base}/orgs/{{slug}}/members/{{user_id}}",
        auth=gate,
        tags=[tag],
        summary="Remove a member from an organization",
    )
    async def remove_member(ctx: HttpContext, env: str, slug: str, user_id: str):
        org = await org_or_404(env, slug)
        member = await Membership.get_or_none(organization=org, user_id=user_id)
        if member is None:
            raise HTTPException(status_code=404, detail="not a member")
        if member.role == "owner" and await last_owner(org, user_id):
            raise HTTPException(status_code=422, detail="an organization needs at least one owner")
        await member.delete()
        return no_content()

    # ── sessions and invitations, across the environment ─────────────────

    @r.get(
        f"{base}/sessions",
        auth=gate,
        tags=[tag],
        summary="Active sessions of every user in the environment",
    )
    async def all_sessions(ctx: HttpContext, env: str):
        limit = max(1, min(int(ctx.query_params.get("limit", 200)), 500))
        rows = (
            await SessionInfo.filter(env=env, revoked_at=None)
            .order_by("-created_at")
            .limit(limit)
            .prefetch_related("user")
        )
        live = set(
            await JWTToken.filter(
                token_family__in=[row.family for row in rows],
                token_type="refresh",
                revoked=False,
                consumed_at=None,
                expires_at__gt=datetime.now(UTC),
            ).values_list("token_family", flat=True)
        )
        return {
            "data": [
                {
                    "id": row.family,
                    "user_id": str(row.user.id),
                    "email": row.user.email,
                    "method": row.method,
                    "aal": row.aal,
                    "org": row.org,
                    "ip": row.ip,
                    "user_agent": row.user_agent,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "last_refreshed_at": row.last_refreshed_at.isoformat()
                    if row.last_refreshed_at
                    else None,
                }
                for row in rows
                if row.family in live
            ]
        }

    @r.delete(
        f"{base}/sessions/{{family}}",
        auth=gate,
        tags=[tag],
        summary="End one session of any user",
    )
    async def end_any_session(ctx: HttpContext, env: str, family: str):
        row = await SessionInfo.filter(env=env, family=family).prefetch_related("user").first()
        if row is None or not await revoke_session(row.user, family):
            raise HTTPException(status_code=404, detail="no such session")
        return no_content()

    @r.get(
        f"{base}/invitations",
        auth=gate,
        tags=[tag],
        summary="Pending invitations across every organization",
    )
    async def pending_invitations(ctx: HttpContext, env: str):
        rows = (
            await Invitation.filter(
                organization__env=env,
                accepted_at=None,
                revoked_at=None,
                expires_at__gt=datetime.now(UTC),
            )
            .order_by("-id")
            .prefetch_related("organization")
        )
        return {
            "data": [
                {
                    "id": row.id,
                    "email": row.email,
                    "role": row.role,
                    "org": row.organization.slug,
                    "org_name": row.organization.name,
                    "expires_at": row.expires_at.isoformat(),
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]
        }

    @r.post(
        f"{base}/orgs/{{slug}}/invitations",
        auth=gate,
        tags=[tag],
        request_model=AdminInvite,
        summary="Invite someone to an organization by email",
    )
    async def invite_member(ctx: HttpContext, env: str, slug: str, body: AdminInvite):
        org = await org_or_404(env, slug)
        config = await load_config(accounts, env)
        if body.redirect_to and not config.redirect_allowed(body.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        invitation = await invites.invite(
            accounts,
            config,
            org,
            email=body.email,
            role=body.role,
            invited_by=None,
            redirect_to=body.redirect_to,
            actor="admin",
        )
        return created(
            {
                "id": invitation.id,
                "email": invitation.email,
                "role": invitation.role,
                "expires_at": invitation.expires_at.isoformat(),
            }
        )

    @r.post(
        f"{base}/invitations/{{invitation_id}}/resend",
        auth=gate,
        tags=[tag],
        request_model=AdminResend,
        summary="Email a pending invitation again with a fresh link",
    )
    async def resend_invitation(ctx: HttpContext, env: str, invitation_id: str, body: AdminResend):
        row = (
            await Invitation.filter(id=invitation_id, organization__env=env)
            .prefetch_related("organization")
            .first()
        )
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such pending invitation")
        config = await load_config(accounts, env)
        if body.redirect_to and not config.redirect_allowed(body.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        row = await invites.resend(
            accounts, config, row, redirect_to=body.redirect_to, actor="admin"
        )
        return {"id": row.id, "email": row.email, "expires_at": row.expires_at.isoformat()}

    @r.delete(
        f"{base}/invitations/{{invitation_id}}",
        auth=gate,
        tags=[tag],
        summary="Revoke a pending invitation",
    )
    async def revoke_invitation(ctx: HttpContext, env: str, invitation_id: str):
        row = await Invitation.get_or_none(id=invitation_id, organization__env=env)
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such pending invitation")
        row.revoked_at = datetime.now(UTC)
        await row.save(update_fields=["revoked_at"])
        return no_content()

    # ── activity ─────────────────────────────────────────────────────────

    @r.get(f"{base}/events", auth=gate, tags=[tag], summary="Authentication events")
    async def events(ctx: HttpContext, env: str):
        q = ctx.query_params
        query = LoginEvent.filter(env=env)
        if q.get("kind"):
            query = query.filter(kind=q["kind"])
        if q.get("failed") == "true":
            query = query.filter(success=False)
        rows = await query.order_by("-id").limit(min(int(q.get("limit", 100)), 500))
        return {"data": [_event(e) for e in rows]}

    @r.get(f"{base}/stats", auth=gate, tags=[tag], summary="Identity statistics")
    async def stats(ctx: HttpContext, env: str):
        day = datetime.now(UTC) - timedelta(days=1)
        users = AuthUser.filter(env=env, deleted_at=None)
        return {
            "users": await users.count(),
            "verified": await users.filter(email_verified_at__not_isnull=True).count(),
            "mfa": await users.filter(mfa_enabled=True).count(),
            "disabled": await users.filter(disabled_at__not_isnull=True).count(),
            "signups_24h": await users.filter(created_at__gte=day).count(),
            "sign_ins_24h": await LoginEvent.filter(
                env=env, kind="sign_in", success=True, created_at__gte=day
            ).count(),
            "failures_24h": await LoginEvent.filter(
                env=env, success=False, created_at__gte=day
            ).count(),
            "organizations": await Organization.filter(env=env).count(),
            "providers": await Identity.filter(env=env)
            .group_by("provider")
            .annotate(n=Count("id"))
            .values("provider", "n"),
        }

    # ── for other services: the environment comes from the context header ──
    if internal:

        @r.get(
            "/users/{user_id}",
            auth=gate,
            tags=[tag],
            summary="One user of the calling context's environment",
        )
        async def context_user(ctx: HttpContext, user_id: str):
            from pawabase_server.core.context import require_context

            context = require_context(ctx)
            return await user_view(await user_or_404(context.env, user_id), admin=True)


def _event(e: LoginEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "user_id": str(e.user_id) if e.user_id else None,
        "email": e.email,
        "kind": e.kind,
        "method": e.method,
        "success": e.success,
        "reason": e.reason,
        "ip": e.ip,
        "user_agent": e.user_agent,
        "at": e.created_at.isoformat(),
    }
