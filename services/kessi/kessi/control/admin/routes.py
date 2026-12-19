"""Administering an environment's identities: Studio, secret keys and other services.

Every route takes the environment from its path and needs a secret key that reaches it (Studio's, the platform's, or another
service's). This is the whole of Studio's management of people.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from tortoise.expressions import Q
from tortoise.functions import Count

from kessi.access.orgs import invitations as invites
from kessi.access.orgs.models import Invitation, Organization
from kessi.access.rbac import service as rbac
from kessi.container import Kessi, kessi_of
from kessi.control.admin import backup
from kessi.control.gate.context import require_service
from kessi.control.gate.deps import reach
from kessi.identity.accounts.models import Identity, LoginEvent, User
from kessi.identity.accounts.routes import _body_stream
from kessi.identity.accounts.service import (
    create_account,
    get_user,
    set_password,
    user_view,
)
from kessi.identity.avatars import service as avatars
from kessi.identity.privacy import service as privacy
from kessi.identity.privacy.models import PrivacyRequest
from kessi.identity.sessions.models import SessionInfo, SessionToken
from kessi.identity.sessions.service import list_sessions, revoke_all, revoke_session
from kessi.security.captcha import service as captcha
from kessi.security.mfa import service as mfa
from kessi.security.mfa.models import MfaFactor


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


class AdminInvite(BaseModel):
    email: str
    role: str = "member"
    redirect_to: str | None = None


class AdminResend(BaseModel):
    redirect_to: str | None = None


class EraseBody(BaseModel):
    confirm: str = Field(
        min_length=3, description="The user's email address, typed out, to confirm."
    )


class GrantBody(BaseModel):
    permissions: list[str]


class RestoreBody(BaseModel):
    identities: dict[str, Any]
    replace: bool = False
    dry_run: bool = False


def register_admin(r: Router, *, prefix: str = "/envs/{env}", tag: str = "admin", internal: bool = True) -> None:
    """The user-administration routes, for a secret key that reaches the environment: at ``/admin/v1/envs/{env}`` and again at
    ``/platform/v1/envs/{env}/auth``. ``internal`` adds the routes meant only for other services."""
    base = prefix

    async def user_or_404(env: str, user_id: Any) -> User:
        user = await get_user(env, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="no such user")
        return user

    # ── users ────────────────────────────────────────────────────────────

    @r.get(f"{base}/users", tags=[tag], summary="Search users")
    async def users(ctx: HttpContext, env: str):
        await reach(ctx, env)
        q = ctx.query_params
        limit = max(1, min(int(q.get("limit", 50)), 200))
        offset = max(0, int(q.get("offset", 0)))
        query = User.filter(env=env, deleted_at=None)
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
        tags=[tag],
        summary="Permanently purge one environment's identities",
    )
    async def purge_environment(ctx: HttpContext, env: str):
        """Remove all identity data belonging to an environment.

        This endpoint is intentionally service-only: Studio never calls it
        directly; the API's environment-purge worker does after confirmation.
        """
        await reach(ctx, env)
        counts = await backup.purge(env)
        return {"purged": counts}

    @r.post(
        f"{base}/users",
        tags=[tag],
        request_model=AdminUserCreate,
        summary="Create a user",
    )
    async def create_user(ctx: HttpContext, env: str, payload: AdminUserCreate):
        await reach(ctx, env)
        config = await kessi_of(ctx).config(env)
        user = await create_account(
            kessi_of(ctx),
            config,
            email=payload.email,
            password=payload.password,
            username=payload.username,
            name=payload.name,
            user_metadata=payload.user_metadata,
            app_metadata=payload.app_metadata,
            verified=payload.email_verified,
            enforce_restrictions=False,
        )
        for role in payload.roles:
            await rbac.assign_role(user, role)
        await kessi_of(ctx).emit(
            env,
            "user.created",
            {"user_id": str(user.id), "email": user.email, "method": "admin"},
            actor="admin",
        )
        return created(await user_view(user, admin=True))

    @r.get(f"{base}/users/{{user_id}}", tags=[tag], summary="One user")
    async def get_one(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        return {**await user_view(user, admin=True), "sessions": await list_sessions(user)}

    @r.patch(
        f"{base}/users/{{user_id}}",
        tags=[tag],
        request_model=AdminUserUpdate,
        summary="Update, disable, verify or unlock a user",
    )
    async def update(ctx: HttpContext, env: str, user_id: str, payload: AdminUserUpdate):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        config = await kessi_of(ctx).config(env)
        if payload.name is not None:
            user.name = payload.name
        if payload.email_verified is not None:
            user.email_verified_at = datetime.now(UTC) if payload.email_verified else None
        if payload.user_metadata is not None:
            user.user_metadata = payload.user_metadata
        if payload.app_metadata is not None:
            user.app_metadata = payload.app_metadata
        if payload.password:
            await set_password(kessi_of(ctx), config, user, payload.password)
        if payload.unlock:
            user.failed_logins, user.locked_until = 0, None
        if payload.disabled is not None:
            user.disabled_at = datetime.now(UTC) if payload.disabled else None
            if payload.disabled:
                await revoke_all(user)
        await user.save()
        if payload.roles is not None:
            current = set(await rbac.roles_of(user))
            for role in set(payload.roles) - current:
                await rbac.assign_role(user, role)
            for role in current - set(payload.roles):
                await rbac.revoke_role(user, role)
        if payload.disabled is not None:
            await kessi_of(ctx).emit(
                env,
                "user.disabled" if payload.disabled else "user.enabled",
                {"user_id": str(user.id)},
                actor="admin",
            )
        return await user_view(user, admin=True)

    async def set_user_avatar(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        config = await kessi_of(ctx).config(env)
        stream, declared = await _body_stream(ctx)
        try:
            await avatars.store(kessi_of(ctx), config, user, stream, declared)
        except avatars.AvatarError as error:
            raise HTTPException(status_code=error.status, detail=error.message) from error
        return await user_view(user, admin=True)

    r.put(
        f"{base}/users/{{user_id}}/avatar",
        handler=set_user_avatar,
        tags=[tag],
        summary="Upload a user's picture (raw body or multipart 'file')",
    )
    r.post(
        f"{base}/users/{{user_id}}/avatar",
        handler=set_user_avatar,
        tags=[tag],
        exclude_from_schema=True,
    )

    @r.delete(
        f"{base}/users/{{user_id}}/avatar", tags=[tag], summary="Remove a user's picture"
    )
    async def delete_user_avatar(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        await avatars.remove(kessi_of(ctx), await kessi_of(ctx).config(env), user)
        return await user_view(user, admin=True)

    @r.delete(f"{base}/users/{{user_id}}", tags=[tag], summary="Delete a user")
    async def delete(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        if user.avatar_url:
            await avatars.remove(kessi_of(ctx), await kessi_of(ctx).config(env), user)
        await revoke_all(user)
        await Identity.filter(user=user).delete()
        await mfa.disable(user)
        # Soft delete keeps history attributable; the address is released for re-use.
        user.deleted_at = datetime.now(UTC)
        user.email = f"deleted+{user.id}@pawabase.invalid"
        user.username = f"deleted-{user.id}"
        user.is_active = False
        await user.save()
        await kessi_of(ctx).emit(env, "user.deleted", {"user_id": str(user.id)}, actor="admin")
        return no_content()

    @r.post(
        f"{base}/users/{{user_id}}/sessions/revoke",
        tags=[tag],
        summary="Sign a user out everywhere",
    )
    async def sign_out(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        return {"revoked": await revoke_all(user)}

    @r.delete(
        f"{base}/users/{{user_id}}/sessions/{{session_id}}",
        tags=[tag],
        summary="End one session",
    )
    async def end_session(ctx: HttpContext, env: str, user_id: str, session_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        if not await revoke_session(user, session_id):
            raise HTTPException(status_code=404, detail="no such session")
        return no_content()

    @r.post(
        f"{base}/users/{{user_id}}/mfa/reset",
        tags=[tag],
        summary="Remove a user's second factors",
    )
    async def reset_mfa(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        await mfa.disable(user)
        await kessi_of(ctx).emit(env, "user.mfa_reset", {"user_id": str(user.id)}, actor="admin")
        return {"mfa_enabled": False}

    @r.get(
        f"{base}/users/{{user_id}}/history",
        tags=[tag],
        summary="A user's sign-in history",
    )
    async def user_history(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        rows = await LoginEvent.filter(env=env, user_id=user.id).order_by("-id").limit(100)
        return {"data": [_event(e) for e in rows]}

    @r.get(
        f"{base}/users/{{user_id}}/activity",
        tags=[tag],
        summary="What a user did: sign-ins, account changes and requests",
    )
    async def user_activity(ctx: HttpContext, env: str, user_id: str):
        """Per-day counts by kind for the last ``weeks`` weeks (at most a year), and a summary, for the activity grid."""
        user = await user_or_404(env, user_id)
        weeks = _bounded(ctx, "weeks", 53, 1, 53)
        since = (datetime.now(UTC) - timedelta(weeks=weeks)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        events = await _activity_events(kessi_of(ctx), env, user, since=since, limit=_ACTIVITY_SCAN)
        days: dict[str, dict[str, int]] = {}
        hours = [0] * 24
        paths: dict[str, int] = {}
        addresses: set[str] = set()
        by_type = {"signin": 0, "account": 0, "request": 0}
        failed = 0
        for item in events:
            day = days.setdefault(
                item["at"].date().isoformat(),
                {"total": 0, "failed": 0, "signin": 0, "account": 0, "request": 0},
            )
            day["total"] += 1
            day[item["type"]] += 1
            by_type[item["type"]] += 1
            if not item["ok"]:
                day["failed"] += 1
                failed += 1
            hours[item["at"].hour] += 1
            if item["ip"]:
                addresses.add(item["ip"])
            if item["type"] == "request":
                paths[item["route"]] = paths.get(item["route"], 0) + 1
        total = len(events)
        busiest = max(range(24), key=hours.__getitem__) if total else None
        return {
            "since": since.date().isoformat(),
            "weeks": weeks,
            "total": total,
            "by_type": by_type,
            "days": days,
            "summary": {
                "last_seen": events[0]["at"].isoformat() if events else None,
                "active_days": len(days),
                "failed": failed,
                "error_rate": round(100 * failed / total, 1) if total else 0,
                "busiest_hour": busiest,
                "addresses": len(addresses),
                "top_routes": [
                    {"route": route, "count": count}
                    for route, count in sorted(paths.items(), key=lambda kv: -kv[1])[:5]
                ],
            },
        }

    @r.get(
        f"{base}/users/{{user_id}}/timeline",
        tags=[tag],
        summary="A user's activity, newest first",
    )
    async def user_timeline(ctx: HttpContext, env: str, user_id: str):
        """Sign-ins, account changes and requests in one feed. ``type`` is ``signin``, ``account`` or ``request`` (default: all);
        pass ``before`` (the ``next_before`` of the last page) to go further back."""
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        limit = _bounded(ctx, "limit", 50, 1, 200)
        kind = ctx.query_params.get("type") or None
        before = None
        if ctx.query_params.get("before"):
            try:
                before = datetime.fromisoformat(
                    ctx.query_params["before"].replace(" ", "+")
                ).astimezone(UTC)  # a bare "+" in a URL arrives as a space
            except ValueError:
                before = None
        events = await _activity_events(kessi_of(ctx), env, user, before=before, kind=kind, limit=limit)
        page = events[:limit]
        return {
            "data": [
                {
                    key: (value.isoformat() if isinstance(value, datetime) else value)
                    for key, value in item.items()
                    if key != "route"
                }
                for item in page
            ],
            "next_before": page[-1]["at"].isoformat() if len(page) == limit else None,
        }

    # ── privacy requests ─────────────────────────────────────────────────

    @r.get(
        f"{base}/privacy/requests", tags=[tag], summary="Data requests handled so far"
    )
    async def privacy_requests(ctx: HttpContext, env: str):
        await reach(ctx, env)
        limit = _bounded(ctx, "limit", 50, 1, 200)
        rows = await PrivacyRequest.filter(env=env).order_by("-id").limit(limit)
        return {"data": [privacy.request_view(row) for row in rows]}

    @r.post(
        f"{base}/users/{{user_id}}/privacy/export",
        tags=[tag],
        summary="Export everything held about a user",
    )
    async def privacy_export(ctx: HttpContext, env: str, user_id: str):
        """Returns the person's data as JSON and records that the request was handled. The export itself is not stored."""
        user = await user_or_404(env, user_id)
        data = await privacy.export_user(kessi_of(ctx), env, user)
        row = await privacy.record(
            env,
            "export",
            user,
            requested_by="admin",
            result={
                "sign_ins": len(data["sign_in_history"]),
                "requests": data["requests"]["total"],
                "sessions": len(data["sessions"]),
                "linked_accounts": len(data["linked_accounts"]),
            },
        )
        await kessi_of(ctx).emit(
            env,
            "user.data_exported",
            {"user_id": str(user.id), "request_id": row.id},
            actor="admin",
        )
        return {"request": privacy.request_view(row), "data": data}

    @r.post(
        f"{base}/users/{{user_id}}/privacy/erase",
        tags=[tag],
        request_model=EraseBody,
        summary="Erase a user and what could identify them",
    )
    async def privacy_erase(ctx: HttpContext, env: str, user_id: str, payload: EraseBody):
        """Final. ``confirm`` must be the user's email address, so a wrong id cannot erase the wrong person."""
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        if payload.confirm.strip().lower() != (user.email or "").lower():
            raise HTTPException(status_code=400, detail="confirm must be this user's email address")
        email = user.email
        # An uploaded picture is a file in the avatars bucket: delete the file, not only the link.
        if user.avatar_url:
            await avatars.remove(kessi_of(ctx), await kessi_of(ctx).config(env), user)
        removed = await privacy.erase_user(kessi_of(ctx), env, user)
        row = await privacy.record(
            env, "erase", user, requested_by="admin", result=removed, email=email
        )
        await kessi_of(ctx).emit(
            env, "user.erased", {"user_id": str(user.id), "request_id": row.id}, actor="admin"
        )
        return {"request": privacy.request_view(row)}

    @r.post(
        f"{base}/users/{{user_id}}/permissions",
        tags=[tag],
        request_model=GrantBody,
        summary="Grant permissions directly",
    )
    async def grant(ctx: HttpContext, env: str, user_id: str, payload: GrantBody):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        await rbac.grant(user, *payload.permissions)
        return {"permissions": await rbac.permissions_of(user)}

    @r.delete(
        f"{base}/users/{{user_id}}/permissions",
        tags=[tag],
        request_model=GrantBody,
        summary="Revoke direct permissions",
    )
    async def revoke_perms(ctx: HttpContext, env: str, user_id: str, payload: GrantBody):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        await rbac.revoke(user, *payload.permissions)
        return {"permissions": await rbac.permissions_of(user)}

    # ── roles and permissions ────────────────────────────────────────────

    @r.get(f"{base}/roles", tags=[tag], summary="Roles with their permissions")
    async def roles(ctx: HttpContext, env: str):
        await reach(ctx, env)
        return {
            "data": await rbac.list_roles(env),
            "permissions": await rbac.list_permissions(env),
        }

    @r.put(
        f"{base}/roles",
        tags=[tag],
        request_model=RoleBody,
        summary="Create or replace a role",
    )
    async def put_role(ctx: HttpContext, env: str, payload: RoleBody):
        await reach(ctx, env)
        await rbac.define_role(
            env, payload.name, description=payload.description, permissions=payload.permissions
        )
        return next(role for role in await rbac.list_roles(env) if role["name"] == payload.name)

    @r.delete(f"{base}/roles/{{name}}", tags=[tag], summary="Delete a role")
    async def delete_role(ctx: HttpContext, env: str, name: str):
        await reach(ctx, env)
        if not await rbac.delete_role(env, name):
            raise HTTPException(status_code=404, detail="no such role")
        return no_content()

    # ── backup and restore ───────────────────────────────────────────────

    @r.get(
        f"{base}/backup",
        tags=[tag],
        summary="Every role, user (with password hashes), and organization",
    )
    async def export_backup(ctx: HttpContext, env: str):
        await reach(ctx, env)
        return await backup.export_identities(env)

    @r.post(
        f"{base}/restore",
        tags=[tag],
        request_model=RestoreBody,
        summary="Apply the identities of a backup",
    )
    async def restore_backup(ctx: HttpContext, env: str, payload: RestoreBody):
        await reach(ctx, env)
        try:
            return await backup.restore(
                env, payload.identities, replace=payload.replace, dry_run=payload.dry_run
            )
        except backup.BackupFormatError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ── sessions and invitations, across the environment ─────────────────

    @r.get(
        f"{base}/sessions",
        tags=[tag],
        summary="Active sessions of every user in the environment",
    )
    async def all_sessions(ctx: HttpContext, env: str):
        await reach(ctx, env)
        limit = max(1, min(int(ctx.query_params.get("limit", 200)), 500))
        rows = (
            await SessionInfo.filter(env=env, revoked_at=None)
            .order_by("-created_at")
            .limit(limit)
            .prefetch_related("user")
        )
        live = set(
            await SessionToken.filter(
                family__in=[row.family for row in rows],
                kind="refresh",
                revoked=False,
                consumed_at=None,
                expires_at__gt=datetime.now(UTC),
            ).values_list("family", flat=True)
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
        tags=[tag],
        summary="End one session of any user",
    )
    async def end_any_session(ctx: HttpContext, env: str, family: str):
        await reach(ctx, env)
        row = await SessionInfo.filter(env=env, family=family).prefetch_related("user").first()
        if row is None or not await revoke_session(row.user, family):
            raise HTTPException(status_code=404, detail="no such session")
        return no_content()

    @r.get(
        f"{base}/invitations",
        tags=[tag],
        summary="Pending invitations across every organization",
    )
    async def pending_invitations(ctx: HttpContext, env: str):
        await reach(ctx, env)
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
        tags=[tag],
        request_model=AdminInvite,
        summary="Invite someone to an organization by email",
    )
    async def invite_member(ctx: HttpContext, env: str, slug: str, payload: AdminInvite):
        await reach(ctx, env)
        org = await Organization.get_or_none(env=env, slug=slug)
        if org is None:
            raise HTTPException(status_code=404, detail="no such organization")
        config = await kessi_of(ctx).config(env)
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        invitation = await invites.invite(
            kessi_of(ctx),
            config,
            org,
            email=payload.email,
            role=payload.role,
            invited_by=None,
            redirect_to=payload.redirect_to,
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
        tags=[tag],
        request_model=AdminResend,
        summary="Email a pending invitation again with a fresh link",
    )
    async def resend_invitation(ctx: HttpContext, env: str, invitation_id: str, payload: AdminResend):
        await reach(ctx, env)
        row = (
            await Invitation.filter(id=invitation_id, organization__env=env)
            .prefetch_related("organization")
            .first()
        )
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such pending invitation")
        config = await kessi_of(ctx).config(env)
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        row = await invites.resend(
            kessi_of(ctx), config, row, redirect_to=payload.redirect_to, actor="admin"
        )
        return {"id": row.id, "email": row.email, "expires_at": row.expires_at.isoformat()}

    @r.delete(
        f"{base}/invitations/{{invitation_id}}",
        tags=[tag],
        summary="Revoke a pending invitation",
    )
    async def revoke_invitation(ctx: HttpContext, env: str, invitation_id: str):
        await reach(ctx, env)
        row = await Invitation.get_or_none(id=invitation_id, organization__env=env)
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such pending invitation")
        row.revoked_at = datetime.now(UTC)
        await row.save(update_fields=["revoked_at"])
        return no_content()

    # ── activity ─────────────────────────────────────────────────────────

    @r.get(f"{base}/events", tags=[tag], summary="Authentication events")
    async def events(ctx: HttpContext, env: str):
        await reach(ctx, env)
        q = ctx.query_params
        query = LoginEvent.filter(env=env)
        if q.get("kind"):
            query = query.filter(kind=q["kind"])
        if q.get("failed") == "true":
            query = query.filter(success=False)
        rows = await query.order_by("-id").limit(min(int(q.get("limit", 100)), 500))
        return {"data": [_event(e) for e in rows]}

    @r.get(f"{base}/stats", tags=[tag], summary="Identity statistics")
    async def stats(ctx: HttpContext, env: str):
        await reach(ctx, env)
        day = datetime.now(UTC) - timedelta(days=1)
        users = User.filter(env=env, deleted_at=None)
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

    # ── bot protection ───────────────────────────────────────────────────

    @r.get(f"{base}/captcha", tags=[tag], summary="What bot protection has been doing")
    async def captcha_overview(ctx: HttpContext, env: str):
        """The settings in force (never the secret key), hourly counts of checks asked, passed, failed and blocked, the provider's
        health, the addresses blocked right now, and the latest refusals."""
        await reach(ctx, env)
        config = await kessi_of(ctx).config(env)
        conf = captcha.resolved(config.captcha)
        store = captcha.store_of(kessi_of(ctx))
        hours = max(1, min(int(ctx.query_params.get("hours", 24)), 168))
        recent = await LoginEvent.filter(env=env, kind="captcha").order_by("-id").limit(50)
        return {
            "settings": {
                **{key: value for key, value in conf.items() if key != "secret_key"},
                "secret_key_set": bool(conf["secret_key"]),
            },
            "actions": {action: captcha.action_mode(conf, action) for action in captcha.ACTIONS},
            "health": {
                "provider": conf["provider"],
                "reachable": not await captcha.provider_down(store, env),
                "keys_rejected": await store.read(f"{env}:misconfigured") is not None,
                "counting": "shared" if kessi_of(ctx).settings.redis_url else "this process",
            },
            "stats": await captcha.statistics(store, env, hours),
            "blocked": await captcha.blocked_addresses(store, env),
            "recent": [_event(e) for e in recent],
        }

    @r.get(f"{base}/captcha/keys", tags=[tag], summary="Check the captcha keys")
    async def captcha_test(ctx: HttpContext, env: str):
        """Ask the provider whether it accepts the stored secret key."""
        config = await kessi_of(ctx).config(env)
        result = await captcha.test_keys(captcha.resolved(config.captcha))
        if result["ok"]:
            await captcha.store_of(kessi_of(ctx)).drop(f"{env}:misconfigured")
        return result

    @r.delete(
        f"{base}/captcha/blocks/{{address:path}}",
        tags=[tag],
        summary="Unblock an address",
    )
    async def captcha_unblock(ctx: HttpContext, env: str, address: str):
        """Lift a block early and forget what the address did."""
        await reach(ctx, env)
        await captcha.unblock(captcha.store_of(kessi_of(ctx)), env, address)
        return no_content()

    # ── for other services: the environment comes from the context header ──
    if internal:

        @r.get(
            "/users/{user_id}",
            tags=[tag],
            summary="One user of the calling context's environment",
        )
        async def context_user(ctx: HttpContext, user_id: str):
            context = require_service(ctx)
            return await user_view(await user_or_404(context.env, user_id), admin=True)


# ── user activity ────────────────────────────────────────────────────────

#: Every kind the identity log writes, grouped for the activity view. Token refreshes are housekeeping, not something a person did.
_SIGN_IN_KINDS = {"sign_in", "sign_out", "locked", "mfa_challenge", "mfa_verify", "login", "logout"}
_QUIET_KINDS = {"refresh"}
_ACTIVITY_SCAN = 20000
_TITLES = {
    "sign_in": "Signed in",
    "sign_out": "Signed out",
    "locked": "Account locked",
    "mfa_challenge": "Second factor asked",
    "mfa_verify": "Second factor checked",
    "mfa_enrolled": "Set up a second factor",
    "passkey_added": "Added a passkey",
    "passkey_removed": "Removed a passkey",
    "password_changed": "Changed their password",
    "password_reset": "Reset their password",
    "recovery_requested": "Asked to recover the account",
    "recovery": "Recovered the account",
    "profile_updated": "Edited their profile",
}


def _bounded(ctx: HttpContext, name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(int(ctx.query_params.get(name, default)), high))
    except ValueError:
        return default


def _identity_item(event: LoginEvent) -> dict[str, Any]:
    kind = event.kind
    title = _TITLES.get(kind) or kind.replace("_", " ").capitalize()
    detail = (
        event.reason
        if event.reason
        else (f"with {event.method}" if kind == "sign_in" and event.method else None)
    )
    if not event.success:
        title = f"Failed: {title.lower()}"
    return {
        "type": "signin" if kind in _SIGN_IN_KINDS else "account",
        "kind": kind,
        "title": title,
        "detail": detail,
        "ok": bool(event.success),
        "at": event.created_at.astimezone(UTC),
        "ip": event.ip,
        "agent": event.user_agent,
        "id": f"login:{event.id}",
        "route": kind,
    }


def _request_item(row: dict[str, Any]) -> dict[str, Any] | None:
    try:
        moment = datetime.fromisoformat(str(row.get("started_at"))).astimezone(UTC)
    except ValueError:
        return None
    status = int(row.get("status") or 0)
    return {
        "type": "request",
        "kind": row.get("method"),
        "title": f"{row.get('method')} {row.get('path')}",
        "detail": f"{status} · {round(float(row.get('duration_ms') or 0))} ms",
        "ok": status < 400,
        "at": moment,
        "ip": row.get("ip"),
        "agent": row.get("user_agent"),
        "id": f"request:{row.get('id')}",
        "route": f"{row.get('method')} {row.get('route') or row.get('path')}",
    }


async def _activity_events(
    k: Kessi,
    env: str,
    user: User,
    *,
    since: datetime | None = None,
    before: datetime | None = None,
    kind: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """What a user did, newest first: identity events (sign-ins, account changes) and the requests they made with their token."""
    items: list[dict[str, Any]] = []
    if kind in (None, "signin", "account"):
        query = LoginEvent.filter(env=env, user_id=user.id).exclude(kind__in=_QUIET_KINDS)
        if since:
            query = query.filter(created_at__gte=since)
        if before:
            query = query.filter(created_at__lt=before)
        for event in await query.order_by("-id").limit(limit):
            item = _identity_item(event)
            if kind in (None, item["type"]):
                items.append(item)
    if kind in (None, "request"):
        logged = await k.nesto.requests(
            env, str(user.id), limit=limit, since=since.isoformat() if since else None, before=before.isoformat() if before else None
        )
        for row in logged.get("data") or []:
            item = _request_item(row)
            if item:
                items.append(item)
    items.sort(key=lambda item: item["at"], reverse=True)
    return items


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
