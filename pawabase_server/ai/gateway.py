"""The gateway: turn an alias an app asks for into a pydantic_ai model for the right provider, and keep a record of every call.

Apps never hold a provider's key. They ask for an alias (``chat``, ``embed``); the environment decides which model answers,
what it may cost, who may ask, and what to fall back to. Every model call, from an app, a flow or an agent, goes through
:class:`RecordedModel`, so each one is logged with its tokens, cost and result, whoever made it.

Server-side features (auto-embeddings, flow blocks, agents) call this directly: access to the data was checked where the data
is, and the gateway's own policy applies to what apps call.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from pydantic_ai.direct import model_request, model_request_stream
from pydantic_ai.embeddings import Embedder
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.wrapper import WrapperModel

from pawabase_server.ai import providers, wire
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
#: What a provider's failure can look like coming out of pydantic_ai.
MODEL_FAILURES = (
    ModelAPIError,
    ExceptionGroup,
    TimeoutError,
    UnexpectedModelBehavior,
    ValidationError,
)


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

    # ── models ───────────────────────────────────────────────────────────

    async def model(self, env: str, alias: str, *, actor: str = "", source: str = "api") -> Any:
        """The pydantic_ai model an alias stands for: recorded, and falling back along the aliases it names."""
        chain = await self._chain(env, alias, actor=actor, source=source)
        if len(chain) == 1:
            return chain[0]
        return FallbackModel(chain[0], *chain[1:], fallback_on=_worth_retrying)

    async def _chain(self, env: str, alias: str, *, actor: str, source: str) -> list[Any]:
        model, provider = await self.resolve(env, alias, "chat")
        chain = [await self._recorded(env, model, provider, actor=actor, source=source)]
        seen = {alias}
        next_alias = model.fallback
        while next_alias and next_alias not in seen and len(chain) <= MAX_FALLBACKS:
            seen.add(next_alias)
            try:
                model, provider = await self.resolve(env, next_alias, "chat")
                chain.append(await self._recorded(env, model, provider, actor=actor, source=source))
            except GatewayError:
                logger.info("skipping fallback %s: it isn't available", next_alias)
                break
            next_alias = model.fallback
        return chain

    async def _recorded(
        self, env: str, model: AiModel, provider: AiProvider, *, actor: str, source: str
    ) -> RecordedModel:
        try:
            address, key = await self._address(provider), self._key(provider)
        except GatewayError as error:
            await self.record(
                env,
                model.alias,
                model,
                provider,
                "chat",
                time.perf_counter(),
                {},
                status=error.status,
                error=error.message,
                actor=actor,
                source=source,
            )
            raise
        upstream = providers.chat_model(
            provider.kind,
            model.upstream,
            address=address,
            custom_address=provider.base_url,
            key=key,
            client=self.platform.outbound,
            client2=self.platform.outbound2,
            params=model.params,
            retries=not model.fallback,
        )
        return RecordedModel(
            upstream,
            gateway=self,
            env=env,
            row=model,
            provider=provider,
            actor=actor,
            source=source,
        )

    async def image_model(
        self, env: str, provider_name: str, upstream: str
    ) -> tuple[AiProvider, Any]:
        """pydantic_ai's image model for one of this environment's providers, holding its key."""
        provider = await AiProvider.get_or_none(env=env, name=provider_name)
        if provider is None or not provider.enabled:
            raise GatewayError(404, f"no provider named {provider_name!r}", "provider_not_found")
        address, key = await self._address(provider), self._key(provider)
        return provider, providers.image_model(
            provider.kind,
            upstream,
            address=address,
            custom_address=provider.base_url,
            key=key,
            client=self.platform.outbound,
        )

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

    def _request(self, model: AiModel, body: dict[str, Any]) -> tuple[Any, Any, Any]:
        try:
            return wire.to_request(self.prepare(model, body))
        except wire.BadRequest as error:
            raise GatewayError(422, str(error), "bad_request") from error

    async def chat(
        self, env: str, alias: str, body: dict[str, Any], *, actor: str = "", source: str = "api"
    ) -> dict[str, Any]:
        """One chat completion, in OpenAI's shape."""
        row, _ = await self.resolve(env, alias, "chat")
        messages, settings, parameters = self._request(row, body)
        model = await self.model(env, alias, actor=actor, source=source)
        try:
            response = await model_request(
                model, messages, model_settings=settings, model_request_parameters=parameters
            )
        except MODEL_FAILURES as error:
            raise providers.refusal(error) from error
        return wire.to_response(response, alias)

    async def chat_stream(
        self, env: str, alias: str, body: dict[str, Any], *, actor: str = "", source: str = "api"
    ) -> AsyncIterator[bytes]:
        """A streaming chat completion as server-sent events. A failure before the first byte is raised; after that the stream just ends."""
        row, _ = await self.resolve(env, alias, "chat")
        messages, settings, parameters = self._request(row, body)
        model = await self.model(env, alias, actor=actor, source=source)
        opening = model_request_stream(
            model, messages, model_settings=settings, model_request_parameters=parameters
        )
        try:
            stream = await opening.__aenter__()
            events = aiter(stream)
            first = await anext(events, None)
        except MODEL_FAILURES as error:
            raise providers.refusal(error) from error

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in wire.to_chunks(stream, first, events, alias):
                    yield chunk
            finally:
                await opening.__aexit__(None, None, None)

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

        async def failed(status: int, message: str) -> None:
            await self.record(
                env,
                alias,
                model,
                provider,
                "embedding",
                started,
                total,
                status=status,
                error=message,
                actor=actor,
                source=source,
            )

        try:
            upstream = providers.embedding_model(
                provider.kind,
                model.upstream,
                address=await self._address(provider),
                custom_address=provider.base_url,
                key=self._key(provider),
                client=self.platform.outbound,
            )
            embedder = Embedder(upstream)
            settings = {"dimensions": model.dimensions} if model.dimensions else None
            for start in range(0, len(texts), EMBED_BATCH):
                result = await embedder.embed_documents(
                    texts[start : start + EMBED_BATCH], settings=settings
                )
                vectors.extend(list(vector) for vector in result.embeddings)
                total["input"] += result.usage.input_tokens or 0
        except GatewayError as error:
            await failed(error.status, error.message)
            raise
        except (ProviderError, *MODEL_FAILURES) as error:
            refused = providers.refusal(error)
            await failed(refused.status, refused.message)
            if refused.retryable and model.fallback and _depth < MAX_FALLBACKS:
                return await self.embed(
                    env, model.fallback, texts, actor=actor, source=source, _depth=_depth + 1
                )
            raise refused from error
        await self.record(
            env, alias, model, provider, "embedding", started, total, actor=actor, source=source
        )
        return vectors, total


def _worth_retrying(error: Exception) -> bool:
    return providers.refusal(error).retryable


class RecordedModel(WrapperModel):
    """A model that writes down every call it makes, and prices it at what the environment says the model costs."""

    def __init__(
        self,
        wrapped: Any,
        *,
        gateway: Gateway,
        env: str,
        row: AiModel,
        provider: AiProvider,
        actor: str,
        source: str,
    ) -> None:
        super().__init__(wrapped)
        self._gateway = gateway
        self._env = env
        self._row = row
        self._provider = provider
        self._actor = actor
        self._source = source

    def _priced(self, response: Any) -> None:
        if self._row.input_price is not None or self._row.output_price is not None:
            response.usage.cost = Decimal(str(cost_of(self._row, wire.usage_of(response))))

    async def _record(
        self, started: float, usage: Usage, *, status: int = 200, error: str = ""
    ) -> None:
        await self._gateway.record(
            self._env,
            self._row.alias,
            self._row,
            self._provider,
            "chat",
            started,
            usage,
            status=status,
            error=error,
            actor=self._actor,
            source=self._source,
        )

    async def request(
        self, messages: Any, model_settings: Any, model_request_parameters: Any
    ) -> Any:
        started = time.perf_counter()
        try:
            response = await super().request(messages, model_settings, model_request_parameters)
        except Exception as error:
            refused = providers.refusal(error)
            await self._record(started, {}, status=refused.status, error=refused.message)
            raise
        self._priced(response)
        await self._record(started, wire.usage_of(response))
        return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: Any,
        model_settings: Any,
        model_request_parameters: Any,
        run_context: Any = None,
    ) -> AsyncIterator[Any]:
        started = time.perf_counter()
        status, error_text, stream = 200, "", None
        try:
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as stream:
                yield stream
                self._priced(stream.get())
        except asyncio.CancelledError:
            status, error_text = 499, "the client went away"
            raise
        except GeneratorExit:
            status, error_text = 499, "the client went away"
            raise
        except Exception as error:
            refused = providers.refusal(error)
            status, error_text = refused.status, refused.message
            raise
        finally:
            used = wire.usage_of(stream.get()) if stream is not None else {}
            await self._record(started, used, status=status, error=error_text)


def provider_kinds_for(kind: str) -> list[str]:
    """The provider kinds that serve a model kind."""
    return [name for name, info in PROVIDERS.items() if kind in info["kinds"]]
