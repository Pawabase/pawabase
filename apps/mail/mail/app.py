"""Mail, the instance's email service: ``uvicorn mail.app:app --port 33917``.

``/mail/v1/send`` takes messages from the other services, ``/mail/v1/manage`` is Studio's, ``/mail/v1/hooks`` hears back from Sendly and
``/internal/v1/mail`` answers what control shows. Sign-in email is not sent here: idhub sends its own.
"""

from __future__ import annotations

import asyncio

from gatekit import wire
from gatekit.database import database
from gatekit.leader import boot, elected
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from mail.container import STATE_KEY, Mail
from mail.manager import MailManager
from mail.queue import deliver
from mail.routes import internal, manage, public
from mail.settings import Settings

VERSION = "1.0.0"


def create_app(settings: Settings | None = None, *, mail: Mail | None = None) -> SilloApp:
    settings = settings or Settings()
    m = mail or Mail(settings)
    m.manager = MailManager(m)
    app = SilloApp(title="Mail", version=VERSION, description="The email a Pawabase project sends.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = m
    store = database(settings.database_url, generate_schemas=settings.generate_schemas, schema="mail")
    m.db = wire(app, service="mail", kit=m.kit, redis=m.redis, record=Record(store, model_modules=("mail.models",)))
    managed = Router(prefix="/mail/v1/manage")
    manage.register(managed)
    app.mount_router(managed)
    public.mount(app)
    internal.mount(app)
    tasks: list[asyncio.Task[None]] = []

    @app.on_startup
    async def start():
        if settings.run_workers and elected("mail"):
            tasks.append(asyncio.create_task(deliver(m)))

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await m.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "mail"}, status_code=503)
        return {"status": "ok", "service": "mail", "version": VERSION}

    return app


_boot = boot("mail")
app = create_app()
_boot.until_started(app)
