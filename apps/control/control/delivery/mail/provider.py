"""The provider an environment brings for its mail: sealed at rest, masked when shown."""

from __future__ import annotations

import json
from typing import Any

from control.container import Control
from control.delivery.mail.models import MailProvider
from control.delivery.secrets.sealing import is_reference
from control.delivery.state import State, box_of, forget, fresh
from control.platform.fields import upsert

HIDDEN = ("password", "api_key", "webhook_secret")
#: What stands for a stored secret. Sent back, it keeps the stored value.
MASK = "••••••••"


def provider_view(state: State) -> dict[str, Any]:
    """What is saved, with stored secrets masked. ``secret://`` references are shown: they say where the value is, not what."""
    # Some services sign in with the token as both login and password (Postmark), so a login can be a secret too.
    password = state.mail.get("password")
    return {
        key: MASK if value and not is_reference(value) and (key in HIDDEN or (key == "username" and value == password)) else value
        for key, value in state.mail.items()
    }


async def save_provider(n: Control, block: dict[str, Any]) -> None:
    """Replace the provider saved for *env*. An empty block removes it."""
    saved = (await fresh(n)).mail
    block = {key: saved.get(key, "") if value == MASK else value for key, value in block.items()}
    if not block:
        await remove_provider(n)
        return
    await upsert(MailProvider, defaults={"sealed": box_of(n).seal(json.dumps(block))})
    forget(n)


async def remove_provider(n: Control) -> None:
    await MailProvider.all().delete()
    forget(n)
