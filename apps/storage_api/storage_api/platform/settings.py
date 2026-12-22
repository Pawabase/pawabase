"""The instance's settings, as idhub publishes them at ``GET /platform/v1/settings``."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from gatekit import Kit, Unavailable

TTL = 5.0
logger = logging.getLogger("storage_api.settings")


class InstanceSettings:
    def __init__(self, kit: Kit) -> None:
        self.kit = kit
        self._held: dict[str, Any] | None = None
        self._until = 0.0

    def forget(self) -> None:
        self._until = 0.0

    async def read(self) -> dict[str, Any]:
        """``{project_name, settings, auth}``. Empty settings when idhub cannot be reached and nothing was read yet."""
        if self._held is not None and self._until > time.monotonic():
            return self._held
        try:
            held = await self._read()
        except (httpx.HTTPError, ValueError, KeyError, Unavailable) as exc:
            if self._held is None:
                logger.warning("the instance settings could not be read: %s", exc)
                return {"project_name": "", "settings": {}, "auth": {}}
            logger.warning("could not refresh the instance settings; using the last ones: %s", exc)
            held = self._held
        self._held, self._until = held, time.monotonic() + TTL
        return held

    async def _read(self) -> dict[str, Any]:
        reply = await self.kit.http.get("/platform/v1/settings")
        reply.raise_for_status()
        body = reply.json()
        return {
            "project_name": body.get("project_name") or "",
            "settings": body.get("settings") or {},
            "auth": body.get("auth") or {},
        }

    async def project_limits(self) -> dict[str, Any]:
        held = await self.read()
        return dict((held.get("auth") or {}).get("project_limits") or (held.get("settings") or {}).get("project_limits") or {})
