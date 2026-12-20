"""The control plane: the project's definitions as code, imports, the API's documentation, Studio's bridge."""

from __future__ import annotations

from sillo import Router, SilloApp, json

from control.container import STATE_KEY, Domain, Control
from control.control.apidocs import routes as apidocs
from control.control.code import routes as code
from control.control.common import service_failed
from control.control.environments import routes as environments
from control.control.importer import routes as importer
from control.control.services import ServiceError, services_of
from control.control.studio import internal as studio_internal
from control.control.studio import mount as studio
from control.observe.internal import register as observe_internal


def _mount(app: SilloApp) -> None:
    n: Control = app.state[STATE_KEY]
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
    models=["control.control.code.models", "control.control.importer.models"],
    manage="/studio/v1/manage",
    platform=[code.register, environments.register, importer.register, apidocs.register],
    mounts=[_mount],
)
