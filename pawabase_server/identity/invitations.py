"""Sending and re-sending organization invitations, for the application and for Studio."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sillo.exceptions import HTTPException

from pawabase_server.db.models import Invitation, Membership, OneTimeToken, Organization
from pawabase_server.identity import emails as auth_emails
from pawabase_server.identity import links, org_access
from pawabase_server.identity.accounts import Accounts, find_by_email, normalise_email
from pawabase_server.identity.environment import AuthConfig

LIFETIME = timedelta(days=7)


async def _send(
    accounts: Accounts,
    config: AuthConfig,
    org: Organization,
    invitation: Invitation,
    token: str,
    redirect_to: str | None,
) -> None:
    await auth_emails.send(
        accounts,
        config,
        "invite",
        invitation.email,
        link=links.link(config, "invite", token, redirect_to),
        organization=org.name,
        role=invitation.role,
    )


async def invite(
    accounts: Accounts,
    config: AuthConfig,
    org: Organization,
    *,
    email: str,
    role: str,
    invited_by: str | None,
    redirect_to: str | None,
    actor: str,
) -> Invitation:
    """Create an invitation and email its link. Refuses someone who is already a member, a role the organization does not have,
    and an invitation the organization has no seat for (pending invitations hold a seat)."""
    await org_access.role_or_422(org, role)
    email = normalise_email(email)
    existing = await find_by_email(config.env, email)
    if existing and await Membership.filter(organization=org, user=existing).exists():
        raise HTTPException(status_code=409, detail="already a member")
    if await Invitation.filter(
        organization=org,
        email=email,
        accepted_at=None,
        revoked_at=None,
        expires_at__gt=datetime.now(UTC),
    ).exists():
        raise HTTPException(
            status_code=409,
            detail="that address already has a pending invitation; resend it instead",
        )
    await org_access.require_seat(org, invitations=True)
    token = await links.issue(
        accounts, config, "invite", email=email, data={"organization": org.id, "role": role}
    )
    row_id = accounts.serializer(config.env, "invite").loads(token)["id"]
    invitation = await Invitation.create(
        organization=org,
        email=email,
        role=role,
        token_id=row_id,
        invited_by=invited_by,
        expires_at=datetime.now(UTC) + LIFETIME,
    )
    await _send(accounts, config, org, invitation, token, redirect_to)
    await accounts.emit(
        config.env,
        "invitation.created",
        {"organization": org.slug, "email": email, "role": role},
        actor=actor,
    )
    await org_access.audit(
        org, "invitation.created", actor=actor, target=email, data={"role": role}
    )
    return invitation


async def resend(
    accounts: Accounts,
    config: AuthConfig,
    invitation: Invitation,
    *,
    redirect_to: str | None,
    actor: str,
) -> Invitation:
    """Replace a pending invitation's link with a fresh one and email it again; the old link stops working."""
    org = invitation.organization
    await OneTimeToken.filter(id=invitation.token_id).delete()
    token = await links.issue(
        accounts,
        config,
        "invite",
        email=invitation.email,
        data={"organization": org.id, "role": invitation.role},
    )
    invitation.token_id = accounts.serializer(config.env, "invite").loads(token)["id"]
    invitation.expires_at = datetime.now(UTC) + LIFETIME
    await invitation.save(update_fields=["token_id", "expires_at"])
    await _send(accounts, config, org, invitation, token, redirect_to)
    await accounts.emit(
        config.env,
        "invitation.resent",
        {"organization": org.slug, "email": invitation.email, "role": invitation.role},
        actor=actor,
    )
    return invitation
