"""Sonar's only way into the platform: the backend agent's HTTP API, with a read key."""

from __future__ import annotations

from typing import Any

import httpx


class SonarError(Exception):
    """The backend refused or could not be reached; the message says which, in words."""


class Backend:
    """``GET /agent/v1/...`` on the backend's agent service. A read key is enough: Sonar never changes anything."""

    def __init__(
        self,
        url: str,
        key: str,
        *,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=f"{self.url}/agent/v1",
            headers={"authorization": f"Bearer {key}", "user-agent": "pawabase-sonar"},
            timeout=timeout,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v not in (None, "", [])}
        try:
            response = await self._client.get(path, params=clean)
        except httpx.HTTPError as error:
            raise SonarError(
                f"The backend at {self.url} could not be reached ({type(error).__name__})."
            ) from error
        if response.status_code == 401:
            raise SonarError(
                "The key was refused. Make a read key on the backend: make sonar-key (or pawabase-server agent key create sonar --role read)."
            )
        if response.status_code == 404:
            raise SonarError(
                response.json().get("message", "Not found.")
                if response.headers.get("content-type", "").startswith("application/json")
                else "Not found."
            )
        if response.status_code >= 400:
            try:
                message = response.json().get("message")
            except ValueError:
                message = None
            raise SonarError(message or f"The backend answered {response.status_code}.")
        return response.json()

    async def info(self) -> dict[str, Any]:
        return await self._get("/info")

    async def failures(
        self,
        *,
        minutes: int,
        after: str | None = None,
        project: str | None = None,
        env: str | None = None,
        services: list[str] | None = None,
        query: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        return await self._get(
            "/traces/failures",
            {
                "minutes": minutes,
                "after": after,
                "project": project,
                "env": env,
                "service": ",".join(services or []),
                "q": query,
                "limit": limit,
            },
        )

    async def top(
        self, *, minutes: int, project: str | None = None, env: str | None = None
    ) -> list[dict[str, Any]]:
        return (
            await self._get("/traces/top", {"minutes": minutes, "project": project, "env": env})
        )["data"]

    async def trace(self, ref: str) -> dict[str, Any]:
        return await self._get(f"/traces/{ref}")


__all__ = ["Backend", "SonarError"]
