"""Starting, refreshing and ending sessions.

A sign-in (by any method) ends in :func:`start_session`: the company-login and second-factor rules are applied, the monthly-user
allowance is counted, a token family is started, old sessions over the limit end, the device is recorded, and the answer carries the
access token with the person's roles, permissions and organization.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gatekit.ship import action
from sillo.exceptions import HTTPException

from idhub.access.orgs import access as org_access
from idhub.access.orgs.models import Organization
from idhub.access.rbac import service as rbac
from idhub.container import Idhub
from idhub.control.settings.config import AuthConfig
from idhub.federation.sso import service as sso
from idhub.identity.accounts import quotas, signup_form
from idhub.identity.accounts.models import LoginEvent, User
from idhub.identity.accounts.service import record_success, user_view
from idhub.identity.devices import service as devices
from idhub.identity.links import service as links
from idhub.identity.sessions import tokens
from idhub.identity.sessions.models import SessionInfo, SessionToken
from idhub.platform.clientinfo import client_info
from idhub.platform.ids import is_ulid, utcnow
from idhub.security.mfa import service as mfa

#: ``refresh_session(org=KEEP)`` keeps the session's organization.
KEEP: Any = object()


async def log_event(
    kind: str,
    *,
    user: User | None = None,
    email: str | None = None,
    method: str = "password",
    success: bool = True,
    reason: str | None = None,
    ctx: Any = None) -> None:
    ip, agent = client_info(ctx)
    # also a line in the project's logs, by the person it happened to (nobody yet when a sign-in failed for an unknown address)
    action(f"auth.{kind}", reason or kind.replace("_", " "), user_id=str(user.id) if user else None, level="info" if success else "warning", method=method, success=success, email=email or (user.email if user else None), ip=ip)
    await LoginEvent.create(
        user_id=user.id if user else None,
        email=email or (user.email if user else None),
        kind=kind,
        method=method,
        success=success,
        reason=reason,
        ip=ip,
        user_agent=agent)


async def membership_role(config: AuthConfig, user: User, slug: str | None) -> str | None:
    access = await org_access.access_in(user, slug)
    return access.role if access else None


async def require_membership(config: AuthConfig, user: User, slug: str | None, *, aal: str | None = None) -> str | None:
    """The requested organization's slug, or 403 when the person is not a member, it is suspended, or it needs a second factor."""
    if not slug:
        return None
    org = await Organization.get_or_none(slug=slug)
    if org is not None and org.suspended_at is not None:
        raise HTTPException(status_code=403, detail="that organization is suspended")
    if await membership_role(config, user, slug) is None:
        raise HTTPException(status_code=403, detail="you are not a member of that organization")
    if aal is not None and org is not None and org.require_mfa and aal != "aal2":
        raise HTTPException(
            status_code=403,
            detail={"code": "org_mfa_required", "message": "this organization requires signing in with a second factor", "organization": slug})
    return slug


def profile_claims(config: AuthConfig, user: User) -> dict[str, Any] | None:
    """The profile attributes that ride in the access token: all of them, or only those the directory lists."""
    metadata = user.user_metadata or {}
    if config.policy("claims")["mode"] == "listed":
        listed = set(signup_form.resolved(config.signup_form)["claims"])
        metadata = {k: v for k, v in metadata.items() if k in listed}
    return metadata or None


async def user_claims(config: AuthConfig, user: User, *, aal: str, access: org_access.Access | None) -> dict[str, Any]:
    org = access.claims() if access else {}
    claims: dict[str, Any] = {
        "aal": aal,
        "email": user.email,
        "roles": await rbac.roles_of(user),
        "perms": await rbac.permissions_of(user),
        "org": org.get("org"),
        "org_role": org.get("org_role"),
        "meta": profile_claims(config, user),
        "app": user.app_metadata or None,
    }
    if org.get("org"):
        claims.update(
            {"org_id": org.get("org_id"), "org_perms": org.get("org_permissions") or [], "org_teams": org.get("org_teams") or [], "org_app": org.get("org_app")}
        )
    return claims


async def _response(k: Idhub, config: AuthConfig, user: User, pair: dict[str, str], aal: str, org: str | None = None) -> dict[str, Any]:
    # Role, permissions and teams are read at issue time, so a change applies on the next refresh. An organization the session can no
    # longer be in (left, suspended, or now requiring a second factor this session lacks) is dropped.
    access = await org_access.access_in(user, org)
    if access is not None and access.org.require_mfa and aal != "aal2":
        access = None
    token = await tokens.access_token(
        k,
        subject=str(user.id),
        jti=pair["access_jti"],
        family=pair["family"],
        ttl=config.access_ttl,
        claims=await user_claims(config, user, aal=aal, access=access))
    return {
        "access_token": token,
        "refresh_token": pair["refresh_token"],
        "token_type": "bearer",
        "expires_in": config.access_ttl,
        "expires_at": int(datetime.now(UTC).timestamp()) + config.access_ttl,
        "session_id": pair["family"],
        "org": access.org.slug if access else None,
        "org_role": access.role if access else None,
        "org_permissions": access.permissions if access else [],
        "user": await user_view(user),
    }


async def start_session(
    k: Idhub,
    config: AuthConfig,
    user: User,
    *,
    method: str,
    ctx: Any = None,
    aal: str = "aal1",
    org: str | None = None,
    device_key: str | None = None) -> dict[str, Any]:
    # An organization that requires its company login accepts no other way in for its people.
    await sso.refuse_unless_sso(user.email, method)
    org = await require_membership(config, user, org, aal=aal)
    if aal == "aal1" and await mfa.setup_required(config, user):
        token = await links.issue(k, config, "mfa_setup", user=user, data={"method": method, "org": org})
        raise HTTPException(
            status_code=403,
            detail={
                "code": "mfa_setup_required",
                "message": "set up a second factor to finish signing in",
                "mfa_token": token,
                "methods": mfa.methods_offered(config),
            })
    await quotas.check_monthly_user(config, user)
    pair = await tokens.issue_pair(k, user_id=str(user.id), access_ttl=config.access_ttl, refresh_ttl=config.refresh_ttl)
    ip, agent = client_info(ctx)
    await SessionInfo.create(family=pair["family"], user=user, method=method, aal=aal, org=org, ip=ip, user_agent=agent)
    plan_sessions = config.allowance("max_auth_sessions_per_user")
    limits = [n for n in (config.max_sessions, plan_sessions) if n > 0]
    if limits:
        # Over the limit (the environment's, or the plan's when smaller), the oldest sessions end so the new one can start.
        active = await SessionInfo.filter(user=user, revoked_at=None).order_by("created_at")
        for old in active[: max(0, len(active) - min(limits))]:
            await revoke_session(user, old.family)
    await record_success(user, ip)
    # People whose confirmed address is at a domain an organization verified (and set to "join") are added at sign-in.
    for slug in await org_access.auto_join(user):
        await k.emit("organization.member_joined", {"organization": slug, "user_id": str(user.id), "via": "domain"}, actor=str(user.id))
    await log_event("sign_in", user=user, method=method, ctx=ctx)
    await k.emit("user.signed_in", {"user_id": str(user.id), "method": method}, actor=str(user.id))
    device, is_new = await devices.record(k, config, user, ctx, key=device_key)
    response = await _response(k, config, user, pair, aal, org)
    if device is not None:
        response["device"] = {"id": str(device.id), "new": is_new and device.sign_ins == 1}
    return response


async def refresh_session(k: Idhub, config: AuthConfig, refresh_token: str, *, ctx: Any = None, org: Any = KEEP) -> dict[str, Any]:
    """Rotate a refresh token. ``org`` switches the session's organization (``None`` or ``""`` leaves every one); omitted, it's kept."""
    claims = k.signer.peek(refresh_token)
    subject = claims.get("sub")
    user = await User.filter(id=str(subject).upper(), deleted_at=None).first() if is_ulid(subject) else None
    if user is None or user.is_disabled:
        raise HTTPException(status_code=401, detail="invalid refresh token")
    try:
        pair = await tokens.rotate(k, user_id=str(user.id), token=refresh_token, access_ttl=config.access_ttl, refresh_ttl=config.refresh_ttl)
    except tokens.RefreshRefused as exc:
        await log_event("refresh", user=user, method="refresh_token", success=False, reason=str(exc), ctx=ctx)
        if exc.theft:
            family = await tokens.family_of(str(claims.get("jti") or ""))
            if family:
                await SessionInfo.filter(family=family).update(revoked_at=utcnow())
            await k.emit("session.reuse_detected", {"user_id": str(user.id)}, actor=str(user.id))
        raise HTTPException(status_code=401, detail="invalid refresh token") from exc
    info = await SessionInfo.get_or_none(family=pair["family"])
    aal = info.aal if info else "aal1"
    active = info.org if info else None
    if org is not KEEP:
        active = await require_membership(config, user, org or None, aal=aal)
    if info is not None:
        if info.revoked_at is not None:
            raise HTTPException(status_code=401, detail="the session was revoked")
        info.last_refreshed_at = utcnow()
        info.org = active
        await info.save(update_fields=["last_refreshed_at", "org"])
    return await _response(k, config, user, pair, aal, active)


async def revoke_session(user: User, family: str) -> bool:
    # Only the user's own family: someone else's session id must not end their session.
    if not await SessionToken.filter(family=family, user_id=str(user.id)).exists():
        return False
    revoked = await tokens.revoke_family(family)
    updated = await SessionInfo.filter(user=user, family=family, revoked_at=None).update(revoked_at=utcnow())
    return bool(revoked or updated)


async def revoke_all(user: User) -> int:
    count = await SessionToken.filter(user_id=str(user.id), revoked=False).update(revoked=True)
    await SessionInfo.filter(user=user, revoked_at=None).update(revoked_at=utcnow())
    return count


async def list_sessions(user: User, *, current: str | None = None) -> list[dict[str, Any]]:
    active_families = set(
        await SessionToken.filter(user_id=str(user.id), kind="refresh", revoked=False, consumed_at=None, expires_at__gt=utcnow()).values_list(
            "family", flat=True
        )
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
                "org": info.org,
                "ip": info.ip,
                "user_agent": info.user_agent,
                "created_at": info.created_at.isoformat() if info.created_at else None,
                "last_refreshed_at": info.last_refreshed_at.isoformat() if info.last_refreshed_at else None,
                "current": info.family == current,
            }
        )
    return result


async def elevate(user: User, family: str) -> None:
    """Mark a session as having passed a second factor (``aal2``)."""
    await SessionInfo.filter(family=family, user=user).update(aal="aal2")
