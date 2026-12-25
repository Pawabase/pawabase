"""What sending needs to know of the project: its limits (idhub's), its saved provider, and the secrets the provider names. Held briefly.

``load`` reads them, ``forget`` drops what is held. Whoever changes the provider in this process calls ``forget``; other processes see the
change when ``MAIL_CACHE_TTL`` runs out.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
from gatekit import PawabaseError

from mail import envvars
from mail.container import Mail
from mail.models import MailProvider
from mail.sealing import is_reference, reference_name, unseal

logger = logging.getLogger("mail")


class SecretUnavailable(PawabaseError):
    """The provider names a secret, and it could not be read just now."""

    status = 503
    code = "service_unavailable"


@dataclass
class State:
    #: The project's ``settings`` (idhub's).
    settings: dict[str, Any] = field(default_factory=dict)
    #: Where the project's own mail goes: ``{"host", "port", "username", "password", "from", …}`` or ``{"kind": "sendly", "api_key", …}``.
    mail: dict[str, Any] = field(default_factory=dict)
    #: The secrets the provider or a ``PAWABASE_MAIL_*`` variable names, by name.
    secret_values: dict[str, str] = field(default_factory=dict)

    @property
    def project_limits(self) -> dict[str, Any]:
        return self.settings.get("project_limits") or {}

    def resolve(self, value: Any) -> Any:
        """*value*, or the secret it names (``secret://NAME``); a secret that does not exist is an empty string."""
        return self.secret_values.get(reference_name(value), "") if is_reference(value) else value


async def secret(m: Mail, name: str) -> str:
    """The value of one of the project's secrets, from control. Empty when there is none by that name."""
    try:
        reply = await m.call("control", "GET", f"/env/v1/secrets/{quote(name, safe='')}/value")
        if reply.status_code == 404:
            return ""
        reply.raise_for_status()
        return str(reply.json()["value"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise SecretUnavailable(f"the secret {name} could not be read: {type(exc).__name__}") from exc


async def project_settings(m: Mail) -> dict[str, Any]:
    """The project's settings, or none when idhub does not answer: mail then goes out as if the plan had no limit."""
    try:
        reply = await m.call("idhub", "GET", "/platform/v1/settings")
        reply.raise_for_status()
        return reply.json().get("settings") or {}
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("could not ask idhub for the project's limits: %s", exc)
        return {}


async def _read(m: Mail) -> State:
    provider = await MailProvider.first()
    saved = json.loads(unseal(m.settings.secret, provider.sealed)) if provider else {}
    named = {reference_name(value) for value in (*saved.values(), *envvars.values()) if is_reference(value)}
    return State(await project_settings(m), saved, {name: await secret(m, name) for name in sorted(named)})


async def load(m: Mail) -> State:
    held = m.__dict__.get("_state")
    if held is not None and held[0] > time.monotonic():
        return held[1]
    state = await _read(m)
    m.__dict__["_state"] = (time.monotonic() + m.settings.cache_ttl, state)
    return state


async def fresh(m: Mail) -> State:
    """What is saved now. For the pages that show or change it: another process may have changed it a moment ago."""
    forget(m)
    return await load(m)


def forget(m: Mail) -> None:
    m.__dict__.pop("_state", None)
