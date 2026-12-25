"""Whose credentials sign-in mail goes out with, and how much Pawabase's may send.

Three places, the first that has credentials wins:

* ``own``: the project's, saved in Studio. No limit of ours applies.
* ``pawabase``: set by the platform with the instance's admin token (``PUT /platform/v1/mail``), with an hourly and a monthly limit.
  Pawabase Cloud gives an address of its own to send through (``kind: cloud``) and no credentials; it counts the limits itself too.
* the ``IDHUB_SMTP_*`` or ``IDHUB_SENDLY_KEY`` variables, for a server you run yourself.

The limits are not in the auth settings on purpose: a project's owner writes those.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from tortoise import connections

from idhub.identity.emails.models import MailCount, MailSender
from idhub.platform.crypto.box import SecretBox
from idhub.platform.fields import upsert
from idhub.platform.ids import new_ulid
from idhub.settings import Settings

HIDDEN = ("password", "api_key")
#: What stands for a stored secret. Sent back, it keeps the stored value.
MASK = "••••••••"
NO_SENDER = "Nothing to send with: no mail credentials are set."

#: One statement, so two senders at the last message cannot both have it. No row comes back when the limit is reached.
COUNT = """
INSERT INTO mail_counts (id, period, value, created_at, updated_at) VALUES ($1, $2, 1, $4, $4)
ON CONFLICT (period) DO UPDATE SET value = mail_counts.value + 1, updated_at = $4
WHERE $3::bigint < 0 OR mail_counts.value < $3::bigint
RETURNING value
"""


class LimitReached(Exception):
    """Pawabase's credentials have sent all they may for now."""


@dataclass(frozen=True)
class Sender:
    #: ``own``, ``pawabase``, ``server`` (the variables) or ``none``.
    via: str
    values: dict[str, Any]


def hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


class Senders:
    def __init__(self, settings: Settings, box: SecretBox) -> None:
        self.settings = settings
        self.box = box

    async def saved(self, name: str) -> dict[str, Any]:
        row = await MailSender.get_or_none(name=name)
        return json.loads(self.box.open(row.sealed)) if row and row.sealed else {}

    async def save(self, name: str, values: dict[str, Any] | None, **fields: Any) -> None:
        """Keep *values* as *name*'s credentials (``None``: none). A masked secret keeps the stored one."""
        if values:
            held = await self.saved(name)
            values = {key: held.get(key, "") if value == MASK else value for key, value in values.items()}
        await upsert(MailSender, name=name, defaults={"sealed": self.box.seal(json.dumps(values)) if values else None, **fields})

    def from_variables(self) -> dict[str, Any]:
        s = self.settings
        shared = {"from": s.mail_from, "reply_to": s.mail_reply_to}
        if s.sendly_key:
            return {"kind": "sendly", "api_key": s.sendly_key, **shared}
        if s.smtp_host:
            return {"kind": "smtp", "host": s.smtp_host, "port": s.smtp_port, "username": s.smtp_username, "password": s.smtp_password, **shared}
        return {}

    async def current(self) -> Sender:
        for name in ("own", "pawabase"):
            if values := await self.saved(name):
                return Sender(name, values)
        values = self.from_variables()
        return Sender("server", values) if values else Sender("none", {})

    async def limits(self) -> dict[str, int | None]:
        """``per_hour`` and ``per_month``. ``None`` is no limit, 0 lets nothing through."""
        row = await MailSender.get_or_none(name="pawabase")
        if row and row.limits:
            return {key: row.limits.get(key) for key in ("per_hour", "per_month")}
        return {"per_hour": self.settings.mail_per_hour or None, "per_month": self.settings.mail_per_month or None}

    async def used(self) -> dict[str, int]:
        held = dict(await MailCount.filter(period__in=[hour(), month()]).values_list("period", "value"))
        return {"per_hour": held.get(hour(), 0), "per_month": held.get(month(), 0)}

    async def consume(self) -> None:
        """Count one message, or raise :class:`LimitReached`."""
        limits = await self.limits()
        for period, name, words in ((hour(), "per_hour", "an hour"), (month(), "per_month", "a month")):
            allowed = limits[name]
            taken = allowed != 0 and await connections.get("default").execute_query_dict(
                COUNT, [new_ulid(), period, -1 if allowed is None else allowed, datetime.now(UTC)]
            )
            if not taken:
                raise LimitReached(f"The limit of {allowed:,} sign-in emails {words} is reached.")

    async def view(self) -> dict[str, Any]:
        """What Studio and Cloud show. Never a secret, and nothing of Pawabase's own credentials."""
        own, current = await self.saved("own"), await self.current()
        limited = current.via in ("pawabase", "server")
        hidden_login = own.get("username") == own.get("password")  # Postmark's login is its token
        return {
            "via": current.via,
            "from": current.values.get("from") or None,
            "own": {key: MASK if value and (key in HIDDEN or hidden_login and key == "username") else value for key, value in own.items()} or None,
            "limits": await self.limits() if limited else None,
            "used": await self.used() if limited else None,
        }
