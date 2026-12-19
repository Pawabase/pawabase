"""The control plane: environments as wholes, their definitions as code and as versions, imports, the API's documentation, Studio's bridge."""

from __future__ import annotations

from sillo import Router, SilloApp, json

from nesto.container import STATE_KEY, Domain, Nesto
from nesto.control.apidocs import routes as apidocs
from nesto.control.code import routes as code
from nesto.control.common import service_failed
from nesto.control.environments import events, previews
from nesto.control.environments import routes as environments
from nesto.control.importer import routes as importer
from nesto.control.services import ServiceError, services_of
from nesto.control.studio import internal as studio_internal
from nesto.control.studio import mount as studio
from nesto.observe.internal import register as observe_internal


def _mount(app: SilloApp) -> None:
    n: Nesto = app.state[STATE_KEY]
    services_of(n).mount(app)

    async def refused(ctx, exc: ServiceError):
        failure = service_failed(exc)
        return json(failure.detail, status_code=failure.status_code)

    app.add_exception_handler(ServiceError, refused)
    internal = Router(prefix="/internal/v1")
    environments.register_internal(internal)
    importer.register_internal(internal)
    studio_internal.register_internal(internal)
    observe_internal(internal)
    app.mount_router(internal)
    apidocs.mount(app)
    studio(app)

    @app.on_shutdown
    async def stop():
        await services_of(n).close()


domain = Domain(
    "control",
    models=["nesto.control.environments.models", "nesto.control.code.models", "nesto.control.importer.models"],
    platform=[code.register, environments.register, importer.register, apidocs.register],
    mounts=[_mount],
    loops=[previews.sweep, events.watch],
)
