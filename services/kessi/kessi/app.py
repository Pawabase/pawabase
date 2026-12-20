"""Kessi, the instance's identity service: ``uvicorn kessi.app:app --port 38471``.

Four routers carry every route: ``/auth/v1`` for people (with a publishable or secret key), ``/admin/v1`` for managing people
(secret key), ``/platform/v1`` for keys, policies and settings, and ``/internal/v1`` for the other services' gates. Each feature module adds its routes to them through its ``register`` function, in the order below.
"""

from __future__ import annotations

from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from kessi.access.orgs import admin_routes as org_admin_routes
from kessi.access.orgs import routes as orgs_routes
from kessi.access.policies import routes as policies_routes
from kessi.container import STATE_KEY, Kessi
from kessi.control.admin import routes as admin_routes
from kessi.control.directory import routes as directory_routes
from kessi.control.gate.middleware import gate
from kessi.control.settings import routes as settings_routes
from kessi.control.settings import service as instance_settings
from kessi.credentials.api_keys import routes as api_keys_routes
from kessi.credentials.api_keys import service as api_keys
from kessi.credentials.token_profiles import routes as token_profiles_routes
from kessi.federation.oauth import routes as oauth_routes
from kessi.federation.sso import admin_routes as sso_admin_routes
from kessi.identity.accounts import routes as accounts_routes
from kessi.identity.guests import routes as guests_routes
from kessi.identity.recovery import routes as recovery_routes
from kessi.identity.sessions import routes as sessions_routes
from kessi.platform import errors
from kessi.security.captcha import routes as captcha_routes
from kessi.security.mfa import routes as mfa_routes
from kessi.security.passkeys import routes as passkeys_routes
from kessi.settings import Settings

VERSION = "1.0.0"

#: Every module that owns tables. Tortoise needs them all at start.
MODEL_MODULES = (
    "kessi.security.signing.models",
    "kessi.control.settings.models",
    "kessi.credentials.api_keys.models",
    "kessi.identity.accounts.models",
    "kessi.access.rbac.models",
    "kessi.identity.sessions.models",
    "kessi.identity.links.models",
    "kessi.security.mfa.models",
    "kessi.identity.devices.models",
    "kessi.security.passkeys.models",
    "kessi.credentials.user_keys.models",
    "kessi.credentials.machines.models",
    "kessi.access.orgs.models",
    "kessi.access.policies.models",
    "kessi.federation.sso.models",
    "kessi.identity.privacy.models")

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
    directory_routes.register_admin)
PLATFORM = (settings_routes.register_platform, api_keys_routes.register_platform, policies_routes.register_platform)
INTERNAL = (api_keys_routes.register_internal,)


def create_app(settings: Settings | None = None, *, kessi: Kessi | None = None) -> SilloApp:
    settings = settings or Settings()
    k = kessi or Kessi(settings)
    app = SilloApp(title="Kessi", version=VERSION, description="Identity for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = k
    # The last middleware registered is the outermost: the gate is registered first so the database context wraps it.
    app.use(gate)
    app.state["kessi.db"] = app.install(
        Record(DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas), model_modules=MODEL_MODULES)
    )
    errors.install(app)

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

    @app.get("/.well-known/jwks.json", summary="The public keys every token is signed with", tags=["auth"])
    async def jwks(ctx: HttpContext):
        return json(await k.signer.jwks(), headers={"cache-control": "public, max-age=300"})

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "kessi"}, status_code=503)
        return {"status": "ok", "service": "kessi", "version": VERSION, "hashing": k.hasher.stats()}

    @app.on_startup
    async def ready():
        await instance_settings.row()
        await api_keys.ensure_default_keys(k, created_by="platform")

    @app.on_shutdown
    async def close():
        await k.close()

    return app


app = create_app()
