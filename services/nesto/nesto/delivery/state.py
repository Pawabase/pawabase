"""What delivery knows of the project: its settings (kessi's), its secrets, opened, and its mail provider. Held briefly.

``load`` reads them, ``forget`` drops what is held. Whoever changes the secrets or the provider in this process (the routes here) calls
``forget``; other processes see the change when ``NESTO_DELIVERY_CACHE_TTL`` runs out.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from nesto.container import Nesto
from nesto.delivery.mail.models import MailProvider
from nesto.delivery.secrets.models import Secret
from nesto.delivery.secrets.sealing import SecretBox, is_reference, reference_name
from nesto.observe import registry

logger = logging.getLogger("nesto.delivery")


@dataclass
class State:
    #: The project's ``settings`` (kessi's).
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


def box_of(n: Nesto) -> SecretBox:
    """What seals the secrets: a key derived from the instance secret."""
    return SecretBox(n.settings.secret)


async def _read(n: Nesto) -> State:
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


async def load(n: Nesto) -> State:
    held = n.__dict__.get("_delivery_state")
    if held is not None and held[0] > time.monotonic():
        return held[1]
    state = await _read(n)
    n.__dict__["_delivery_state"] = (time.monotonic() + n.settings.delivery_cache_ttl, state)
    return state


def forget(n: Nesto) -> None:
    n.__dict__.pop("_delivery_state", None)
