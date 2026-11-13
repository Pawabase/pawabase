"""Enterprise sign-in (SSO): an organization signs its people in with its own identity provider.

A connection (:class:`~pawabase_server.db.models.SsoConnection`) belongs to one organization, and that organization's **verified**
email domains decide who is sent to it. Signing in through it:

1. checks the address is at one of those domains;
2. makes the person a member if they are not yet (just-in-time), with the role their groups map to, else the connection's
   ``default_role``; a mapped role is applied again at every sign-in, so the company's directory stays the source of truth;
3. starts a session scoped to the organization.

With ``required`` on, nobody at those domains can sign in any other way (password, link, code, passkey, social): they are told
which connection to use instead.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC
from typing import Any

from cryptography import x509
from sillo.exceptions import HTTPException

from pawabase_server.db.models import Membership, Organization, OrgDomain, SsoConnection
from pawabase_server.identity import org_access
from pawabase_server.identity.environment import AuthConfig

TYPES = ("oidc", "saml")
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
#: Sign-in methods that are not this connection: what ``required`` refuses.
SSO_METHOD = "sso:"


def method(name: str) -> str:
    return f"{SSO_METHOD}{name}"


def complete(connection: SsoConnection) -> bool:
    """Whether the provider details are all there."""
    settings = connection.settings or {}
    if connection.type == "saml":
        return bool(
            settings.get("idp_entity_id")
            and settings.get("idp_sso_url")
            and settings.get("idp_cert")
        )
    return bool(
        settings.get("issuer") and settings.get("client_id") and settings.get("client_secret")
    )


def usable(connection: SsoConnection) -> bool:
    """Switched on, complete, and owned by an organization that is not suspended (the organization must be fetched with it)."""
    return bool(
        connection.enabled
        and connection.organization_id
        and complete(connection)
        and connection.organization.suspended_at is None
    )


async def by_name(env: str, name: str) -> SsoConnection | None:
    return await SsoConnection.filter(env=env, name=name).prefetch_related("organization").first()


async def verified_domains(organization_id: str | None) -> list[str]:
    if not organization_id:
        return []
    return sorted(
        await OrgDomain.filter(
            organization_id=organization_id, verified_at__not_isnull=True
        ).values_list("domain", flat=True)
    )


async def for_email(env: str, email: str | None) -> SsoConnection | None:
    """The usable connection of the organization that verified this address's domain, if there is one."""
    domain = org_access.email_domain(email)
    if not domain:
        return None
    owner = await OrgDomain.filter(env=env, domain=domain, verified_at__not_isnull=True).first()
    if owner is None:
        return None
    connection = (
        await SsoConnection.filter(env=env, organization_id=owner.organization_id)
        .prefetch_related("organization")
        .first()
    )
    if connection is None or not usable(connection):
        return None
    return connection


async def for_organization(env: str, slug: str) -> SsoConnection | None:
    connection = (
        await SsoConnection.filter(env=env, organization__slug=slug)
        .prefetch_related("organization")
        .first()
    )
    return connection if connection is not None and usable(connection) else None


async def required_for(env: str, email: str | None) -> SsoConnection | None:
    """The connection everyone at this address's domain must use, when its organization requires it."""
    connection = await for_email(env, email)
    return connection if connection is not None and connection.required else None


def refusal(connection: SsoConnection) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "code": "sso_required",
            "message": f"{connection.organization.name} signs its people in with its company login",
            "connection": connection.name,
            "organization": connection.organization.slug,
        },
    )


async def refuse_unless_sso(env: str, email: str | None, used: str) -> None:
    """403 ``sso_required`` when *email*'s organization requires its connection and *used* is any other sign-in method."""
    if used.startswith(SSO_METHOD):
        return
    connection = await required_for(env, email)
    if connection is not None:
        raise refusal(connection)


async def resolve_secrets(accounts: Any, env: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings with ``secret://NAME`` references read from the environment's secrets."""
    resolve = getattr(accounts.platform, "resolve_secret", None)
    if resolve is None:
        return dict(settings)
    return {
        key: (await resolve(env, value) if isinstance(value, str) else value)
        for key, value in settings.items()
    }


async def with_connection(
    accounts: Any, config: AuthConfig, connection: SsoConnection
) -> AuthConfig:
    """A copy of *config* that knows *connection* as a provider, in the shape the OIDC and SAML code read."""
    settings = await resolve_secrets(accounts, config.env, connection.settings or {})
    provider = {
        **settings,
        "type": connection.type,
        "enabled": True,
        "email_verified": connection.trust_email,
    }
    return dataclasses.replace(config, providers={**config.providers, connection.name: provider})


def groups_of(connection: SsoConnection, raw: dict[str, Any] | None) -> list[str]:
    """The groups the provider says the person is in, from the connection's ``groups_attribute``."""
    attribute = (connection.groups_attribute or "").strip()
    if not attribute or not raw:
        return []
    if connection.type == "saml":
        values = (raw.get("values") or {}).get(attribute.lower())
    else:
        values = raw.get(attribute)
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    return [str(value) for value in values if value is not None]


def mapped_role(connection: SsoConnection, groups: list[str]) -> str | None:
    have = {group.lower() for group in groups}
    for group, role in (connection.role_mapping or {}).items():
        if str(group).lower() in have:
            return str(role)
    return None


async def provision(
    connection: SsoConnection, user: Any, raw: dict[str, Any] | None
) -> tuple[str, bool]:
    """Make *user* a member of the connection's organization, with the right role. Returns the organization's slug and whether
    they joined just now. A mapped role is applied at every sign-in; without a mapping an existing member's role is left alone."""
    org: Organization = connection.organization
    roles = await org_access.roles_of(org)
    mapped = mapped_role(connection, groups_of(connection, raw))
    role = (
        mapped
        if mapped in roles
        else (connection.default_role if connection.default_role in roles else "member")
    )
    member = await Membership.get_or_none(organization=org, user=user)
    if member is None:
        await org_access.require_seat(org)
        await Membership.create(organization=org, user=user, role=role)
        await org_access.audit(
            org,
            "member.joined",
            actor=str(user.id),
            actor_email=user.email,
            target=str(user.id),
            data={"via": "sso", "connection": connection.name, "role": role},
        )
        return org.slug, True
    if mapped in roles and member.role != mapped and member.role != org_access.OWNER:
        before = member.role
        member.role = mapped
        await member.save(update_fields=["role"])
        await org_access.audit(
            org,
            "member.role_changed",
            actor=str(user.id),
            actor_email=user.email,
            target=str(user.id),
            data={"via": "sso", "connection": connection.name, "before": before, "after": mapped},
        )
    return org.slug, False


# ── what Studio and the admin API show ───────────────────────────────────


def certificate_expiry(pem: str | None) -> str | None:
    """When a SAML signing certificate expires (ISO time), so it can be rotated in time."""
    if not pem:
        return None
    try:
        cert = x509.load_pem_x509_certificate(pem.encode())
    except Exception:  # noqa: BLE001 - a malformed certificate is reported as unknown, not as an error here
        return None
    return cert.not_valid_after_utc.astimezone(UTC).isoformat()


def addresses(public_url: str, env: str, connection: SsoConnection) -> dict[str, str]:
    """What the company's administrator enters in their identity provider."""
    base = public_url.rstrip("/")
    if connection.type == "saml":
        entity = f"{base}/auth/v1/saml/{env}/{connection.name}"
        return {
            "entity_id": entity,
            "acs_url": f"{entity}/acs",
            "metadata_url": f"{entity}/metadata",
        }
    return {"redirect_uri": f"{base}/auth/v1/callback/{env}/{connection.name}"}


SECRET_SETTINGS = ("client_secret",)


def view(connection: SsoConnection, *, public_url: str, domains: list[str]) -> dict[str, Any]:
    settings = dict(connection.settings or {})
    for key in SECRET_SETTINGS:
        if settings.get(key) and not str(settings[key]).startswith("secret://"):
            settings[key] = "••••••"
    org = connection.organization if connection.organization_id else None
    state = (
        "needs_organization"
        if org is None
        else "needs_setup"
        if not complete(connection)
        else "needs_domain"
        if not domains
        else "active"
        if connection.enabled
        else "disabled"
    )
    return {
        "id": connection.id,
        "name": connection.name,
        "type": connection.type,
        "organization": {"slug": org.slug, "name": org.name} if org is not None else None,
        "settings": settings,
        "enabled": connection.enabled,
        "trust_email": connection.trust_email,
        "default_role": connection.default_role,
        "groups_attribute": connection.groups_attribute,
        "role_mapping": connection.role_mapping or {},
        "required": connection.required,
        "domains": domains,
        "state": state,
        "addresses": addresses(public_url, connection.env, connection),
        "certificate_expires_at": certificate_expiry(settings.get("idp_cert"))
        if connection.type == "saml"
        else None,
        "created_at": connection.created_at.isoformat() if connection.created_at else None,
    }
