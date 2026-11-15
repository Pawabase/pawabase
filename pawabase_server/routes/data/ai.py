"""``/ai/v1``: the AI gateway's public API, in OpenAI's formats.

An app points any OpenAI-compatible client at ``<your api>/ai/v1`` with its Pawabase key, and asks for a model by the alias the environment
gave it. Who may use each model is that model's policy (servers only by default); the provider's own key never leaves the server.
"""

from __future__ import annotations

import json
import time
from typing import Any

from sillo import HttpContext, Router
from sillo import json as json_response
from sillo.responses import StreamingResponse

from pawabase_server.ai.gateway import GatewayError
from pawabase_server.ai.providers import ProviderError
from pawabase_server.core.context import require_context
from pawabase_server.db.models import AiModel
from pawabase_server.platform import Platform
from pawabase_server.policies import build_policy_context
from pawabase_server.projects.features import FeatureLocked, is_locked
from pawabase_server.routes.data import agents as agent_routes

MAX_BODY = 4 * 1024 * 1024


def _error(status: int, message: str, code: str = "error") -> Any:
    kind = "invalid_request_error" if status < 500 else "api_error"
    return json_response(
        {"error": {"message": message, "type": kind, "code": code}}, status_code=status
    )


async def _body(ctx: HttpContext) -> dict[str, Any]:
    raw = await ctx.body
    if len(raw or b"") > MAX_BODY:
        raise GatewayError(413, "the request is too large", "too_large")
    try:
        data = json.loads(raw) if raw and raw.strip() else None
    except ValueError as error:
        raise GatewayError(400, "the body must be JSON", "bad_json") from error
    if not isinstance(data, dict):
        raise GatewayError(400, "the body must be a JSON object", "bad_json")
    return data


def register(app: Any, platform: Platform) -> None:
    router = Router(prefix="/ai/v1", tags=["ai"])
    gateway = platform.ai

    async def allowed(
        ctx: HttpContext, state: Any, model: AiModel
    ) -> tuple[bool, str, dict[str, Any]]:
        policy_context = build_policy_context(ctx)
        decision = await state.engine.check(model.policy or "service", policy_context)
        return bool(decision), decision.reason, policy_context

    async def authorise(ctx: HttpContext, alias: str, kind: str):
        context = require_context(ctx)
        state = await platform.state_for(context)
        if is_locked(state.project_limits, "ai"):
            raise GatewayError(403, FeatureLocked("ai").message, "plan_feature")
        model, _ = await gateway.resolve(context.env, alias, kind)
        ok, reason, policy_context = await allowed(ctx, state, model)
        if not ok:
            if not policy_context["auth"]["authenticated"] and not policy_context["credential"].get(
                "is_service"
            ):
                raise GatewayError(401, "sign in to use this model", "unauthenticated")
            raise GatewayError(403, reason or "you may not use this model", "forbidden")
        auth = policy_context["auth"]
        actor = str(auth.get("user_id") or policy_context["credential"].get("key_id") or "")
        return context.env, actor

    @router.get("/models", summary="Models this caller may use")
    async def models(ctx: HttpContext):
        context = require_context(ctx)
        state = await platform.state_for(context)
        out = []
        for model in await AiModel.filter(env=context.env, enabled=True).order_by("alias"):
            if (await allowed(ctx, state, model))[0]:
                item = {
                    "id": model.alias,
                    "object": "model",
                    "kind": model.kind,
                    "description": model.description,
                }
                if model.kind == "embedding" and model.dimensions:
                    item["dimensions"] = model.dimensions
                out.append(item)
        return {"object": "list", "data": out}

    @router.post("/chat/completions", summary="Chat completion (OpenAI-compatible)")
    async def chat(ctx: HttpContext):
        try:
            body = await _body(ctx)
            alias = str(body.get("model") or "")
            if not alias:
                raise GatewayError(422, "model is required", "bad_request")
            env, actor = await authorise(ctx, alias, "chat")
            if body.get("stream"):
                stream = await gateway.chat_stream(env, alias, body, actor=actor)
                return StreamingResponse(
                    stream,
                    headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
                    content_type="text/event-stream",
                )
            return await gateway.chat(env, alias, body, actor=actor)
        except GatewayError as error:
            return _error(error.status, error.message, error.code)
        except ProviderError as error:
            return _error(error.status, error.message, "provider_error")

    @router.post("/embeddings", summary="Embeddings (OpenAI-compatible)")
    async def embeddings(ctx: HttpContext):
        try:
            body = await _body(ctx)
            alias = str(body.get("model") or "")
            inputs = body.get("input")
            if not alias:
                raise GatewayError(422, "model is required", "bad_request")
            if isinstance(inputs, str):
                inputs = [inputs]
            if (
                not isinstance(inputs, list)
                or not all(isinstance(t, str) for t in inputs)
                or not inputs
            ):
                raise GatewayError(
                    422, "input must be a string or a list of strings", "bad_request"
                )
            env, actor = await authorise(ctx, alias, "embedding")
            vectors, usage = await gateway.embed(env, alias, inputs, actor=actor)
            return {
                "object": "list",
                "model": alias,
                "created": int(time.time()),
                "data": [
                    {"object": "embedding", "index": i, "embedding": vector}
                    for i, vector in enumerate(vectors)
                ],
                "usage": {"prompt_tokens": usage["input"], "total_tokens": usage["input"]},
            }
        except GatewayError as error:
            return _error(error.status, error.message, error.code)
        except ProviderError as error:
            return _error(error.status, error.message, "provider_error")

    agent_routes.add_routes(router, platform)
    app.mount_router(router)
