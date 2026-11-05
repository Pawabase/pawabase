"""The providers behind the gateway, all through pydantic_ai: one place that turns a connected provider into a model.

Everything about talking to a provider (its wire format, tool calling, streaming, retries) belongs to pydantic_ai. What stays
here is what Pawabase decides: which pydantic_ai model serves which provider kind, and how a provider's failure reads to the
person calling. Requests go through the platform's own HTTP client so timeouts and outbound rules stay in one place.

Each provider's SDK takes seconds to import, so a server only loads the ones its environments actually use.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.settings import ModelSettings

from pawabase_server.ai.catalog import PROVIDERS, base_url

CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 120.0
TIMEOUT = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
ANTHROPIC_VERSION = "2023-06-01"

Usage = dict[str, int]


class ProviderError(Exception):
    """The provider refused or failed. ``status`` is what the gateway answers with; ``retryable`` says a fallback is worth trying."""

    def __init__(self, status: int, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retryable = retryable


def _settings(params: dict[str, Any] | None, retries: bool) -> ModelSettings | None:
    wanted: dict[str, Any] = {
        k: v
        for k, v in (params or {}).items()
        if k in ("temperature", "max_tokens", "top_p") and v is not None
    }
    if not retries:
        wanted["max_retries"] = 0
    return ModelSettings(**wanted) if wanted else None


def chat_model(
    kind: str,
    upstream: str,
    *,
    address: str,
    custom_address: str,
    key: str,
    client: httpx.AsyncClient,
    client2: Any = None,
    params: dict[str, Any] | None = None,
    retries: bool = True,
) -> Any:
    """The pydantic_ai model for one provider's chat model. ``custom_address`` is only what someone typed in; each SDK knows its own default.

    With a fallback to go to, ``retries`` is off: the SDK shouldn't sit retrying what the next model could answer now.
    """
    settings = _settings(params, retries)
    extra = {"base_url": custom_address} if custom_address else {}
    if kind == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(
            upstream,
            provider=AnthropicProvider(api_key=key, http_client=client2, **extra),
            settings=settings,
        )
    if kind == "gemini":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        return GoogleModel(
            upstream,
            provider=GoogleProvider(api_key=key, http_client=client, **extra),
            settings=settings,
        )
    if kind == "mistral":
        from pydantic_ai.models.mistral import MistralModel
        from pydantic_ai.providers.mistral import MistralProvider

        return MistralModel(
            upstream,
            provider=MistralProvider(api_key=key, http_client=client, **extra),
            settings=settings,
        )
    if kind == "xai":
        from pydantic_ai.models.xai import XaiModel
        from pydantic_ai.providers.xai import XaiProvider

        # xAI's SDK speaks gRPC to its own host, so there is no address or HTTP client to hand it.
        return XaiModel(upstream, provider=XaiProvider(api_key=key), settings=settings)
    if kind == "groq":
        from pydantic_ai.models.groq import GroqModel
        from pydantic_ai.providers.groq import GroqProvider

        return GroqModel(
            upstream,
            provider=GroqProvider(api_key=key, http_client=client, **extra),
            settings=settings,
        )
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # Keyless local servers still need something in the header; they ignore it.
    return OpenAIChatModel(
        upstream,
        provider=OpenAIProvider(base_url=address, api_key=key or "unused", http_client=client),
        settings=settings,
    )


def embedding_model(
    kind: str,
    upstream: str,
    *,
    address: str,
    custom_address: str,
    key: str,
    client: httpx.AsyncClient,
) -> Any:
    if kind in ("anthropic", "xai"):
        raise ProviderError(
            400, f"{'Anthropic' if kind == 'anthropic' else 'xAI'} doesn't offer embedding models"
        )
    if kind == "gemini":
        from pydantic_ai.embeddings.google import GoogleEmbeddingModel
        from pydantic_ai.providers.google import GoogleProvider

        extra = {"base_url": custom_address} if custom_address else {}
        return GoogleEmbeddingModel(
            upstream, provider=GoogleProvider(api_key=key, http_client=client, **extra)
        )
    from pydantic_ai.embeddings.openai import OpenAIEmbeddingModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # Every other provider here speaks OpenAI's embeddings format at its own address.
    return OpenAIEmbeddingModel(
        upstream,
        provider=OpenAIProvider(base_url=address, api_key=key or "unused", http_client=client),
    )


#: The providers whose images pydantic_ai can make directly.
IMAGE_KINDS = ("openai", "gemini")


def image_model(
    kind: str,
    upstream: str,
    *,
    address: str,
    custom_address: str,
    key: str,
    client: httpx.AsyncClient,
) -> Any:
    """pydantic_ai's direct image model for one provider: GPT Image on OpenAI, Imagen and Gemini image models on Google."""
    if kind == "gemini":
        from pydantic_ai.images.google import GoogleImageGenerationModel
        from pydantic_ai.providers.google import GoogleProvider

        extra = {"base_url": custom_address} if custom_address else {}
        return GoogleImageGenerationModel(
            upstream, provider=GoogleProvider(api_key=key, http_client=client, **extra)
        )
    if kind == "openai":
        from pydantic_ai.images.openai import OpenAIImageGenerationModel
        from pydantic_ai.providers.openai import OpenAIProvider

        return OpenAIImageGenerationModel(
            upstream, provider=OpenAIProvider(base_url=address, api_key=key, http_client=client)
        )
    raise ProviderError(400, "images can be made with an OpenAI or Google Gemini provider")


def _detail(body: Any) -> str:
    """Only the provider's own ``message`` is kept, so nothing else it sent back can leak through."""
    if isinstance(body, (str, bytes)):
        try:
            body = json.loads(body)
        except ValueError:
            return ""
    if not isinstance(body, dict):
        return ""
    error = body.get("error", body)
    if isinstance(error, dict):
        return str(error.get("message") or error.get("detail") or body.get("message") or "")[:200]
    return str(error)[:200]


def from_status(status: int, body: Any) -> ProviderError:
    detail = _detail(body)
    message = f"the provider answered {status}" + (f": {detail}" if detail else "")
    # A provider's 401 is the environment's key being wrong, which is a gateway problem to the caller.
    answered = (
        502 if status in (401, 403) else status if status in (400, 404, 413, 422, 429) else 502
    )
    return ProviderError(answered, message, retryable=status in (408, 429) or status >= 500)


def refusal(error: BaseException) -> ProviderError:
    """How a failure from pydantic_ai reads to whoever called the gateway."""
    if isinstance(error, ProviderError):
        return error
    if isinstance(error, ExceptionGroup):
        return refusal(error.exceptions[-1])
    if isinstance(error, ModelHTTPError):
        return from_status(error.status_code, error.body)
    if isinstance(error, TimeoutError) or "Timeout" in type(error).__name__:
        return ProviderError(504, "the provider did not answer in time", retryable=True)
    if isinstance(error, ModelAPIError):
        return ProviderError(502, "the provider could not be reached", retryable=True)
    # It answered, but not with something a chat model should say.
    return ProviderError(
        502, "the provider sent an answer that couldn't be understood", retryable=True
    )


def _headers(kind: str, key: str) -> dict[str, str]:
    if PROVIDERS[kind]["style"] == "anthropic":
        return {
            "x-api-key": key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
    headers = {"content-type": "application/json"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    return headers


def _failure(response: httpx.Response, body: bytes) -> ProviderError:
    return from_status(response.status_code, body)


def _unreachable(error: Exception) -> ProviderError:
    if isinstance(error, httpx.TimeoutException):
        return ProviderError(504, "the provider did not answer in time", retryable=True)
    return ProviderError(502, "the provider could not be reached", retryable=True)


def address_of(kind: str, given: str = "") -> str:
    return base_url(kind, given)


# ── listing models ──────────────────────────────────────────────────────────

#: Ids that an OpenAI-style ``/models`` list returns but that are neither chat nor embedding models.
_NOT_TEXT = (
    "whisper",
    "tts",
    "dall-e",
    "image",
    "audio",
    "moderation",
    "realtime",
    "transcribe",
    "sora",
    "davinci",
    "babbage",
)


def _guess_kind(model_id: str) -> str:
    return "embedding" if "embed" in model_id.lower() else "chat"


async def list_models(
    client: httpx.AsyncClient, kind: str, address: str, key: str
) -> list[dict[str, Any]]:
    """The models the provider says this key can use: ``[{"id", "kind", "label"}]``, chat and embedding only, sorted."""
    style = PROVIDERS[kind]["style"]
    url = f"{address}/v1/models" if style == "anthropic" else f"{address}/models"
    try:
        response = await client.get(
            url,
            headers=_headers(kind, key),
            params={"limit": 200} if style == "anthropic" else None,
            timeout=httpx.Timeout(20.0, connect=CONNECT_TIMEOUT),
        )
    except httpx.HTTPError as error:
        raise _unreachable(error) from error
    if response.status_code >= 400:
        raise _failure(response, response.content)
    try:
        rows = response.json().get("data") or []
    except (ValueError, AttributeError) as error:
        raise ProviderError(502, "the provider sent a model list that is not JSON") from error
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        model_id = str(row["id"]).removeprefix("models/")
        if kind == "openai" and any(word in model_id.lower() for word in _NOT_TEXT):
            continue
        out[model_id] = {
            "id": model_id,
            "kind": _guess_kind(model_id),
            "label": str(row.get("display_name") or ""),
        }
    return sorted(out.values(), key=lambda m: (m["kind"], m["id"]))
