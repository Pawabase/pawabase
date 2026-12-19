"""Pingr's reads of resource definitions and rows, from Postgres (or the store tests inject)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs

from rows import DataUnavailable

from pingr.platform.definitions import Definitions, Resource
from pingr.platform.errors import ServiceUnavailable


class TabloRefused(Exception):
    """A read the data store refused. The message is safe to show."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _filters(params: Any) -> dict[str, Any]:
    found: dict[str, Any] = {}
    items = params.items() if hasattr(params, "items") else []
    for key, raw in items:
        value = raw[0] if isinstance(raw, (list, tuple)) else raw
        if str(key).startswith("filter[") and str(key).endswith("]"):
            name, _, rest = str(key)[7:-1], "", str(value)
            op, _, wanted = rest.partition(".")
            if op in ("", "eq"):
                found[name or str(key)[7:-1]] = {"true": True, "false": False}.get(wanted, wanted)
        elif key not in ("page", "per_page", "sort", "limit", "offset", "select", "q"):
            found[str(key)] = value
    if isinstance(params, dict):
        for key, value in params.items():
            if key.startswith("filter[") and key.endswith("]"):
                name = key[7:-1]
                op, _, wanted = str(value).partition(".")
                if op in ("", "eq"):
                    found[name] = {"true": True, "false": False}.get(wanted, wanted)
    return found


class Tablo:
    def __init__(self, data: Any) -> None:
        self.data = data

    async def close(self) -> None:
        if self.data is not None:
            await self.data.close()

    async def definitions(self, env: str) -> Definitions:
        try:
            resources = {row["name"]: Resource.from_definition(row) for row in await self.data.resources(env)}
            schemas = await self.data.schemas(env)
        except DataUnavailable as exc:
            raise ServiceUnavailable("The data database could not be reached; try again shortly.") from exc
        return Definitions(resources, schemas)

    async def row(self, env: str, resource: Resource, key: Any) -> dict[str, Any] | None:
        try:
            return await self.data.get(env, resource.name, key)
        except DataUnavailable as exc:
            raise ServiceUnavailable("The data database could not be reached; try again shortly.") from exc

    async def browse(self, env: str, resource: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._list(env, resource, params)

    async def listing(self, env: str, resource: str, params: dict[str, Any], *, api_key: str, token: str | None, ip: str | None) -> dict[str, Any]:
        return await self._list(env, resource, params)

    async def _list(self, env: str, resource: str, params: dict[str, Any]) -> dict[str, Any]:
        query = params
        if isinstance(params, str):
            query = {k: v[0] for k, v in parse_qs(params).items()}
        limit = int(query.get("per_page") or query.get("limit") or 20)
        page = int(query.get("page") or 1)
        offset = int(query.get("offset") or (page - 1) * limit)
        select = [part for part in str(query.get("select") or "").split(",") if part] or None
        try:
            found = await self.data.list(
                env, resource, filters=_filters(query), sort=query.get("sort"), limit=limit, offset=offset, select=select
            )
        except DataUnavailable as exc:
            raise ServiceUnavailable("The data database could not be reached; try again shortly.") from exc
        except KeyError as exc:
            raise TabloRefused(404, f"there is no resource {resource!r}") from exc
        return {"data": found["data"], "total": found["total"], "page": page, "per_page": limit}
