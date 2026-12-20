"""``/hooks/v1``: the addresses providers were given before the services were split, still answered here.

The edge sends only these to control; every other ``/hooks/v1/{slug}`` is flowrun's.
"""

from __future__ import annotations

from sillo import HttpContext, Router, SilloApp

from control.delivery.integrations.payments import hook as bachs_hook
from control.delivery.mail.public import environment_hook, platform_hook


def mount(app: SilloApp) -> None:
    r = Router(prefix="/hooks/v1", tags=["webhooks"])

    @r.post("/sendly", summary="Receive delivery events from Pawabase's own Sendly account")
    async def sendly(ctx: HttpContext):
        return await platform_hook(ctx)

    @r.post("/sendly/own", summary="Receive delivery events from the project's own Sendly account")
    async def own_sendly(ctx: HttpContext):
        return await environment_hook(ctx)

    @r.post("/bachs", summary="Receive a delivery from Bachs")
    async def bachs(ctx: HttpContext):
        return await bachs_hook(ctx)

    app.mount_router(r)
