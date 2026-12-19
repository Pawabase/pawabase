"""Enterprise sign-in connections, for Studio and the application's own servers.

Each connection belongs to one organization (one connection per organization) and serves the people at that organization's verified
email domains. See :mod:`kessi.federation.sso.service` for what signing in through one does.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from kessi.access.orgs import access as org_access
from kessi.access.orgs.models import Organization
from kessi.container import kessi_of
from kessi.control.gate.deps import reach
from kessi.federation.oauth import federation
from kessi.federation.oauth import service as oauth
from kessi.federation.oauth.service import PRESETS, SHIPPED
from kessi.federation.sso import service as sso
from kessi.federation.sso.models import SsoConnection

ADMIN = "admin"
MASK = "••••••"

#: What each kind of connection may keep in ``settings``.
SETTINGS: dict[str, tuple[str, ...]] = {
    "oidc": (
        "issuer",
        "client_id",
        "client_secret",
        "scopes",
        "authorize_params",
        "authorize_endpoint",
        "token_endpoint",
        "userinfo_endpoint",
        "attribute_map",
        "provider_brand",
    ),
    "saml": ("idp_entity_id", "idp_sso_url", "idp_cert", "attribute_map", "provider_brand"),
}


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=2, max_length=63, pattern=sso.NAME.pattern)
    type: Literal["oidc", "saml"]
    organization: str = Field(min_length=1, max_length=63)
    settings: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = False
    trust_email: bool = True
    default_role: str = "member"
    groups_attribute: str = Field(default="", max_length=255)
    role_mapping: dict[str, str] = Field(default_factory=dict)
    required: bool = False


class ConnectionUpdate(BaseModel):
    settings: dict[str, Any] | None = None
    enabled: bool | None = None
    trust_email: bool | None = None
    default_role: str | None = None
    groups_attribute: str | None = Field(default=None, max_length=255)
    role_mapping: dict[str, str] | None = None
    required: bool | None = None


def register_admin(r: Router, *, prefix: str, tag: str, internal: bool = False) -> None:
    base = f"{prefix}/sso-connections"
    tags = [tag]

    async def public_url(ctx: HttpContext, env: str) -> str:
        return (await kessi_of(ctx).config(env)).public_url

    async def shown(ctx: HttpContext, connection: SsoConnection) -> dict[str, Any]:
        return sso.view(
            connection,
            public_url=await public_url(ctx, connection.env),
            domains=await sso.verified_domains(connection.organization_id),
        )

    async def connection_or_404(env: str, name: str) -> SsoConnection:
        found = await sso.by_name(env, name)
        if found is None:
            raise HTTPException(status_code=404, detail="no such connection")
        return found

    def clean_settings(kind: str, given: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
        unknown = sorted(set(given) - set(SETTINGS[kind]))
        if unknown:
            raise HTTPException(
                status_code=422, detail=f"unknown {kind} settings: {', '.join(unknown)}"
            )
        merged = {**before}
        for key, value in given.items():
            if key in sso.SECRET_SETTINGS and value == MASK:
                continue  # the masked value Studio shows back: keep the stored secret
            if value in (None, ""):
                merged.pop(key, None)
            else:
                merged[key] = value
        if (
            kind == "saml"
            and merged.get("idp_cert")
            and sso.certificate_expiry(merged["idp_cert"]) is None
        ):
            raise HTTPException(status_code=422, detail="idp_cert is not a PEM certificate")
        return merged

    async def check_roles(org: Organization, default_role: str, mapping: dict[str, str]) -> None:
        roles = await org_access.roles_of(org)
        wrong = sorted({default_role, *mapping.values()} - set(roles))
        if wrong:
            raise HTTPException(status_code=422, detail=f"no such role: {', '.join(wrong)}")
        if default_role == org_access.OWNER or org_access.OWNER in mapping.values():
            raise HTTPException(
                status_code=422, detail="a company login cannot hand out the owner role"
            )

    def check_switches(connection: SsoConnection) -> None:
        if connection.enabled and not sso.complete(connection):
            needs = (
                "the IdP entity ID, sign-in URL and certificate"
                if connection.type == "saml"
                else "the issuer, client ID and client secret"
            )
            raise HTTPException(
                status_code=422, detail=f"add {needs} before switching the connection on"
            )
        if connection.required and not connection.enabled:
            raise HTTPException(
                status_code=422, detail="switch the connection on before requiring it"
            )

    async def log(connection: SsoConnection, action: str, **data: Any) -> None:
        await org_access.audit(
            connection.organization, action, actor=ADMIN, target=connection.name, data=data
        )

    @r.get(base, tags=tags, summary="Every enterprise sign-in connection")
    async def list_connections(ctx: HttpContext, env: str):
        await reach(ctx, env)
        rows = await SsoConnection.filter(env=env).prefetch_related("organization").order_by("name")
        return {"data": [await shown(ctx, row) for row in rows]}

    @r.get(f"{base}/{{name}}", tags=tags, summary="One enterprise sign-in connection")
    async def get_connection(ctx: HttpContext, env: str, name: str):
        await reach(ctx, env)
        return await shown(ctx, await connection_or_404(env, name))

    @r.post(
        base,
        tags=tags,
        request_model=ConnectionCreate,
        summary="Give an organization its company login (OIDC or SAML)",
    )
    async def create_connection(ctx: HttpContext, env: str, payload: ConnectionCreate):
        await reach(ctx, env)
        config = await kessi_of(ctx).config(env)
        if (
            payload.name in SHIPPED
            or payload.name in PRESETS
            or payload.name == "apple"
            or payload.name in config.providers
        ):
            raise HTTPException(
                status_code=409, detail="that name belongs to a social sign-in provider"
            )
        if await SsoConnection.filter(env=env, name=payload.name).exists():
            raise HTTPException(status_code=409, detail="a connection with that name exists")
        org = await Organization.get_or_none(env=env, slug=payload.organization)
        if org is None:
            raise HTTPException(status_code=404, detail="no such organization")
        if await SsoConnection.filter(env=env, organization=org).exists():
            raise HTTPException(
                status_code=409, detail="this organization already has a company login"
            )
        await check_roles(org, payload.default_role, payload.role_mapping)
        connection = SsoConnection(
            env=env,
            organization=org,
            name=payload.name,
            type=payload.type,
            settings=clean_settings(payload.type, payload.settings, {}),
            enabled=payload.enabled,
            trust_email=payload.trust_email,
            default_role=payload.default_role,
            groups_attribute=payload.groups_attribute.strip(),
            role_mapping=payload.role_mapping,
            required=payload.required,
        )
        check_switches(connection)
        await connection.save()
        await log(connection, "sso.created", type=payload.type)
        await kessi_of(ctx).emit(
            env,
            "organization.sso_connected",
            {"organization": org.slug, "connection": connection.name, "type": connection.type},
            actor=ADMIN,
        )
        return created(await shown(ctx, connection))

    @r.patch(
        f"{base}/{{name}}",
        tags=tags,
        request_model=ConnectionUpdate,
        summary="Change a connection: provider details, roles, on or off, required",
    )
    async def update_connection(ctx: HttpContext, env: str, name: str, payload: ConnectionUpdate):
        await reach(ctx, env)
        connection = await connection_or_404(env, name)
        if connection.organization_id is None:
            raise HTTPException(
                status_code=409,
                detail="this connection has no organization: delete it and create it for one",
            )
        given = payload.model_fields_set
        if payload.settings is not None:
            connection.settings = clean_settings(
                connection.type, payload.settings, connection.settings or {}
            )
        for field in ("enabled", "trust_email", "required"):
            if getattr(payload, field) is not None:
                setattr(connection, field, getattr(payload, field))
        if payload.enabled is False and payload.required is None:
            connection.required = False  # switched off, it cannot be the only way in
        if payload.groups_attribute is not None:
            connection.groups_attribute = payload.groups_attribute.strip()
        if payload.default_role is not None or payload.role_mapping is not None:
            await check_roles(
                connection.organization,
                payload.default_role if payload.default_role is not None else connection.default_role,
                payload.role_mapping
                if payload.role_mapping is not None
                else connection.role_mapping or {},
            )
            if payload.default_role is not None:
                connection.default_role = payload.default_role
            if payload.role_mapping is not None:
                connection.role_mapping = payload.role_mapping
        check_switches(connection)
        await connection.save()
        await log(connection, "sso.updated", fields=sorted(given))
        return await shown(ctx, connection)

    @r.post(
        f"{base}/{{name}}/test",
        tags=tags,
        summary="Check a connection's provider can be reached and is set up",
    )
    async def test_connection(ctx: HttpContext, env: str, name: str):
        await reach(ctx, env)
        connection = await connection_or_404(env, name)
        if not sso.complete(connection):
            return {"ok": False, "problem": "the provider details are incomplete"}
        if connection.type == "saml":
            expires = sso.certificate_expiry((connection.settings or {}).get("idp_cert"))
            return {"ok": expires is not None, "certificate_expires_at": expires}
        config = await sso.with_connection(kessi_of(ctx), await kessi_of(ctx).config(env), connection)
        try:
            await federation.prepare(config, connection.name)
            oauth.build_provider(kessi_of(ctx), config, connection.name)
        except federation.FederationError as exc:
            return {"ok": False, "problem": exc.code}
        except HTTPException as exc:
            return {"ok": False, "problem": str(exc.detail)}
        settings = config.providers[connection.name]
        return {"ok": True, "authorize_endpoint": settings.get("authorize_endpoint")}

    @r.delete(f"{base}/{{name}}", tags=tags, summary="Remove a company login")
    async def delete_connection(ctx: HttpContext, env: str, name: str):
        await reach(ctx, env)
        connection = await connection_or_404(env, name)
        if connection.organization_id is not None:
            await log(connection, "sso.deleted")
            await kessi_of(ctx).emit(
                env,
                "organization.sso_disconnected",
                {"organization": connection.organization.slug, "connection": connection.name},
                actor=ADMIN,
            )
        await connection.delete()
        return no_content()
