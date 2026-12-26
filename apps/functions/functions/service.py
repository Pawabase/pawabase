"""What every part of the service shares."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import httpx
from gatekit import GateSettings, Kit
from sillo import HttpContext

from functions.runtime import Runtime
from functions.settings import Settings
from functions.store import Store

STATE_KEY = "functions"


class Functions:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, runner: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key))
        self.store = Store(settings.data, settings.secret, keep_runs=settings.keep_runs)
        self.runtime = Runtime(settings, transport=runner)
        self._working: set[asyncio.Task[Any]] = set()

    def address(self, name: str) -> str:
        return f"{(self.settings.project_url or 'http://localhost').rstrip('/')}/functions/v1/{name}"

    async def head(self, code: str, method: str, url: str, path: str, headers: dict[str, str], user: dict[str, Any] | None) -> dict[str, Any]:
        env = {"PAWABASE_URL": self.settings.project_url, "PAWABASE_KEY": self.settings.publishable_key, "PAWABASE_PROJECT": self.settings.project_ref,
               **await self.store.values()}
        return {"code": code, "env": env, "user": user, "method": method, "url": url, "path": path or "/", "headers": headers}

    def later(self, work: Coroutine[Any, Any, Any]) -> None:
        """Do *work* after the answer went out."""
        task = asyncio.create_task(work)
        self._working.add(task)
        task.add_done_callback(self._working.discard)

    async def close(self) -> None:
        await asyncio.gather(*self._working, return_exceptions=True)
        await self.runtime.stop()
        await self.kit.close()
        self.store.close()


def service_of(ctx: HttpContext) -> Functions:
    return ctx.base_app.state[STATE_KEY]
