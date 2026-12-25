"""Idhub, the instance's identity service: ``uvicorn idhub.app:app --port 38471``.

Four routers carry every route: ``/auth/v1`` for people (with a publishable or secret key), ``/admin/v1`` for managing people
(secret key), ``/platform/v1`` for keys, policies and settings, and ``/internal/v1`` for the other services' gates. Each feature module adds its routes to them through its ``register`` function, in the order below.
"""

from __future__ import annotations

import asyncio
import contextlib

from gatekit import open_routes, require_service
from gatekit.database import database
from gatekit.leader import boot
from gatekit.setup import close_last, settle_when_started
from gatekit.ship import install as ship
from gatekit.telemetry import Telemetry
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from idhub.access.orgs import admin_routes as org_admin_routes
from idhub.access.orgs import routes as orgs_routes
from idhub.access.policies import routes as policies_routes
from idhub.container import STATE_KEY, Idhub
from idhub.control.admin import routes as admin_routes
from idhub.control.directory import routes as directory_routes
from idhub.control.gate.middleware import gate
from idhub.control.settings import plan_routes
from idhub.control.settings import routes as settings_routes
from idhub.control.settings import service as instance_settings
from idhub.credentials.api_keys import routes as api_keys_routes
from idhub.credentials.api_keys import service as api_keys
from idhub.credentials.token_profiles import routes as token_profiles_routes
from idhub.federation.oauth import routes as oauth_routes
from idhub.federation.sso import admin_routes as sso_admin_routes
from idhub.identity.accounts import routes as accounts_routes
from idhub.identity.emails import routes as emails_routes
from idhub.identity.guests import routes as guests_routes
from idhub.identity.recovery import routes as recovery_routes
from idhub.identity.sessions import routes as sessions_routes
from idhub.platform import errors, views
from idhub.security.captcha import routes as captcha_routes
from idhub.security.mfa import routes as mfa_routes
from idhub.security.passkeys import routes as passkeys_routes
from idhub.settings import Settings

VERSION = "1.0.0"

#: Every module that owns tables. Tortoise needs them all at start.
MODEL_MODULES = (
    "idhub.security.signing.models",
    "idhub.control.settings.models",
    "idhub.credentials.api_keys.models",
    "idhub.identity.accounts.models",
    "idhub.access.rbac.models",
    "idhub.identity.sessions.models",
    "idhub.identity.links.models",
    "idhub.security.mfa.models",
    "idhub.identity.devices.models",
    "idhub.security.passkeys.models",
    "idhub.credentials.user_keys.models",
    "idhub.credentials.machines.models",
    "idhub.access.orgs.models",
    "idhub.access.policies.models",
    "idhub.federation.sso.models",
    "idhub.identity.privacy.models",
    "idhub.identity.emails.models")

#: What each router carries, in registration order (the old server's order).
PUBLIC = (
    accounts_routes.register,
    sessions_routes.register,
    captcha_routes.register,
    token_profiles_routes.register,
    recovery_routes.register,
    guests_routes.register,
    passkeys_routes.register,
    recovery_routes.register_keyless_recovery,
    oauth_routes.register,
    mfa_routes.register,
    orgs_routes.register,
    directory_routes.register)
#: Administration of people, served twice: ``/admin/v1/…`` and ``/auth/v1/manage/…``.
ADMINISTRATION = (
    token_profiles_routes.register_admin,
    org_admin_routes.register_admin,
    sso_admin_routes.register_admin,
    admin_routes.register_admin,
    emails_routes.register_admin,
    directory_routes.register_admin)
PLATFORM = (settings_routes.register_platform, plan_routes.register_platform, emails_routes.register_platform, api_keys_routes.register_platform, policies_routes.register_platform)
INTERNAL = (api_keys_routes.register_internal,)


def create_app(settings: Settings | None = None, *, idhub: Idhub | None = None) -> SilloApp:
    settings = settings or Settings()
    k = idhub or Idhub(settings)
    app = SilloApp(title="Idhub", version=VERSION, description="Identity for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = k
    # The last middleware registered is the outermost: the gate is registered first so the database context wraps it.
    app.use(gate)
    config = database(settings.database_url, generate_schemas=settings.generate_schemas, schema="idhub", shares=("meta",))
    app.state["idhub.db"] = close_last(app, app.install(Record(config, model_modules=MODEL_MODULES)))
    errors.install(app)
    if (shipper := ship(app, "idhub")) is not None:
        Telemetry("idhub").install(app).add_sink(shipper.trace)
    settle_when_started(app)

    public = Router(prefix="/auth/v1", tags=["auth"])
    for add in PUBLIC:
        add(public)
    admin = Router(prefix="/admin/v1", tags=["admin"])
    manage = Router(prefix="/auth/v1/manage", tags=["manage"])
    platform = Router(prefix="/platform/v1", tags=["platform"])
    for add in ADMINISTRATION:
        add(admin, prefix="", tag="admin", internal=True)
        add(manage, prefix="", tag="user administration", internal=False)
    for add in PLATFORM:
        add(platform)
    internal = Router(prefix="/internal/v1", tags=["internal"])
    for add in INTERNAL:
        add(internal)
    access = Router(prefix="/access/v1", tags=["internal"])
    policies_routes.register_access(access)
    for router in (access, internal, platform, admin, manage, public):
        app.mount_router(router)

    @app.get("/internal/v1/open-routes", exclude_from_schema=True)
    async def listed(ctx: HttpContext):
        """The routes that may be called without a key, for the front to publish to the edge."""
        require_service(ctx)
        return {"routes": open_routes(app)}

    @app.get("/.well-known/jwks.json", summary="The public keys every token is signed with", tags=["auth"])
    async def jwks(ctx: HttpContext):
        return json(await k.signer.jwks(), headers={"cache-control": "public, max-age=300"})

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "idhub"}, status_code=503)
        return {"status": "ok", "service": "idhub", "version": VERSION, "hashing": k.hasher.stats()}

    sending: list[asyncio.Task] = []

    @app.on_startup
    async def ready():
        await instance_settings.row()
        await views.publish()
        await api_keys.ensure_default_keys(k, created_by="platform")
        if settings.run_workers:
            sending.append(asyncio.create_task(k.mail.run(app.state["idhub.db"])))

    @app.on_shutdown
    async def close():
        for task in sending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await k.close()

    return app


_boot = boot("idhub")
app = create_app()
_boot.until_started(app)
