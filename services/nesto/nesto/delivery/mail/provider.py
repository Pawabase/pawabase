"""The provider an environment brings for its mail: sealed at rest, masked when shown."""

from __future__ import annotations

import json
from typing import Any

from nesto.container import Nesto
from nesto.delivery.mail.models import MailProvider
from nesto.delivery.secrets.sealing import is_reference
from nesto.delivery.state import EnvState, box_of, forget, load
from nesto.platform.fields import upsert

HIDDEN = ("password", "api_key", "webhook_secret")
#: What stands for a stored secret. Sent back, it keeps the stored value.
MASK = "••••••••"


def provider_view(state: EnvState) -> dict[str, Any]:
    """What is saved, with stored secrets masked. ``secret://`` references are shown: they say where the value is, not what."""
    return {key: MASK if key in HIDDEN and value and not is_reference(value) else value for key, value in state.mail.items()}


async def save_provider(n: Nesto, env: str, block: dict[str, Any]) -> None:
    """Replace the provider saved for *env*. An empty block removes it."""
    saved = (await load(n, env)).mail
    block = {key: saved.get(key, "") if value == MASK else value for key, value in block.items()}
    if not block:
        await remove_provider(n, env)
        return
    await upsert(MailProvider, env=env, defaults={"sealed": box_of(n).seal(json.dumps(block), env)})
    forget(n, env)


async def remove_provider(n: Nesto, env: str) -> None:
    await MailProvider.filter(env=env).delete()
    forget(n, env)
