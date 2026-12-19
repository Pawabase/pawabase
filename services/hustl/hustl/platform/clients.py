"""Every call hustl makes to the other services of the instance, in one place: tests answer them with one fake transport.

A service hustl calls gets hustl's own secret key and the environment's name. That key passes every policy, so a flow is trusted with what
it does; one that must hold to a caller's rights says so with ``policy.check`` or ``auth.require``.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx
from rows import DataUnavailable, MemoryData, PostgresData

from hustl.platform.errors import ServiceError
from hustl.settings import Settings

#: The most rows tablo hands out in one page.
PAGE = 200


def _message(response: httpx.Response) -> tuple[str, str | None]:
    """What a refusal says, and its code, whichever of the instance's error shapes it uses."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:500] or f"HTTP {response.status_code}", None
    if isinstance(body, str):
        return body, None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):  # OpenAI's shape
            return str(error.get("message") or error), error.get("code")
        detail = body.get("message") or body.get("detail") or error
        if isinstance(detail, dict):
            detail = detail.get("message") or detail
        return str(detail or body)[:500], error if isinstance(error, str) else None
    return str(body)[:500], None


def _segment(value: Any) -> str:
    return quote(str(value), safe="")


class Services:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None, data: Any = None) -> None:
        self.settings = settings
        self.http = httpx.AsyncClient(timeout=30, transport=transport)
        self.data = data if data is not None else (PostgresData(settings.data_url) if settings.data_url else MemoryData())

    async def close(self) -> None:
        await self.http.aclose()
        await self.data.close()

    async def call(self, service: str, method: str, path: str, *, env: str, headers: Mapping[str, str] | None = None, **kwargs: Any) -> httpx.Response:
        """The answer, whatever its status. Raises :class:`ServiceError` when there is none."""
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        try:
            return await self.http.request(method, url, headers={"apikey": self.settings.service_key, "x-environment": env, **(headers or {})}, **kwargs)
        except httpx.HTTPError as exc:
            raise ServiceError(service, f"{service} could not be reached: {type(exc).__name__}", status=503, code="service_unavailable") from exc

    async def ask(self, service: str, method: str, path: str, *, env: str, code: str | None = None, missing: bool = False, **kwargs: Any) -> Any:
        """The JSON of a successful answer. With *missing*, a 404 is ``None``. With *code*, a refusal keeps its status under that code."""
        response = await self.call(service, method, path, env=env, **kwargs)
        if missing and response.status_code == 404:
            return None
        if response.status_code >= 400:
            message, _ = _message(response)
            status = response.status_code if code else 500
            raise ServiceError(service, message, upstream=response.status_code, status=status, code=code or "block_failed")
        return response.json() if response.content else None

    # ── kessi ────────────────────────────────────────────────────────────

    async def environment(self, env: str) -> dict[str, Any] | None:
        return await self.ask("kessi", "GET", f"/platform/v1/envs/{_segment(env)}", env=env, missing=True)

    async def environments(self, env: str) -> list[dict[str, Any]]:
        answer = await self.ask("kessi", "GET", "/platform/v1/envs", env=env)
        return answer["data"] if isinstance(answer, dict) else answer

    async def user(self, env: str, user_id: str) -> dict[str, Any] | None:
        return await self.ask("kessi", "GET", f"/admin/v1/envs/{_segment(env)}/users/{_segment(user_id)}", env=env, missing=True)

    # ── resource tables (Postgres) ───────────────────────────────────────

    async def resources(self, env: str) -> list[dict[str, Any]]:
        try:
            return await self.data.resources(env)
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def schemas(self, env: str) -> dict[str, list[dict[str, Any]]]:
        try:
            return await self.data.schemas(env)
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def records(self, env: str, resource: str, *, filters: Mapping[str, Any], sort: str | None, limit: int, offset: int) -> dict[str, Any]:
        try:
            found = await self.data.list(env, resource, filters=dict(filters), sort=sort, limit=limit, offset=offset)
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc
        except KeyError as exc:
            raise ServiceError("data", f"no resource {resource!r}", status=404, code="not_found") from exc
        return {"data": found["data"], "total": found["total"], "limit": limit, "offset": offset}

    async def record(self, env: str, resource: str, key: str, record_id: Any) -> dict[str, Any] | None:
        found = await self.records(env, resource, filters={key: record_id}, sort=None, limit=1, offset=0)
        return found["data"][0] if found["data"] else None

    async def create_record(self, env: str, resource: str, data: Mapping[str, Any]) -> dict[str, Any]:
        try:
            return await self.data.create(env, resource, dict(data))
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def update_record(self, env: str, resource: str, record_id: Any, data: Mapping[str, Any]) -> dict[str, Any] | None:
        try:
            return await self.data.update(env, resource, record_id, dict(data))
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def delete_record(self, env: str, resource: str, record_id: Any) -> bool:
        try:
            return await self.data.delete(env, resource, record_id) is not None
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def transaction(self, env: str, operations: list[dict[str, Any]], *, actor: str | None) -> list[Any]:
        """Writes that happen together or not at all: ``{"op": create|update|delete|increment, "resource", "id", "data"}``."""
        try:
            return await self.data.transaction(env, operations)
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc

    async def sql(self, env: str, sql: str, params: list[Any], *, timeout: float) -> list[dict[str, Any]]:
        try:
            answer = await self.data.sql(env, sql, params, write=False)
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc
        rows, columns = answer["rows"], answer["columns"]
        return [row if isinstance(row, dict) else dict(zip(columns, row, strict=False)) for row in rows]

    async def search(self, env: str, resource: str, **query: Any) -> list[dict[str, Any]]:
        vector = query.get("vector")
        if vector is None and query.get("query"):
            embedded = await self.embed(env, "embed", [str(query["query"])])
            vector = (embedded.get("vectors") or [None])[0]
        try:
            found = await self.data.search(
                env, resource, query=query.get("query"), vector=vector, field=query.get("field"),
                limit=int(query.get("limit") or 10), filter=query.get("filter"),
            )
        except DataUnavailable as exc:
            raise ServiceError("data", str(exc), status=503, code="service_unavailable") from exc
        return [{**item["record"], "distance": item["distance"] if "distance" in item else 1 - item["score"]} for item in found]

    # ── binx ─────────────────────────────────────────────────────────────

    @staticmethod
    def _object(bucket: str, key: str) -> str:
        return f"{_segment(bucket)}/{quote(key, safe='/')}"

    async def put_object(self, env: str, bucket: str, key: str, content: bytes, content_type: str) -> dict[str, Any]:
        headers = {"content-type": content_type or "application/octet-stream"}
        response = await self.call("binx", "PUT", f"/storage/v1/object/{self._object(bucket, key)}", env=env, content=content, headers=headers, timeout=120)
        self._storage(response)
        stored = response.json()
        return {"bucket": bucket, "key": stored.get("key", key), "size": stored.get("size", len(content)), "content_type": stored.get("content_type", content_type), "url": stored.get("url")}

    async def get_object(self, env: str, bucket: str, key: str, limit: int) -> bytes:
        response = await self.call("binx", "GET", f"/storage/v1/object/{self._object(bucket, key)}", env=env, timeout=120)
        self._storage(response)
        if len(response.content) > limit:
            raise ServiceError("binx", f"the file is larger than {limit} bytes")
        return response.content

    async def sign_object(self, env: str, bucket: str, key: str, method: str, expires_in: int) -> str:
        response = await self.call("binx", "POST", f"/storage/v1/sign/{self._object(bucket, key)}", env=env, json={"method": method, "expires_in": expires_in})
        self._storage(response)
        return response.json()["url"]

    async def delete_object(self, env: str, bucket: str, key: str) -> bool:
        response = await self.call("binx", "DELETE", f"/storage/v1/object/{self._object(bucket, key)}", env=env)
        if response.status_code == 404:
            return False
        self._storage(response)
        return True

    @staticmethod
    def _storage(response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        message, _ = _message(response)
        status, code = {403: (403, "storage_forbidden"), 400: (422, "file_refused"), 413: (422, "file_refused"), 422: (422, "file_refused")}.get(
            response.status_code, (500, "block_failed")
        )
        raise ServiceError("binx", message, upstream=response.status_code, status=status, code=code)

    # ── pingr, nesto ─────────────────────────────────────────────────────

    async def publish(self, env: str, channel: str, event: str, payload: Any) -> dict[str, Any]:
        return await self.ask("pingr", "POST", "/internal/v1/publish", env=env, json={"env": env, "channel": channel, "event": event, "payload": payload})

    async def send_mail(self, env: str, message: dict[str, Any]) -> dict[str, Any]:
        return await self.ask("nesto", "POST", "/mail/v1/send", env=env, json={"env": env, **{k: v for k, v in message.items() if v is not None}})

    async def secret(self, env: str, name: str) -> str | None:
        found = await self.ask("nesto", "GET", f"/env/v1/secrets/{_segment(name)}/value", env=env, missing=True)
        return None if found is None else found["value"]

    async def version(self, env: str, name: str) -> dict[str, Any] | None:
        """A released API version's frozen definitions."""
        return await self.ask("nesto", "GET", f"/internal/v1/versions/{_segment(name)}", env=env, params={"env": env}, missing=True)

    async def integration_hook(self, env: str, slug: str, body: bytes, headers: Mapping[str, str]) -> httpx.Response:
        """Hand a call to nesto, which answers 404 when no integration installed there owns the slug."""
        payload = {"env": env, "body": base64.b64encode(body).decode(), "headers": dict(headers)}
        return await self.call("nesto", "POST", f"/internal/v1/integrations/{_segment(slug)}/hook", env=env, json=payload)

    # ── mindr ────────────────────────────────────────────────────────────

    async def chat(self, env: str, model: str, body: Mapping[str, Any]) -> dict[str, Any]:
        return await self.ask("mindr", "POST", "/ai/v1/chat/completions", env=env, json={**body, "model": model}, code="ai_error", timeout=300)

    async def embed(self, env: str, model: str, texts: list[str]) -> dict[str, Any]:
        answer = await self.ask("mindr", "POST", "/ai/v1/embeddings", env=env, json={"model": model, "input": texts}, code="ai_error", timeout=120)
        vectors = [item["embedding"] for item in sorted(answer["data"], key=lambda item: item.get("index", 0))]
        return {"vectors": vectors, "usage": answer.get("usage")}

    async def run_agent(self, env: str, agent: str, body: Mapping[str, Any]) -> dict[str, Any]:
        return await self.ask("mindr", "POST", f"/agents/{_segment(agent)}/runs", env=env, json=dict(body), code="agent_error", timeout=900)

    async def search_knowledge(self, env: str, base: str, query: str, limit: int) -> list[dict[str, Any]]:
        answer = await self.ask("mindr", "POST", f"/ai/v1/knowledge/{_segment(base)}/search", env=env, json={"query": query, "limit": limit}, code="knowledge_error")
        return answer["data"]

    async def add_knowledge(self, env: str, base: str, body: Mapping[str, Any]) -> dict[str, Any]:
        return await self.ask("mindr", "POST", f"/ai/v1/knowledge/{_segment(base)}/documents", env=env, json=dict(body), code="knowledge_error", timeout=120)
