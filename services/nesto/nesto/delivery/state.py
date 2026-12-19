"""What delivery knows of an environment: its settings in the registry, its secrets, opened, and its mail provider. Held briefly.

``load`` reads them, ``forget`` drops what is held. Whoever changes an environment's secrets or provider in this process (the routes here,
a promotion) calls ``forget``; other processes see the change when ``NESTO_DELIVERY_CACHE_TTL`` runs out.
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

logger = logging.getLogger("nesto.delivery")

REGISTRY = "pawabase:environments"


@dataclass
class EnvState:
    env_name: str
    #: The environment's ``settings`` in the registry (kessi's).
    settings: dict[str, Any] = field(default_factory=dict)
    #: Where the environment's own mail goes: ``{"host", "port", "username", "password", "from", …}`` or ``{"kind": "sendly", "api_key", …}``.
    mail: dict[str, Any] = field(default_factory=dict)
    secret_values: dict[str, str] = field(default_factory=dict)

    @property
    def project_limits(self) -> dict[str, Any]:
        return self.settings.get("project_limits") or {}

    def resolve(self, value: Any) -> Any:
        """*value*, or the secret it names (``secret://NAME``); a secret that does not exist is an empty string."""
        return self.secret_values.get(reference_name(value), "") if is_reference(value) else value


def box_of(n: Nesto) -> SecretBox:
    """What seals the environments' secrets: one key per environment, derived from the instance secret."""
    return SecretBox(n.settings.secret)


async def registry_settings(n: Nesto, env: str) -> dict[str, Any]:
    if n.redis is None:
        return {}
    try:
        raw = await n.redis.hget(REGISTRY, env)
    except Exception as exc:  # noqa: BLE001 - Redis away: no limits are known, and mail still goes out
        logger.warning("could not read the registry: %s", exc)
        return {}
    return (json.loads(raw).get("settings") or {}) if raw else {}


async def _read(n: Nesto, env: str) -> EnvState:
    box = box_of(n)
    values: dict[str, str] = {}
    for row in await Secret.filter(env=env):
        try:
            values[row.name] = box.open(row.ciphertext, env)
        except Exception:  # noqa: BLE001 - sealed for another environment or under another master key: never read
            logger.error("secret %s of %s cannot be opened with this instance's key", row.name, env)
    provider = await MailProvider.get_or_none(env=env)
    mail = json.loads(box.open(provider.sealed, env)) if provider else {}
    return EnvState(env, await registry_settings(n, env), mail, values)


def _held(n: Nesto) -> dict[str, tuple[float, EnvState]]:
    return n.__dict__.setdefault("_delivery_states", {})


async def load(n: Nesto, env: str) -> EnvState:
    held = _held(n).get(env)
    if held is not None and held[0] > time.monotonic():
        return held[1]
    state = await _read(n, env)
    _held(n)[env] = (time.monotonic() + n.settings.delivery_cache_ttl, state)
    return state


def forget(n: Nesto, env: str) -> None:
    _held(n).pop(env, None)
