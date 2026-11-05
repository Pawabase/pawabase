"""Talking to model providers.

Every caller of the gateway speaks OpenAI's chat-completions and embeddings formats. ``openai``-style providers get the request nearly as it
came; Anthropic's Messages API is translated in both directions, including streaming and tool calls. A failure is a :class:`ProviderError`
whose message is safe to show: it names the status and the provider's own short error text, and never echoes a prompt.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from pawabase_server.ai.catalog import PROVIDERS, base_url

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 4096
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 120.0
TIMEOUT = httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT)
#: Request fields passed to an OpenAI-style provider. Anything else is dropped rather than forwarded blindly.
OPENAI_FIELDS = (
    "messages",
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "stop",
    "n",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "response_format",
    "logprobs",
    "top_logprobs",
    "user",
    "reasoning_effort",
)
STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
}


class ProviderError(Exception):
    """The provider refused or failed. ``status`` is what the gateway answers with; ``retryable`` says a fallback model may help."""

    def __init__(self, status: int, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retryable = retryable


Usage = dict[str, int]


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
    """A provider's error as a short message. Only the provider's ``message`` field is kept, and trimmed."""
    detail = ""
    try:
        data = json.loads(body)
        error = data.get("error", data) if isinstance(data, dict) else {}
        detail = (
            str(error.get("message") or error.get("detail") or "")
            if isinstance(error, dict)
            else str(error)
        )
    except ValueError:
        detail = ""
    status = response.status_code
    message = f"the provider answered {status}" + (f": {detail[:200]}" if detail else "")
    # A provider's 401 is the environment's key being wrong, which is a gateway problem to the caller (502), not their own.
    answered = (
        502 if status in (401, 403) else status if status in (400, 404, 413, 422, 429) else 502
    )
    return ProviderError(answered, message, retryable=status in (408, 429) or status >= 500)


def _unreachable(error: Exception) -> ProviderError:
    if isinstance(error, httpx.TimeoutException):
        return ProviderError(504, "the provider did not answer in time", retryable=True)
    return ProviderError(502, "the provider could not be reached", retryable=True)


async def _read(response: httpx.Response) -> bytes:
    return b"".join([chunk async for chunk in response.aiter_bytes()])


# ── chat ────────────────────────────────────────────────────────────────────


async def chat(
    client: httpx.AsyncClient,
    kind: str,
    address: str,
    key: str,
    upstream: str,
    body: dict[str, Any],
) -> tuple[dict[str, Any], Usage]:
    """One non-streaming chat completion, in OpenAI's shape, and the tokens it used."""
    style = PROVIDERS[kind]["style"]
    if style == "anthropic":
        url, payload = f"{address}/v1/messages", to_anthropic(upstream, body)
    else:
        url, payload = f"{address}/chat/completions", _openai_payload(upstream, body)
    try:
        response = await client.post(
            url, headers=_headers(kind, key), json=payload, timeout=TIMEOUT
        )
    except httpx.HTTPError as error:
        raise _unreachable(error) from error
    if response.status_code >= 400:
        raise _failure(response, response.content)
    try:
        data = response.json()
    except ValueError as error:
        raise ProviderError(
            502, "the provider sent an answer that is not JSON", retryable=True
        ) from error
    if style == "anthropic":
        data = from_anthropic(data, upstream)
    usage = data.get("usage") or {}
    return data, {
        "input": int(usage.get("prompt_tokens") or 0),
        "output": int(usage.get("completion_tokens") or 0),
    }


async def chat_stream(
    client: httpx.AsyncClient,
    kind: str,
    address: str,
    key: str,
    upstream: str,
    body: dict[str, Any],
    usage: Usage,
) -> AsyncIterator[bytes]:
    """A streaming chat completion as OpenAI server-sent-event lines. ``usage`` is filled in as the provider reports tokens.

    The provider is contacted before the first byte is yielded, so a refusal surfaces as a :class:`ProviderError` the caller can turn into
    a proper status; only a failure partway through becomes an ``error`` event in the stream.
    """
    style = PROVIDERS[kind]["style"]
    if style == "anthropic":
        url, payload = f"{address}/v1/messages", {**to_anthropic(upstream, body), "stream": True}
    else:
        payload = {**_openai_payload(upstream, body), "stream": True}
        if kind == "openai":
            payload["stream_options"] = {"include_usage": True}
        url = f"{address}/chat/completions"
    request = client.build_request(
        "POST", url, headers=_headers(kind, key), json=payload, timeout=TIMEOUT
    )
    try:
        response = await client.send(request, stream=True)
    except httpx.HTTPError as error:
        raise _unreachable(error) from error
    if response.status_code >= 400:
        try:
            raise _failure(response, await _read(response))
        finally:
            await response.aclose()
    return _relay(response, style, upstream, usage)


async def _relay(
    response: httpx.Response, style: str, upstream: str, usage: Usage
) -> AsyncIterator[bytes]:
    try:
        if style == "anthropic":
            async for chunk in _anthropic_events(response, upstream, usage):
                yield chunk
            return
        async for line in response.aiter_lines():
            if not line:
                continue
            yield (line + "\n\n").encode()
            if line.startswith("data:") and "[DONE]" not in line:
                try:
                    found = json.loads(line[5:]).get("usage")
                except ValueError:
                    continue
                if found:
                    usage["input"] = int(found.get("prompt_tokens") or 0)
                    usage["output"] = int(found.get("completion_tokens") or 0)
    except httpx.HTTPError:
        yield _sse(
            {"error": {"message": "the provider stopped answering", "type": "provider_error"}}
        )
    finally:
        await response.aclose()


def _openai_payload(upstream: str, body: dict[str, Any]) -> dict[str, Any]:
    payload = {k: body[k] for k in OPENAI_FIELDS if k in body}
    payload["model"] = upstream
    return payload


def _sse(data: Any) -> bytes:
    return f"data: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


# ── Anthropic ───────────────────────────────────────────────────────────────


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
            else:
                raise ProviderError(400, "only text content is supported for this provider")
        return "".join(parts)
    return "" if content is None else str(content)


def to_anthropic(upstream: str, body: dict[str, Any]) -> dict[str, Any]:
    """An OpenAI chat request as an Anthropic Messages request."""
    system: list[str] = []
    messages: list[dict[str, Any]] = []
    for message in body.get("messages") or []:
        role = message.get("role")
        if role in ("system", "developer"):
            system.append(_text_of(message.get("content")))
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            text = _text_of(message.get("content"))
            if text:
                blocks.append({"type": "text", "text": text})
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    arguments = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id"),
                        "name": function.get("name"),
                        "input": arguments,
                    }
                )
            messages.append({"role": "assistant", "content": blocks or ""})
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id"),
                "content": _text_of(message.get("content")),
            }
            if (
                messages
                and messages[-1]["role"] == "user"
                and isinstance(messages[-1]["content"], list)
            ):
                messages[-1]["content"].append(block)
            else:
                messages.append({"role": "user", "content": [block]})
        else:
            messages.append({"role": "user", "content": _text_of(message.get("content"))})
    payload: dict[str, Any] = {
        "model": upstream,
        "messages": messages,
        "max_tokens": body.get("max_completion_tokens")
        or body.get("max_tokens")
        or DEFAULT_MAX_TOKENS,
    }
    if system:
        payload["system"] = "\n\n".join(s for s in system if s)
    for name in ("temperature", "top_p"):
        if body.get(name) is not None:
            payload[name] = body[name]
    stop = body.get("stop")
    if stop:
        payload["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
    tools = body.get("tools") or []
    if tools:
        payload["tools"] = [
            {
                "name": (tool.get("function") or {}).get("name"),
                "description": (tool.get("function") or {}).get("description", ""),
                "input_schema": (tool.get("function") or {}).get("parameters")
                or {"type": "object", "properties": {}},
            }
            for tool in tools
            if tool.get("type") == "function"
        ]
        choice = body.get("tool_choice")
        if choice == "required":
            payload["tool_choice"] = {"type": "any"}
        elif choice == "none":
            payload.pop("tools")
        elif isinstance(choice, dict) and choice.get("function"):
            payload["tool_choice"] = {"type": "tool", "name": choice["function"].get("name")}
        elif choice == "auto":
            payload["tool_choice"] = {"type": "auto"}
    return payload


def from_anthropic(data: dict[str, Any], upstream: str) -> dict[str, Any]:
    """An Anthropic message as an OpenAI chat completion."""
    text, calls = [], []
    for block in data.get("content") or []:
        if block.get("type") == "text":
            text.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            calls.append(
                {
                    "id": block.get("id"),
                    "type": "function",
                    "function": {
                        "name": block.get("name"),
                        "arguments": json.dumps(block.get("input") or {}),
                    },
                }
            )
    message: dict[str, Any] = {"role": "assistant", "content": "".join(text) or None}
    if calls:
        message["tool_calls"] = calls
    usage = data.get("usage") or {}
    prompt, completion = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    return {
        "id": data.get("id") or f"chatcmpl-{secrets.token_hex(8)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": data.get("model") or upstream,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": STOP_REASONS.get(data.get("stop_reason") or "", "stop"),
            }
        ],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }


async def _anthropic_events(
    response: httpx.Response, upstream: str, usage: Usage
) -> AsyncIterator[bytes]:
    """Anthropic's event stream as OpenAI chunks."""
    ident = f"chatcmpl-{secrets.token_hex(8)}"
    created = int(time.time())
    model = upstream
    tool_index = -1
    finish = "stop"

    def chunk(delta: dict[str, Any], reason: str | None = None) -> bytes:
        return _sse(
            {
                "id": ident,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
            }
        )

    event = ""
    async for line in response.aiter_lines():
        if line.startswith("event:"):
            event = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        try:
            data = json.loads(line[5:])
        except ValueError:
            continue
        if event == "message_start":
            message = data.get("message") or {}
            model = message.get("model") or model
            usage["input"] = int((message.get("usage") or {}).get("input_tokens") or 0)
            yield chunk({"role": "assistant", "content": ""})
        elif event == "content_block_start":
            block = data.get("content_block") or {}
            if block.get("type") == "tool_use":
                tool_index += 1
                yield chunk(
                    {
                        "tool_calls": [
                            {
                                "index": tool_index,
                                "id": block.get("id"),
                                "type": "function",
                                "function": {"name": block.get("name"), "arguments": ""},
                            }
                        ]
                    }
                )
        elif event == "content_block_delta":
            delta = data.get("delta") or {}
            if delta.get("type") == "text_delta":
                yield chunk({"content": delta.get("text", "")})
            elif delta.get("type") == "input_json_delta":
                yield chunk(
                    {
                        "tool_calls": [
                            {
                                "index": tool_index,
                                "function": {"arguments": delta.get("partial_json", "")},
                            }
                        ]
                    }
                )
        elif event == "message_delta":
            finish = STOP_REASONS.get((data.get("delta") or {}).get("stop_reason") or "", "stop")
            usage["output"] = int((data.get("usage") or {}).get("output_tokens") or 0)
        elif event == "error":
            yield _sse(
                {
                    "error": {
                        "message": str((data.get("error") or {}).get("message", "provider error"))[
                            :200
                        ],
                        "type": "provider_error",
                    }
                }
            )
            return
    yield chunk({}, finish)
    yield _sse(
        {
            "id": ident,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [],
            "usage": {
                "prompt_tokens": usage.get("input", 0),
                "completion_tokens": usage.get("output", 0),
                "total_tokens": usage.get("input", 0) + usage.get("output", 0),
            },
        }
    )
    yield b"data: [DONE]\n\n"


# ── embeddings ──────────────────────────────────────────────────────────────


async def embed(
    client: httpx.AsyncClient,
    kind: str,
    address: str,
    key: str,
    upstream: str,
    inputs: list[str],
    dimensions: int | None = None,
) -> tuple[list[list[float]], Usage]:
    """Vectors for *inputs*, in order, and the tokens used."""
    if PROVIDERS[kind]["style"] == "anthropic":
        raise ProviderError(400, "this provider has no embedding models")
    payload: dict[str, Any] = {"model": upstream, "input": inputs, "encoding_format": "float"}
    if dimensions and kind == "openai":
        payload["dimensions"] = dimensions
    try:
        response = await client.post(
            f"{address}/embeddings", headers=_headers(kind, key), json=payload, timeout=TIMEOUT
        )
    except httpx.HTTPError as error:
        raise _unreachable(error) from error
    if response.status_code >= 400:
        raise _failure(response, response.content)
    try:
        data = response.json()
        rows = sorted(data["data"], key=lambda row: row.get("index", 0))
        vectors = [[float(x) for x in row["embedding"]] for row in rows]
    except (ValueError, KeyError, TypeError) as error:
        raise ProviderError(
            502, "the provider sent embeddings in a shape the gateway does not understand"
        ) from error
    if len(vectors) != len(inputs):
        raise ProviderError(502, "the provider returned the wrong number of embeddings")
    usage = data.get("usage") or {}
    tokens = int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
    return vectors, {"input": tokens, "output": 0}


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
