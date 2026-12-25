"""What delivery knows of the project: its settings (idhub's), its secrets, opened, and its mail provider. Held briefly.

``load`` reads them, ``forget`` drops what is held. Whoever changes the secrets or the provider in this process (the routes here) calls
``forget``; other processes see the change when ``CONTROL_DELIVERY_CACHE_TTL`` runs out.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from control.container import Control
from control.delivery.mail.models import MailProvider
from control.delivery.secrets.models import Secret
from control.delivery.secrets.sealing import SecretBox, is_reference, reference_name
from control.observe import registry

logger = logging.getLogger("control.delivery")


@dataclass
class State:
    #: The project's ``settings`` (idhub's).
    settings: dict[str, Any] = field(default_factory=dict)
    #: Where the project's own mail goes: ``{"host", "port", "username", "password", "from", …}`` or ``{"kind": "sendly", "api_key", …}``.
    mail: dict[str, Any] = field(default_factory=dict)
    secret_values: dict[str, str] = field(default_factory=dict)

    @property
    def project_limits(self) -> dict[str, Any]:
        return self.settings.get("project_limits") or {}

    def resolve(self, value: Any) -> Any:
        """*value*, or the secret it names (``secret://NAME``); a secret that does not exist is an empty string."""
        return self.secret_values.get(reference_name(value), "") if is_reference(value) else value


def box_of(n: Control) -> SecretBox:
    """What seals the secrets: a key derived from the instance secret."""
    return SecretBox(n.settings.secret)


async def _read(n: Control) -> State:
    box = box_of(n)
    values: dict[str, str] = {}
    for row in await Secret.all():
        try:
            values[row.name] = box.open(row.ciphertext)
        except Exception:  # noqa: BLE001 - sealed under another master key: never read
            logger.error("secret %s cannot be opened with this instance's key", row.name)
    provider = await MailProvider.first()
    mail = json.loads(box.open(provider.sealed)) if provider else {}
    return State(await registry.settings(n), mail, values)


async def load(n: Control) -> State:
    held = n.__dict__.get("_delivery_state")
    if held is not None and held[0] > time.monotonic():
        return held[1]
    state = await _read(n)
    n.__dict__["_delivery_state"] = (time.monotonic() + n.settings.delivery_cache_ttl, state)
    return state


async def fresh(n: Control) -> State:
    """What is saved now. For the pages that show or change it: another process may have changed it a moment ago."""
    forget(n)
    return await load(n)


def forget(n: Control) -> None:
    n.__dict__.pop("_delivery_state", None)
