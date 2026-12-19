"""What kessi asks nesto, which keeps the instance's request log and mail log.

Contract (secret key, ``x-pawabase-env``)::

    GET  /ops/v1/requests?user=<id>&limit=&since=&before=   -> {"total": n, "data": [request rows]}
    GET  /mail/v1/templates/{name}                          -> {"status", "html", "text", ...} or 404
    POST /ops/v1/privacy/erase  {"user_id", "email"}        -> {"requests": n, "emails": n}

Without nesto (tests, a lone kessi) the request history is empty and erasure clears only kessi's own rows.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("kessi.nesto")


class Nesto:
    def __init__(self, base_url: str, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=10, transport=self.transport)

    async def requests(self, env: str, user_id: str, *, limit: int = 50, since: str | None = None, before: str | None = None) -> dict[str, Any]:
        if not self.base_url:
            return {"total": 0, "data": []}
        params = {"user": user_id, "limit": str(limit), **({"since": since} if since else {}), **({"before": before} if before else {})}
        try:
            async with self._client() as client:
                reply = await client.get("/ops/v1/requests", params=params, headers={"apikey": self.key, "x-pawabase-env": env})
            reply.raise_for_status()
            return reply.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("could not read the request log for %s: %s", user_id, exc)
            return {"total": 0, "data": []}

    async def template_ready(self, env: str, name: str) -> bool:
        """Whether mail template *name* exists and is published (or a draft that has content), so a message may use it."""
        if not self.base_url:
            return False
        try:
            async with self._client() as client:
                reply = await client.get(f"/mail/v1/templates/{name}", headers={"apikey": self.key, "x-pawabase-env": env})
            if reply.status_code != 200:
                return False
            found = reply.json()
        except (httpx.HTTPError, ValueError):
            return False
        return not (found.get("status", "published") == "draft" and not (found.get("html") or found.get("text")))

    async def erase(self, env: str, user_id: str, email: str | None) -> dict[str, int]:
        if not self.base_url:
            return {"requests": 0, "emails": 0}
        try:
            async with self._client() as client:
                reply = await client.post("/ops/v1/privacy/erase", json={"user_id": user_id, "email": email}, headers={"apikey": self.key, "x-pawabase-env": env})
            reply.raise_for_status()
            found = reply.json()
            return {"requests": int(found.get("requests", 0)), "emails": int(found.get("emails", 0))}
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("could not erase %s from the request and mail logs: %s", user_id, exc)
            return {"requests": 0, "emails": 0}
