"""Issuing, refreshing and revoking sessions.

Sillo does the token lifecycle. ``JWTUserMixin.issue_token_pair`` creates a
token family with tracked access and refresh JTIs, and ``refresh_token_pair``
rotates it, detecting reuse and revoking the whole family when a consumed
refresh token comes back. Pawabase adds what Sillo's tokens do not carry: the
environment, roles, permissions and assurance level, in an access
token re-minted under the tracked JTI and signed with the environment's key.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sillo.exceptions import HTTPException

from pawabase_server.core.ids import is_ulid
from pawabase_server.core.tokens import issue_user_token, peek_claims
from pawabase_server.db.models import (
    AuthUser,
    JWTToken,
    LoginEvent,
    Organization,
    SessionInfo,
)
from pawabase_server.identity import devices, links, mfa, org_access, rbac, signup_form, sso
from pawabase_server.identity.accounts import Accounts, user_view
from pawabase_server.identity.clientinfo import client_info
from pawabase_server.identity.environment import AuthConfig
from pawabase_server.projects import quotas


async def log_event(
    env: str,
    kind: str,
    *,
    user: AuthUser | None = None,
    email: str | None = None,
    method: str = "password",
    success: bool = True,
    reason: str | None = None,
    ctx: Any = None,
) -> None:
    ip, agent = client_info(ctx) if ctx is not None else (None, None)
    await LoginEvent.create(
        env=env,
        user_id=user.id if user else None,
        email=email or (user.email if user else None),
        kind=kind,
        method=method,
        success=success,
        reason=reason,
        ip=ip,
        user_agent=agent,
    )


#: ``refresh_session(org=KEEP)`` keeps the session's organization.
KEEP: Any = object()


async def membership_role(config: AuthConfig, user: AuthUser, slug: str | None) -> str | None:
    """The user's role in organization *slug* of this environment, or None (not a member, or the organization is suspended)."""
    access = await org_access.access_in(config.env, user, slug)
    return access.role if access else None


async def require_membership(
    config: AuthConfig, user: AuthUser, slug: str | None, *, aal: str | None = None
) -> str | None:
    """Validate a requested organization: the slug, or 403 if the user isn't a member, it is suspended, or it requires a second
    factor the session (at *aal*) lacks."""
    if not slug:
        return None
    org = await Organization.get_or_none(env=config.env, slug=slug)
    if org is not None and org.suspended_at is not None:
        raise HTTPException(status_code=403, detail="that organization is suspended")
    if await membership_role(config, user, slug) is None:
        raise HTTPException(status_code=403, detail="you are not a member of that organization")
    if aal is not None and org is not None and org.require_mfa and aal != "aal2":
        raise HTTPException(
            status_code=403,
            detail={
                "code": "org_mfa_required",
                "message": "this organization requires signing in with a second factor",
                "organization": slug,
            },
        )
    return slug


def _claims(config: AuthConfig, user: AuthUser) -> dict[str, Any] | None:
    """The profile attributes that ride in the access token: all of them, or only those the directory lists."""
    metadata = user.user_metadata or {}
    if config.policy("claims")["mode"] == "listed":
        listed = set(signup_form.resolved(config.signup_form)["claims"])
        metadata = {k: v for k, v in metadata.items() if k in listed}
    return metadata or None


async def _access_token(
    accounts: Accounts,
    config: AuthConfig,
    user: AuthUser,
    *,
    jti: str,
    family: str,
    aal: str,
    access: org_access.Access | None = None,
) -> str:
    org_claims = access.claims() if access else {}
    return issue_user_token(
        accounts.settings.jwt_master_secret,
        env=config.env,
        user_id=str(user.id),
        jti=jti,
        session_id=family,
        ttl=config.access_ttl,
        email=user.email,
        roles=await rbac.roles_of(user),
        permissions=await rbac.permissions_of(user),
        org=org_claims.get("org"),
        org_role=org_claims.get("org_role"),
        org_id=org_claims.get("org_id"),
        org_permissions=org_claims.get("org_permissions"),
        org_teams=org_claims.get("org_teams"),
        org_app=org_claims.get("org_app"),
        aal=aal,
        extra=_claims(config, user),
        app=user.app_metadata or None,
    )


async def _response(
    accounts: Accounts,
    config: AuthConfig,
    user: AuthUser,
    pair: dict[str, Any],
    aal: str,
    org: str | None = None,
) -> dict[str, Any]:
    claims = peek_claims(pair["access_token"]) or {}
    # Role, permissions and teams are read at issue time, so a change applies on the next refresh. An organization the
    # session can no longer be in (left, suspended, or now requiring a second factor this session lacks) is dropped.
    access = await org_access.access_in(config.env, user, org)
    if access is not None and access.org.require_mfa and aal != "aal2":
        access = None
    org = access.org.slug if access else None
    org_role = access.role if access else None
    token = await _access_token(
        accounts,
        config,
        user,
        jti=claims.get("jti", ""),
        family=pair["token_family"],
        aal=aal,
        access=access,
    )
    return {
        "access_token": token,
        "refresh_token": pair["refresh_token"],
        "token_type": "bearer",
        "expires_in": config.access_ttl,
        "expires_at": int(datetime.now(UTC).timestamp()) + config.access_ttl,
        "session_id": pair["token_family"],
        "org": org,
        "org_role": org_role,
        "org_permissions": access.permissions if access else [],
        "user": await user_view(user),
    }


async def start_session(
    accounts: Accounts,
    config: AuthConfig,
    user: AuthUser,
    *,
    method: str,
    ctx: Any = None,
    aal: str = "aal1",
    org: str | None = None,
    device_key: str | None = None,
) -> dict[str, Any]:
    # An organization that requires its company login accepts no other way in for its people.
    await sso.refuse_unless_sso(config.env, user.email, method)
    org = await require_membership(config, user, org, aal=aal)
    if aal == "aal1" and await mfa.setup_required(config, user):
        token = await links.issue(
            accounts, config, "mfa_setup", user=user, data={"method": method, "org": org}
        )
        raise HTTPException(
            status_code=403,
            detail={
                "code": "mfa_setup_required",
                "message": "set up a second factor to finish signing in",
                "mfa_token": token,
                "methods": mfa.methods_offered(config),
            },
        )
    # A user's first sign-in of the month counts against the plan's monthly active users.
    await quotas.check_monthly_user(config, user)
    pair = await user.issue_token_pair(
        secret=accounts.refresh_secret(config.env),
        access_expires=timedelta(seconds=config.access_ttl),
        refresh_expires=timedelta(seconds=config.refresh_ttl),
    )
    ip, agent = client_info(ctx) if ctx is not None else (None, None)
    await SessionInfo.create(
        family=pair["token_family"],
        user=user,
        env=config.env,
        method=method,
        aal=aal,
        org=org,
        ip=ip,
        user_agent=agent,
    )
    plan_sessions = quotas.allowance(config.project_limits, "max_auth_sessions_per_user")
    most = (
        min(n for n in (config.max_sessions, plan_sessions) if n > 0)
        if (config.max_sessions > 0 or plan_sessions > 0)
        else 0
    )
    if most > 0:
        # Over the limit (the environment's, or the project plan's when smaller), the oldest sessions end so the new one can start.
        active = await SessionInfo.filter(user=user, revoked_at=None).order_by("created_at")
        for old in active[: max(0, len(active) - most)]:
            await revoke_session(user, old.family)
    from pawabase_server.identity.accounts import record_success

    await record_success(user, ip)
    # People whose confirmed address is at a domain an organization verified (and set to "join") are added at sign-in.
    for slug in await org_access.auto_join(user):
        await accounts.emit(
            config.env,
            "organization.member_joined",
            {"organization": slug, "user_id": str(user.id), "via": "domain"},
            actor=str(user.id),
        )
    await log_event(config.env, "sign_in", user=user, method=method, ctx=ctx)
    await accounts.emit(
        config.env,
        "user.signed_in",
        {"user_id": str(user.id), "method": method},
        actor=str(user.id),
    )
    device, is_new = await devices.record(accounts, config, user, ctx, key=device_key)
    response = await _response(accounts, config, user, pair, aal, org)
    if device is not None:
        response["device"] = {"id": str(device.id), "new": is_new and device.sign_ins == 1}
    return response


async def refresh_session(
    accounts: Accounts,
    config: AuthConfig,
    refresh_token: str,
    *,
    ctx: Any = None,
    org: Any = KEEP,
) -> dict[str, Any]:
    """Rotate a refresh token. ``org`` switches the session's organization
    (``None`` or ``""`` leaves every organization); omitted, it's kept."""
    claims = peek_claims(refresh_token) or {}
    user = (
        await AuthUser.filter(
            id=str(claims["sub"]).upper(),
            env=config.env,
            deleted_at=None,
        ).first()
        if is_ulid(claims.get("sub"))
        else None
    )
    if user is None or user.is_disabled:
        raise HTTPException(status_code=401, detail="invalid refresh token")
    try:
        pair = await user.refresh_token_pair(
            refresh_token,
            accounts.refresh_secret(config.env),
            access_expires=timedelta(seconds=config.access_ttl),
            refresh_expires=timedelta(seconds=config.refresh_ttl),
        )
    except ValueError as exc:
        await log_event(
            config.env,
            "refresh",
            user=user,
            method="refresh_token",
            success=False,
            reason=str(exc),
            ctx=ctx,
        )
        if "theft" in str(exc):
            row = await JWTToken.filter(token_jti=claims.get("jti") or "").first()
            if row is not None:
                await SessionInfo.filter(family=row.token_family).update(
                    revoked_at=datetime.now(UTC)
                )
            await accounts.emit(
                config.env,
                "session.reuse_detected",
                {"user_id": str(user.id)},
                actor=str(user.id),
            )
        raise HTTPException(status_code=401, detail="invalid refresh token") from exc
    info = await SessionInfo.get_or_none(family=pair["token_family"])
    aal = info.aal if info else "aal1"
    active = info.org if info else None
    if org is not KEEP:
        active = await require_membership(config, user, org or None, aal=aal)
    if info is not None:
        if info.revoked_at is not None:
            raise HTTPException(status_code=401, detail="the session was revoked")
        info.last_refreshed_at = datetime.now(UTC)
        info.org = active
        await info.save(update_fields=["last_refreshed_at", "org"])
    return await _response(accounts, config, user, pair, aal, active)


async def revoke_session(user: AuthUser, family: str) -> bool:
    # Only the user's own family: a session id from someone else's account must not end their session.
    if not await JWTToken.filter(token_family=family, user_id=str(user.id)).exists():
        return False
    revoked = await JWTToken.revoke_family(family)
    updated = await SessionInfo.filter(user=user, family=family, revoked_at=None).update(
        revoked_at=datetime.now(UTC)
    )
    return bool(revoked or updated)


async def revoke_all(user: AuthUser) -> int:
    count = await user.revoke_all_tokens()
    await SessionInfo.filter(user=user, revoked_at=None).update(revoked_at=datetime.now(UTC))
    return count


async def list_sessions(user: AuthUser, *, current: str | None = None) -> list[dict[str, Any]]:
    active_families = set(
        await JWTToken.filter(
            user_id=user.id,
            token_type="refresh",
            revoked=False,
            consumed_at=None,
            expires_at__gt=datetime.now(UTC),
        ).values_list("token_family", flat=True)
    )
    result = []
    for info in await SessionInfo.filter(user=user, revoked_at=None).order_by("-created_at"):
        if info.family not in active_families:
            continue
        result.append(
            {
                "id": info.family,
                "method": info.method,
                "aal": info.aal,
                "ip": info.ip,
                "user_agent": info.user_agent,
                "created_at": info.created_at.isoformat() if info.created_at else None,
                "last_refreshed_at": info.last_refreshed_at.isoformat()
                if info.last_refreshed_at
                else None,
                "current": info.family == current,
            }
        )
    return result


async def elevate(accounts: Accounts, config: AuthConfig, user: AuthUser, family: str) -> None:
    """Mark a session as having passed MFA (``aal2``)."""
    await SessionInfo.filter(family=family, user=user).update(aal="aal2")
