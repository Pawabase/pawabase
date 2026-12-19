"""When an environment is deleted, what delivery kept for it goes too."""

from __future__ import annotations

import os
import socket
from typing import Any

from gatekit import consume

from nesto.container import Nesto
from nesto.delivery.domains.models import Domain
from nesto.delivery.integrations.models import Integration
from nesto.delivery.mail.models import (
    MailKit,
    MailLog,
    MailProvider,
    MailTemplate,
    MailTemplateVersion,
)
from nesto.delivery.secrets.models import Secret
from nesto.delivery.state import forget

OWNED = (Secret, MailTemplate, MailTemplateVersion, MailKit, MailLog, MailProvider, Domain, Integration)


async def remove_environment(env: str) -> None:
    for model in OWNED:
        await model.filter(env=env).delete()


async def follow_environments(n: Nesto) -> None:
    if n.redis is None:
        return

    async def handle(event: dict[str, Any]) -> None:
        if event.get("type") == "environment.deleted" and event.get("env"):
            await n.in_db(lambda: remove_environment(event["env"]))
            forget(n, event["env"])
        elif event.get("type") == "database.restored":
            n.__dict__.pop("_delivery_states", None)

    await consume(n.redis, "nesto-delivery", f"{socket.gethostname()}-{os.getpid()}", handle)
