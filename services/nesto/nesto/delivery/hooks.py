"""``/hooks/v1``: the addresses providers were given before the services were split, still answered here.

The edge sends only these to nesto; every other ``/hooks/v1/{env}/{slug}`` is hustl's.
"""

from __future__ import annotations

from sillo import HttpContext, Router, SilloApp

from nesto.delivery.integrations.payments import hook as bachs_hook
from nesto.delivery.mail.public import environment_hook, platform_hook


def mount(app: SilloApp) -> None:
    r = Router(prefix="/hooks/v1", tags=["webhooks"])

    @r.post("/sendly", summary="Receive delivery events from Pawabase's own Sendly account")
    async def sendly(ctx: HttpContext):
        return await platform_hook(ctx)

    @r.post("/{env}/sendly", summary="Receive delivery events from an environment's own Sendly account")
    async def own_sendly(ctx: HttpContext, env: str):
        return await environment_hook(ctx, env)

    @r.post("/{env}/bachs", summary="Receive a delivery from Bachs")
    async def bachs(ctx: HttpContext, env: str):
        return await bachs_hook(ctx, env)

    app.mount_router(r)
