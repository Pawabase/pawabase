"""The instance's settings, as kessi keeps them: project name, request-edge settings and auth, including plan limits."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from gatekit import Kit, Unavailable
from sillo.exceptions import HTTPException

TTL = 2.0


@dataclass
class InstanceSettings:
    project_name: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    auth: dict[str, Any] = field(default_factory=dict)

    @property
    def limits(self) -> dict[str, Any]:
        """The plan limits set on the instance. Absent means unlimited."""
        return dict((self.auth or {}).get("project_limits") or (self.settings or {}).get("project_limits") or {})

    @property
    def paused(self) -> bool:
        return bool((self.settings.get("maintenance") or {}).get("paused"))


class SettingsCache:
    def __init__(self, kit: Kit) -> None:
        self.kit = kit
        self._held: tuple[float, InstanceSettings] | None = None

    async def get(self) -> InstanceSettings:
        """The instance's settings. The last answer is used while kessi does not answer."""
        if self._held is not None and time.monotonic() - self._held[0] < TTL:
            return self._held[1]
        try:
            found = await self._from_kessi()
        except (httpx.HTTPError, ValueError) as exc:
            if self._held is not None:
                return self._held[1]
            raise Unavailable(str(exc)) from exc
        if found is None:
            raise HTTPException(status_code=503, detail="the instance's settings could not be read")
        self._held = (time.monotonic(), found)
        return found

    def forget(self) -> None:
        self._held = None

    async def _from_kessi(self) -> InstanceSettings | None:
        reply = await self.kit.http.get("/platform/v1/settings")
        if reply.status_code == 404:
            return None
        reply.raise_for_status()
        row = reply.json()
        return InstanceSettings(row.get("project_name") or "", row.get("settings") or {}, row.get("auth") or {})
