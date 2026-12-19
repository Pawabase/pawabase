"""Reading secret values out of settings.

A setting may hold a secret three ways: plainly (old data), ``sealed:…`` (encrypted by kessi with the instance secret), or
``secret://NAME`` (one of the environment's secrets, which nesto keeps and hands to services that ask with their secret key).
"""

from __future__ import annotations

import logging

import httpx

from kessi.platform.crypto.box import SecretBox

SEALED = "sealed:"
REFERENCE = "secret://"

logger = logging.getLogger("kessi.secrets")


class Secrets:
    def __init__(self, box: SecretBox, base_url: str, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.box = box
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.transport = transport

    def seal(self, value: str) -> str:
        return value if not value or value.startswith((SEALED, REFERENCE)) else SEALED + self.box.seal(value)

    async def resolve(self, env: str, value: str) -> str:
        if value.startswith(SEALED):
            return self.box.open(value[len(SEALED):])
        if not value.startswith(REFERENCE) or not self.base_url:
            return value
        name = value[len(REFERENCE):]
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=5, transport=self.transport) as client:
                reply = await client.get(f"/env/v1/secrets/{name}/value", headers={"apikey": self.key, "x-pawabase-env": env})
            reply.raise_for_status()
            return str(reply.json().get("value", ""))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("could not read secret %s for %s: %s", name, env, exc)
            return ""
