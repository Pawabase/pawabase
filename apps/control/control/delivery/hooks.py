"""``/hooks/v1/bachs``: the address Bachs was given before the services were split, still answered here."""

from __future__ import annotations

from sillo import HttpContext, Router, SilloApp

from control.delivery.integrations.payments import hook as bachs_hook


def mount(app: SilloApp) -> None:
    r = Router(prefix="/hooks/v1", tags=["webhooks"])

    @r.post("/bachs", summary="Receive a delivery from Bachs")
    async def bachs(ctx: HttpContext):
        return await bachs_hook(ctx)

    app.mount_router(r)
