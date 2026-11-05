"""The gateway: turn an alias an app asks for into a call to the right provider, and keep a record of it.

Apps never hold a provider's key. They ask for an alias (``chat``, ``embed``); the environment decides which provider and model answers,
what it may cost, who may ask, and what to fall back to. Every call is logged with its tokens, latency and cost, and never with its content.

Server-side features (auto-embeddings, flow blocks) call :meth:`Gateway.embed` and :meth:`Gateway.chat` directly: the caller's permission
to the data was checked where the data is, and the gateway's own policy applies to what apps ask for over HTTP.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from pawabase_server.ai import providers
from pawabase_server.ai.catalog import PROVIDERS
from pawabase_server.ai.providers import ProviderError, Usage
from pawabase_server.db.models import AiModel, AiProvider, AiRequest
from pawabase_server.infra.outbound import OutboundRefused, check_target

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

logger = logging.getLogger("pawabase.ai")

MAX_FALLBACKS = 2
#: Inputs per provider call, and in all, for one embedding request.
EMBED_BATCH = 64
MAX_EMBED_INPUTS = 2048
MAX_EMBED_CHARS = 400_000
MAX_MESSAGES = 500


class GatewayError(Exception):
    """A request the gateway refuses: an unknown alias, a disabled model, a body that does not fit."""

    def __init__(self, status: int, message: str, code: str = "ai_error") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def cost_of(model: AiModel, usage: Usage) -> float:
    return round(
        (
            usage.get("input", 0) * (model.input_price or 0)
            + usage.get("output", 0) * (model.output_price or 0)
        )
        / 1_000_000,
        8,
    )


class Gateway:
    def __init__(self, platform: Platform) -> None:
        self.platform = platform

    # ── lookup ───────────────────────────────────────────────────────────

    async def resolve(self, env: str, alias: str, kind: str) -> tuple[AiModel, AiProvider]:
        model = await AiModel.filter(env=env, alias=alias).select_related("provider").first()
        if model is None or not model.enabled:
            raise GatewayError(404, f"no model named {alias!r}", "model_not_found")
        if model.kind != kind:
            raise GatewayError(
                400, f"{alias!r} is a {model.kind} model, not a {kind} model", "wrong_kind"
            )
        provider = model.provider
        if not provider.enabled:
            raise GatewayError(
                503, f"the provider behind {alias!r} is switched off", "provider_off"
            )
        return model, provider

    async def _address(self, provider: AiProvider) -> str:
        address = providers.address_of(provider.kind, provider.base_url)
        if not address:
            raise GatewayError(503, f"{provider.name} has no address", "provider_address")
        if provider.kind == "openai_compatible":
            settings = self.platform.settings
            try:
                await asyncio.to_thread(
                    check_target,
                    address,
                    allow_private=settings.app_env in ("local", "testing"),
                    allow_hosts=[h for h in settings.outbound_allow_hosts.split(",") if h.strip()],
                )
            except OutboundRefused as error:
                raise GatewayError(503, f"{provider.name}: {error}", "provider_address") from error
        return address

    def _key(self, provider: AiProvider) -> str:
        if not provider.key_ciphertext:
            return ""
        try:
            return self.platform.box.open(provider.key_ciphertext, provider.env)
        except Exception as error:  # a key sealed under another master key
            raise GatewayError(
                503, f"{provider.name}'s key cannot be read; set it again", "provider_key"
            ) from error

    async def available(self, provider: AiProvider) -> list[dict[str, Any]]:
        """The models the provider offers this environment's key. Raises :class:`ProviderError` when it cannot say."""
        return await providers.list_models(
            self.platform.outbound,
            provider.kind,
            await self._address(provider),
            self._key(provider),
        )

    # ── logging ──────────────────────────────────────────────────────────

    async def record(
        self,
        env: str,
        alias: str,
        model: AiModel | None,
        provider: AiProvider | None,
        kind: str,
        started: float,
        usage: Usage,
        *,
        status: int = 200,
        error: str = "",
        actor: str = "",
        source: str = "api",
    ) -> None:
        try:
            await AiRequest.create(
                env=env,
                alias=alias,
                provider=provider.name if provider else "",
                upstream=model.upstream if model else "",
                kind=kind,
                status=status,
                ok=status < 400,
                latency_ms=int((time.perf_counter() - started) * 1000),
                input_tokens=usage.get("input", 0),
                output_tokens=usage.get("output", 0),
                cost=cost_of(model, usage) if model else 0.0,
                error=error[:200],
                actor=actor[:120],
                source=source,
            )
        except Exception:  # a log must never fail the call it describes
            logger.warning("could not record an AI request", exc_info=True)

    # ── chat ─────────────────────────────────────────────────────────────

    def prepare(self, model: AiModel, body: dict[str, Any]) -> dict[str, Any]:
        """The request with the model's defaults under it: its system prompt first, and any parameter the caller left out."""
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise GatewayError(422, "messages must be a non-empty list", "bad_request")
        if len(messages) > MAX_MESSAGES:
            raise GatewayError(422, f"at most {MAX_MESSAGES} messages", "bad_request")
        params = dict(model.params or {})
        system = params.pop("system", None)
        merged = {**params, **{k: v for k, v in body.items() if v is not None}}
        if system and not any(
            m.get("role") in ("system", "developer") for m in messages if isinstance(m, dict)
        ):
            merged["messages"] = [{"role": "system", "content": str(system)}, *messages]
        return merged

    async def chat(
        self,
        env: str,
        alias: str,
        body: dict[str, Any],
        *,
        actor: str = "",
        source: str = "api",
        _depth: int = 0,
    ) -> dict[str, Any]:
        """One chat completion, in OpenAI's shape."""
        started = time.perf_counter()
        model, provider = await self.resolve(env, alias, "chat")
        request = self.prepare(model, body)
        try:
            result, usage = await providers.chat(
                self.platform.outbound,
                provider.kind,
                await self._address(provider),
                self._key(provider),
                model.upstream,
                request,
            )
        except ProviderError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "chat",
                started,
                {},
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            if error.retryable and model.fallback and _depth < MAX_FALLBACKS:
                return await self.chat(
                    env, model.fallback, body, actor=actor, source=source, _depth=_depth + 1
                )
            raise
        except GatewayError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "chat",
                started,
                {},
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            raise
        result["model"] = alias
        await self.record(
            env, alias, model, provider, "chat", started, usage, actor=actor, source=source
        )
        return result

    async def chat_stream(
        self,
        env: str,
        alias: str,
        body: dict[str, Any],
        *,
        actor: str = "",
        source: str = "api",
        _depth: int = 0,
    ) -> AsyncIterator[bytes]:
        """A streaming chat completion as server-sent events. Errors before the first byte are raised; the call is logged when the stream ends."""
        started = time.perf_counter()
        model, provider = await self.resolve(env, alias, "chat")
        request = self.prepare(model, body)
        usage: Usage = {}
        try:
            stream = await providers.chat_stream(
                self.platform.outbound,
                provider.kind,
                await self._address(provider),
                self._key(provider),
                model.upstream,
                request,
                usage,
            )
        except ProviderError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "chat",
                started,
                {},
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            if error.retryable and model.fallback and _depth < MAX_FALLBACKS:
                return await self.chat_stream(
                    env, model.fallback, body, actor=actor, source=source, _depth=_depth + 1
                )
            raise
        except GatewayError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "chat",
                started,
                {},
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            raise

        async def relay() -> AsyncIterator[bytes]:
            ok = True
            try:
                async for chunk in stream:
                    yield chunk
            except BaseException:
                ok = False
                raise
            finally:
                await self.record(
                    env,
                    alias,
                    model,
                    provider,
                    "chat",
                    started,
                    usage,
                    status=200 if ok else 499,
                    error="" if ok else "the client went away",
                    actor=actor,
                    source=source,
                )

        return relay()

    # ── embeddings ───────────────────────────────────────────────────────

    async def embed(
        self,
        env: str,
        alias: str,
        texts: list[str],
        *,
        actor: str = "",
        source: str = "api",
        _depth: int = 0,
    ) -> tuple[list[list[float]], Usage]:
        """A vector for each of *texts*, in order, and the tokens used."""
        if not texts:
            return [], {"input": 0, "output": 0}
        if len(texts) > MAX_EMBED_INPUTS or sum(len(t) for t in texts) > MAX_EMBED_CHARS:
            raise GatewayError(413, "too much text for one embedding request", "too_large")
        started = time.perf_counter()
        model, provider = await self.resolve(env, alias, "embedding")
        vectors: list[list[float]] = []
        total: Usage = {"input": 0, "output": 0}
        try:
            address, key = await self._address(provider), self._key(provider)
            for start in range(0, len(texts), EMBED_BATCH):
                got, used = await providers.embed(
                    self.platform.outbound,
                    provider.kind,
                    address,
                    key,
                    model.upstream,
                    texts[start : start + EMBED_BATCH],
                    model.dimensions,
                )
                vectors.extend(got)
                total["input"] += used["input"]
        except ProviderError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "embedding",
                started,
                total,
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            if error.retryable and model.fallback and _depth < MAX_FALLBACKS:
                return await self.embed(
                    env, model.fallback, texts, actor=actor, source=source, _depth=_depth + 1
                )
            raise
        except GatewayError as error:
            await self.record(
                env,
                alias,
                model,
                provider,
                "embedding",
                started,
                total,
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            raise
        await self.record(
            env, alias, model, provider, "embedding", started, total, actor=actor, source=source
        )
        return vectors, total


def provider_kinds_for(kind: str) -> list[str]:
    """The provider kinds that serve a model kind."""
    return [name for name, info in PROVIDERS.items() if kind in info["kinds"]]
