"""The AI gateway on the management plane: connect providers, expose models, try them, and see what they cost."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from tortoise.exceptions import IntegrityError
from tortoise.functions import Avg, Count, Sum

from mindr.container import Mindr
from mindr.gateway import catalog
from mindr.gateway.gateway import Gateway, GatewayError
from mindr.gateway.models import AiModel, AiProvider, AiRequest
from mindr.gateway.providers import ProviderError
from mindr.platform.manage import MANAGE, audit, get_environment

NAME = r"^[a-z][a-z0-9_-]{0,62}$"
_NAME = re.compile(NAME)


class ProviderBody(BaseModel):
    name: str = Field(pattern=NAME)
    kind: str
    base_url: str = Field(default="", max_length=500)
    #: The provider's API key. Sealed on arrival and never returned.
    key: str = Field(default="", max_length=2000)


class ProviderUpdate(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    key: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None


class ModelBody(BaseModel):
    alias: str = Field(pattern=NAME)
    provider: str
    upstream: str = Field(min_length=1, max_length=200)
    kind: str = "chat"
    description: str = Field(default="", max_length=300)
    policy: Any = "service"
    params: dict[str, Any] = Field(default_factory=dict)
    dimensions: int | None = Field(default=None, ge=1, le=16000)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    fallback: str | None = Field(default=None, pattern=NAME)
    enabled: bool = True


class ModelUpdate(BaseModel):
    provider: str | None = None
    upstream: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=300)
    policy: Any = None
    params: dict[str, Any] | None = None
    dimensions: int | None = Field(default=None, ge=1, le=16000)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    fallback: str | None = Field(default=None, max_length=63)
    enabled: bool | None = None


class SearchBody(BaseModel):
    text: str | None = Field(default=None, max_length=8000)
    vector: list[float] | None = Field(default=None, max_length=16000)
    field: str | None = None
    metric: str = "cosine"
    limit: int = Field(default=10, ge=1, le=100)


class TryBody(BaseModel):
    messages: list[dict[str, Any]] | None = None
    input: list[str] | None = None
    max_tokens: int | None = Field(default=64, ge=1, le=4096)
    temperature: float | None = Field(default=None, ge=0, le=2)


#: ``params`` a model may default. Anything else is refused so a typo does not silently do nothing.
PARAM_KEYS = {
    "system",
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "stop",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "reasoning_effort",
    "response_format",
}


def _provider_view(row: AiProvider, models: int = 0) -> dict[str, Any]:
    info = catalog.PROVIDERS.get(row.kind, {})
    return {
        "id": str(row.id),
        "name": row.name,
        "kind": row.kind,
        "label": info.get("label", row.kind),
        "base_url": row.base_url,
        "has_key": bool(row.key_ciphertext),
        "enabled": row.enabled,
        "models": models,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _model_view(row: AiModel, provider: AiProvider | None = None) -> dict[str, Any]:
    provider = provider or row.provider
    return {
        "id": str(row.id),
        "alias": row.alias,
        "provider": provider.name,
        "provider_kind": provider.kind,
        "upstream": row.upstream,
        "kind": row.kind,
        "description": row.description,
        "policy": row.policy,
        "params": row.params or {},
        "dimensions": row.dimensions,
        "input_price": row.input_price,
        "output_price": row.output_price,
        "fallback": row.fallback,
        "enabled": row.enabled,
    }


def _check_params(params: dict[str, Any]) -> None:
    unknown = sorted(set(params) - PARAM_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown model setting(s): {', '.join(unknown)}. Allowed: {', '.join(sorted(PARAM_KEYS))}",
        )


def register(r: Router, platform: Mindr) -> None:
    base = "/envs/{env}/ai"
    gateway: Gateway = platform.ai

    async def provider_or_404(env: str, name: str) -> AiProvider:
        row = await AiProvider.get_or_none(env=env, name=name)
        if row is None:
            raise HTTPException(status_code=404, detail="no such provider")
        return row

    async def model_or_404(env: str, alias: str) -> AiModel:
        row = await AiModel.filter(env=env, alias=alias).select_related("provider").first()
        if row is None:
            raise HTTPException(status_code=404, detail="no such model")
        return row

    @r.get(f"{base}/catalog", auth=MANAGE, tags=["ai"], summary="Providers that can be connected")
    async def providers_catalog(ctx: HttpContext, env: str):
        return {"data": catalog.describe()}

    # ── providers ────────────────────────────────────────────────────────

    @r.get(f"{base}/providers", auth=MANAGE, tags=["ai"], summary="Connected providers")
    async def list_providers(ctx: HttpContext, env: str):
        await get_environment(env)
        rows = await AiProvider.filter(env=env)
        counts = {str(p.id): await AiModel.filter(provider=p).count() for p in rows}
        return {"data": [_provider_view(p, counts[str(p.id)]) for p in rows]}

    @r.post(
        f"{base}/providers",
        auth=MANAGE,
        tags=["ai"],
        request_model=ProviderBody,
        summary="Connect a provider",
    )
    async def add_provider(ctx: HttpContext, env: str, body: ProviderBody):
        await get_environment(env)
        info = catalog.PROVIDERS.get(body.kind)
        if info is None:
            raise HTTPException(
                status_code=422, detail=f"kind must be one of {', '.join(catalog.provider_kinds())}"
            )
        if info["needs_base_url"] and not body.base_url.strip():
            raise HTTPException(
                status_code=422, detail="this provider needs the address of the server"
            )
        if body.base_url and not re.match(r"^https?://[^\s]+$", body.base_url):
            raise HTTPException(
                status_code=422, detail="the address must start with http:// or https://"
            )
        if not body.key and body.kind != "openai_compatible":
            raise HTTPException(status_code=422, detail="this provider needs an API key")
        try:
            row = await AiProvider.create(
                env=env,
                name=body.name,
                kind=body.kind,
                base_url=body.base_url.strip().rstrip("/"),
                key_ciphertext=platform.box.seal(body.key, env) if body.key else "",
            )
        except IntegrityError as error:
            raise HTTPException(
                status_code=409, detail=f"a provider named {body.name!r} already exists"
            ) from error
        await audit(ctx, "ai.provider_added", env=env, target=body.name)
        return created(_provider_view(row))

    @r.patch(
        f"{base}/providers/{{name}}",
        auth=MANAGE,
        tags=["ai"],
        request_model=ProviderUpdate,
        summary="Change a provider",
    )
    async def update_provider(ctx: HttpContext, env: str, name: str, body: ProviderUpdate):
        row = await provider_or_404(env, name)
        if body.base_url is not None:
            if body.base_url and not re.match(r"^https?://[^\s]+$", body.base_url):
                raise HTTPException(
                    status_code=422, detail="the address must start with http:// or https://"
                )
            row.base_url = body.base_url.strip().rstrip("/")
        if body.key:
            row.key_ciphertext = platform.box.seal(body.key, env)
        if body.enabled is not None:
            row.enabled = body.enabled
        await row.save()
        await audit(ctx, "ai.provider_updated", env=env, target=name)
        return _provider_view(row, await AiModel.filter(provider=row).count())

    @r.delete(
        f"{base}/providers/{{name}}",
        auth=MANAGE,
        tags=["ai"],
        summary="Disconnect a provider and its models",
    )
    async def delete_provider(ctx: HttpContext, env: str, name: str):
        row = await provider_or_404(env, name)
        await row.delete()
        await audit(ctx, "ai.provider_removed", env=env, target=name)
        return no_content()

    @r.get(
        f"{base}/providers/{{name}}/models",
        auth=MANAGE,
        tags=["ai"],
        summary="The models a connected provider offers (asked live, with the catalog's suggestions as a fallback)",
    )
    async def provider_models(ctx: HttpContext, env: str, name: str):
        row = await provider_or_404(env, name)
        suggestions = [
            {
                "id": m["upstream"],
                "kind": m["kind"],
                "label": "",
                **({"dimensions": m["dimensions"]} if m.get("dimensions") else {}),
            }
            for m in catalog.PROVIDERS[row.kind]["models"]
        ]
        by_id = {m["id"]: m for m in suggestions}
        try:
            live = await gateway.available(row)
        except (GatewayError, ProviderError) as error:
            return {"data": suggestions, "source": "catalog", "error": error.message}
        for model in live:
            if model["id"] in by_id and by_id[model["id"]].get("dimensions"):
                model["dimensions"] = by_id[model["id"]]["dimensions"]
        return {"data": live, "source": "provider", "error": None}

    # ── models ───────────────────────────────────────────────────────────

    @r.get(f"{base}/models", auth=MANAGE, tags=["ai"], summary="Models this environment exposes")
    async def list_models(ctx: HttpContext, env: str):
        await get_environment(env)
        rows = await AiModel.filter(env=env).select_related("provider")
        return {"data": [_model_view(m) for m in rows]}

    @r.post(
        f"{base}/models",
        auth=MANAGE,
        tags=["ai"],
        request_model=ModelBody,
        summary="Expose a model",
    )
    async def add_model(ctx: HttpContext, env: str, body: ModelBody):
        provider = await provider_or_404(env, body.provider)
        if body.kind not in catalog.KINDS:
            raise HTTPException(status_code=422, detail="kind must be chat or embedding")
        if body.kind not in catalog.PROVIDERS[provider.kind]["kinds"]:
            raise HTTPException(
                status_code=422, detail=f"{provider.name} does not offer {body.kind} models"
            )
        _check_params(body.params)
        if body.fallback and body.fallback == body.alias:
            raise HTTPException(status_code=422, detail="a model cannot fall back to itself")
        if body.kind == "embedding" and not body.dimensions:
            suggested = next(
                (
                    m.get("dimensions")
                    for m in catalog.PROVIDERS[provider.kind]["models"]
                    if m["upstream"] == body.upstream
                ),
                None,
            )
            body.dimensions = suggested
        try:
            row = await AiModel.create(
                env=env,
                provider=provider,
                alias=body.alias,
                upstream=body.upstream,
                kind=body.kind,
                description=body.description,
                policy=body.policy,
                params=body.params,
                dimensions=body.dimensions,
                input_price=body.input_price,
                output_price=body.output_price,
                fallback=body.fallback,
                enabled=body.enabled,
            )
        except IntegrityError as error:
            raise HTTPException(
                status_code=409, detail=f"a model named {body.alias!r} already exists"
            ) from error
        await audit(ctx, "ai.model_added", env=env, target=body.alias)
        return created(_model_view(row, provider))

    @r.patch(
        f"{base}/models/{{alias}}",
        auth=MANAGE,
        tags=["ai"],
        request_model=ModelUpdate,
        summary="Change a model",
    )
    async def update_model(ctx: HttpContext, env: str, alias: str, body: ModelUpdate):
        row = await model_or_404(env, alias)
        given = body.model_fields_set
        if body.provider is not None:
            provider = await provider_or_404(env, body.provider)
            if row.kind not in catalog.PROVIDERS[provider.kind]["kinds"]:
                raise HTTPException(
                    status_code=422, detail=f"{provider.name} does not offer {row.kind} models"
                )
            row.provider = provider
        if body.params is not None:
            _check_params(body.params)
            row.params = body.params
        for name in ("upstream", "description", "policy", "enabled"):
            value = getattr(body, name)
            if value is not None:
                setattr(row, name, value)
        for name in ("dimensions", "input_price", "output_price"):
            if name in given:
                setattr(row, name, getattr(body, name))
        if "fallback" in given:
            if body.fallback and body.fallback == alias:
                raise HTTPException(status_code=422, detail="a model cannot fall back to itself")
            row.fallback = body.fallback or None
        await row.save()
        await audit(ctx, "ai.model_updated", env=env, target=alias)
        return _model_view(await model_or_404(env, alias))

    @r.delete(f"{base}/models/{{alias}}", auth=MANAGE, tags=["ai"], summary="Stop exposing a model")
    async def delete_model(ctx: HttpContext, env: str, alias: str):
        row = await model_or_404(env, alias)
        await row.delete()
        await audit(ctx, "ai.model_removed", env=env, target=alias)
        return no_content()

    @r.post(
        f"{base}/models/{{alias}}/try",
        auth=MANAGE,
        tags=["ai"],
        request_model=TryBody,
        summary="Send one request to a model (the playground)",
    )
    async def try_model(ctx: HttpContext, env: str, alias: str, body: TryBody):
        row = await model_or_404(env, alias)
        started = time.perf_counter()
        try:
            if row.kind == "embedding":
                texts = body.input or ["Pawabase"]
                vectors, usage = await gateway.embed(
                    env, alias, texts, actor="studio", source="studio"
                )
                return {
                    "kind": "embedding",
                    "dimensions": len(vectors[0]) if vectors else 0,
                    "sample": vectors[0][:8] if vectors else [],
                    "usage": usage,
                    "ms": int((time.perf_counter() - started) * 1000),
                }
            messages = body.messages or [
                {"role": "user", "content": "Reply with the single word: ready"}
            ]
            result = await gateway.chat(
                env,
                alias,
                {
                    "messages": messages,
                    "max_tokens": body.max_tokens,
                    **({"temperature": body.temperature} if body.temperature is not None else {}),
                },
                actor="studio",
                source="studio",
            )
            choice = (result.get("choices") or [{}])[0]
            return {
                "kind": "chat",
                "text": (choice.get("message") or {}).get("content"),
                "finish_reason": choice.get("finish_reason"),
                "usage": result.get("usage"),
                "ms": int((time.perf_counter() - started) * 1000),
            }
        except (GatewayError, ProviderError) as error:
            return {"kind": row.kind, "error": error.message, "status": error.status}

    @r.get(
        f"{base}/vectors",
        auth=MANAGE,
        tags=["ai"],
        summary="Vector fields and how many records have one",
    )
    async def vectors(ctx: HttpContext, env: str):
        await get_environment(env)
        state = await platform.state(env)
        tables = await state.tables()
        out = []
        for name, spec in tables.specs.items():
            fields = [f for f in spec.field_map.values() if f.get("type") == "vector"]
            resource = tables.resources.get(name)
            if not fields or "knowledge" in ((resource.tags if resource is not None else None) or []):
                continue
            total = None
            try:
                if platform.data is not None:
                    page = await platform.data.list(env, name, limit=1)
                else:
                    page = await platform.services.request("GET", f"/rest/v1/{name}", env=env, params={"per_page": 1}, service="tablo")
                total = page.get("total") if isinstance(page, dict) else None
            except Exception:  # the table has not been created yet
                total = None
            for field in fields:
                missing = None
                if total is not None:
                    try:
                        if platform.data is not None:
                            empty = await platform.data.list(env, name, limit=10_000)
                            missing = sum(1 for row in empty.get("data") or [] if row.get(field["name"]) is None)
                        else:
                            empty = await platform.services.request(
                                "GET", f"/rest/v1/{name}", env=env, params={"per_page": 1, f"filter[{field['name']}]": "is.null"}, service="tablo"
                            )
                            missing = empty.get("total") if isinstance(empty, dict) else None
                    except Exception:
                        missing = None
                out.append(
                    {
                        "resource": name,
                        "field": field["name"],
                        "dimensions": field.get("dimensions"),
                        "embed": field.get("embed"),
                        "rows": total,
                        "missing": missing,
                    }
                )
        return {"data": out}

    @r.post(
        f"{base}/search/{{resource}}",
        auth=MANAGE,
        tags=["ai"],
        request_model=SearchBody,
        summary="Search a resource by meaning (what Studio's vector search tab uses)",
    )
    async def search(ctx: HttpContext, env: str, resource: str, body: SearchBody):
        from mindr.platform.services import ServiceError

        if (body.text is None) == (body.vector is None):
            raise HTTPException(status_code=422, detail="send either text or vector")
        try:
            vector = body.vector
            if vector is None and body.text:
                from mindr.gateway import embedding

                spec = (await (await platform.state(env)).tables()).specs.get(resource)
                fields = embedding.embedded_fields(spec) if spec is not None else []
                model = (fields[0].get("embed") or {}).get("model") if fields else "embed"
                vector = (await embedding.embed_texts(platform, env, model, [body.text], source="query"))[0]
            if platform.data is not None:
                found = {"data": await platform.data.search(env, resource, query=body.text, vector=vector, field=body.field, limit=body.limit)}
            else:
                found = await platform.services.request(
                    "POST",
                    "/internal/v1/search",
                    env=env,
                    json={"env": env, "resource": resource, "query": body.text, "vector": vector, "field": body.field, "limit": body.limit},
                    service="tablo",
                )
        except ServiceError as error:
            raise HTTPException(status_code=error.status or 422, detail=error.message) from error
        rows = [item.get("record", item) for item in (found.get("data") or [])]
        return {"data": rows, "count": len(rows)}

    @r.post(
        f"{base}/backfill/{{resource}}",
        auth=MANAGE,
        tags=["ai"],
        summary="Embed the records of a resource that have no vector yet",
    )
    async def backfill(ctx: HttpContext, env: str, resource: str):
        """One batch per call (up to 200 records): call again while ``embedded`` is above zero."""
        from mindr.gateway import embedding
        from mindr.platform.services import ServiceError

        limit = max(1, min(int(ctx.query_params.get("limit", 100)), 200))
        state = await platform.state(env)
        tables = await state.tables()
        spec = tables.specs.get(resource)
        if spec is None:
            raise HTTPException(status_code=404, detail="no such resource")
        fields = embedding.embedded_fields(spec)
        if not fields:
            raise HTTPException(
                status_code=422, detail=f"{resource} has no vector field with an embed model"
            )
        embedded = skipped = remaining = 0
        for field in fields:
            try:
                if platform.data is not None:
                    page = await platform.data.list(env, resource, limit=limit)
                    page["data"] = [row for row in page.get("data") or [] if row.get(field["name"]) is None]
                else:
                    page = await platform.services.request(
                        "GET",
                        f"/rest/v1/{resource}",
                        env=env,
                        params={"per_page": limit, f"filter[{field['name']}]": "is.null"},
                        service="tablo",
                    )
            except ServiceError as error:
                raise HTTPException(status_code=404, detail="no such resource") from error
            jobs = []
            for row in page.get("data") or []:
                text = embedding.text_of(field, row)
                if text:
                    jobs.append((row[spec.primary_key], text))
                else:
                    skipped += 1
            if jobs:
                vectors = await embedding.embed_texts(
                    platform, env, field["embed"]["model"], [t for _, t in jobs], source="backfill"
                )
                for (record_id, _), vector in zip(jobs, vectors, strict=True):
                    embedding.check_width(field, vector)
                    if platform.data is not None:
                        await platform.data.update(env, resource, record_id, {field["name"]: vector})
                    else:
                        await platform.services.request(
                            "PATCH", f"/rest/v1/{resource}/{record_id}", env=env, json={field["name"]: vector}, service="tablo"
                        )
                embedded += len(jobs)
            if platform.data is not None:
                left = await platform.data.list(env, resource, limit=10_000)
                remaining += sum(1 for row in left.get("data") or [] if row.get(field["name"]) is None)
            else:
                left = await platform.services.request(
                    "GET",
                    f"/rest/v1/{resource}",
                    env=env,
                    params={"per_page": 1, f"filter[{field['name']}]": "is.null"},
                    service="tablo",
                )
                remaining += int((left.get("total") if isinstance(left, dict) else 0) or 0)
        return {"embedded": embedded, "skipped_empty": skipped, "remaining": remaining}

    # ── usage ────────────────────────────────────────────────────────────

    @r.get(f"{base}/usage", auth=MANAGE, tags=["ai"], summary="What the gateway did over a period")
    async def usage(ctx: HttpContext, env: str):
        days = max(1, min(int(ctx.query_params.get("days", 7)), 90))
        since = datetime.now(UTC) - timedelta(days=days)
        rows = AiRequest.filter(env=env, created_at__gte=since)
        totals = await rows.annotate(
            calls=Count("id"),
            tin=Sum("input_tokens"),
            tout=Sum("output_tokens"),
            cost_sum=Sum("cost"),
            ms=Avg("latency_ms"),
        ).values("calls", "tin", "tout", "cost_sum", "ms")
        failed = await AiRequest.filter(env=env, created_at__gte=since, ok=False).count()
        per_model = (
            await rows.annotate(
                calls=Count("id"),
                tin=Sum("input_tokens"),
                tout=Sum("output_tokens"),
                cost_sum=Sum("cost"),
                ms=Avg("latency_ms"),
            )
            .group_by("alias")
            .values("alias", "calls", "tin", "tout", "cost_sum", "ms")
        )
        total = totals[0] if totals else {}
        return {
            "days": days,
            "calls": int(total.get("calls") or 0),
            "failed": failed,
            "input_tokens": int(total.get("tin") or 0),
            "output_tokens": int(total.get("tout") or 0),
            "cost": round(float(total.get("cost_sum") or 0), 6),
            "avg_latency_ms": int(total.get("ms") or 0),
            "models": [
                {
                    "alias": m["alias"],
                    "calls": int(m["calls"] or 0),
                    "input_tokens": int(m["tin"] or 0),
                    "output_tokens": int(m["tout"] or 0),
                    "cost": round(float(m["cost_sum"] or 0), 6),
                    "avg_latency_ms": int(m["ms"] or 0),
                }
                for m in per_model
            ],
        }

    @r.get(f"{base}/requests", auth=MANAGE, tags=["ai"], summary="Recent gateway calls")
    async def requests(ctx: HttpContext, env: str):
        limit = max(1, min(int(ctx.query_params.get("limit", 50)), 200))
        query = AiRequest.filter(env=env)
        if ctx.query_params.get("alias"):
            query = query.filter(alias=ctx.query_params["alias"])
        if ctx.query_params.get("failed") == "true":
            query = query.filter(ok=False)
        rows = await query.order_by("-id").limit(limit)
        return {
            "data": [
                {
                    "id": str(x.id),
                    "alias": x.alias,
                    "provider": x.provider,
                    "upstream": x.upstream,
                    "kind": x.kind,
                    "status": x.status,
                    "ok": x.ok,
                    "latency_ms": x.latency_ms,
                    "input_tokens": x.input_tokens,
                    "output_tokens": x.output_tokens,
                    "cost": x.cost,
                    "error": x.error,
                    "actor": x.actor,
                    "source": x.source,
                    "at": x.created_at.isoformat() if x.created_at else None,
                }
                for x in rows
            ]
        }
