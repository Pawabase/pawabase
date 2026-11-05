"""OpenAI's chat format on one side, pydantic_ai's messages on the other.

``/ai/v1`` promises OpenAI's format so any OpenAI client works against any provider. This module is only that translation:
pydantic_ai does everything about reaching the provider, including turning these messages into Anthropic's or Gemini's.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from pydantic_ai.messages import (
    BinaryContent,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    SystemPromptPart,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolCallPartDelta,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.output import OutputObjectDefinition
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition

from pawabase_server.core.ids import new_ulid

FINISH_REASONS = {
    "stop": "stop",
    "length": "length",
    "content_filter": "content_filter",
    "tool_call": "tool_calls",
    "error": "stop",
}
PLAIN_SETTINGS = (
    "temperature",
    "top_p",
    "seed",
    "presence_penalty",
    "frequency_penalty",
    "logit_bias",
    "parallel_tool_calls",
)


class BadRequest(ValueError):
    """The request can't be understood. The message is for whoever sent it."""


def _text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    raise BadRequest("message content must be text or a list of parts")


def _user_content(content: Any) -> Any:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise BadRequest("message content must be text or a list of parts")
    parts: list[Any] = []
    for part in content:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind == "text":
            parts.append(part.get("text", ""))
        elif kind == "image_url":
            url = (part.get("image_url") or {}).get("url", "")
            parts.append(
                BinaryContent.from_data_uri(url) if url.startswith("data:") else ImageUrl(url=url)
            )
        else:
            raise BadRequest(f"this model can't take {kind or 'that'} content")
    return parts


def _messages(raw: list[Any]) -> list[ModelMessage]:
    out: list[ModelMessage] = []
    waiting: list[Any] = []
    names: dict[str, str] = {}

    def flush() -> None:
        if waiting:
            out.append(ModelRequest(parts=list(waiting)))
            waiting.clear()

    for message in raw:
        if not isinstance(message, dict):
            raise BadRequest("each message must be an object")
        role = message.get("role")
        content = message.get("content")
        if role in ("system", "developer"):
            waiting.append(SystemPromptPart(content=_text(content)))
        elif role == "user":
            waiting.append(UserPromptPart(content=_user_content(content)))
        elif role == "tool":
            call_id = str(message.get("tool_call_id") or "")
            waiting.append(
                ToolReturnPart(
                    tool_name=names.get(call_id, "tool"),
                    content=_text(content),
                    tool_call_id=call_id,
                )
            )
        elif role == "assistant":
            flush()
            parts: list[Any] = []
            text = _text(content)
            if text:
                parts.append(TextPart(content=text))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                names[call.get("id", "")] = function.get("name", "")
                parts.append(
                    ToolCallPart(
                        tool_name=function.get("name", ""),
                        args=function.get("arguments") or "{}",
                        tool_call_id=call.get("id", ""),
                    )
                )
            out.append(ModelResponse(parts=parts))
        else:
            raise BadRequest(f"unknown message role {role!r}")
    flush()
    return out


def _tool_choice(choice: Any) -> Any:
    if choice in ("auto", "none", "required"):
        return choice
    if choice == "any":
        return "required"
    if isinstance(choice, dict):
        name = (choice.get("function") or {}).get("name")
        if name:
            return [name]
    raise BadRequest("tool_choice must be auto, none, required or a named function")


def to_request(
    body: dict[str, Any],
) -> tuple[list[ModelMessage], ModelSettings, ModelRequestParameters]:
    """What pydantic_ai needs to make the same call. Fields it has no meaning for are dropped, as they always were."""
    settings: dict[str, Any] = {k: body[k] for k in PLAIN_SETTINGS if body.get(k) is not None}
    limit = body.get("max_completion_tokens") or body.get("max_tokens")
    if limit is not None:
        settings["max_tokens"] = limit
    stop = body.get("stop")
    if stop:
        settings["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
    if body.get("tool_choice") is not None:
        settings["tool_choice"] = _tool_choice(body["tool_choice"])
    tools = []
    for tool in body.get("tools") or []:
        function = tool.get("function") or {}
        tools.append(
            ToolDefinition(
                name=function.get("name", ""),
                description=function.get("description"),
                parameters_json_schema=function.get("parameters")
                or {"type": "object", "properties": {}},
            )
        )
    parameters: dict[str, Any] = {"function_tools": tools}
    response_format = body.get("response_format") or {}
    if response_format.get("type") == "json_schema":
        schema = response_format.get("json_schema") or {}
        parameters.update(
            output_mode="native",
            allow_text_output=False,
            output_object=OutputObjectDefinition(
                json_schema=schema.get("schema") or {"type": "object"},
                name=schema.get("name"),
                strict=schema.get("strict"),
            ),
        )
    elif response_format.get("type") == "json_object":
        parameters.update(
            output_mode="prompted",
            allow_text_output=False,
            output_object=OutputObjectDefinition(
                json_schema={"type": "object", "additionalProperties": True}
            ),
        )
    return (
        _messages(body.get("messages") or []),
        ModelSettings(**settings),
        ModelRequestParameters(**parameters),
    )


def _call(part: ToolCallPart) -> dict[str, Any]:
    return {
        "id": part.tool_call_id,
        "type": "function",
        "function": {"name": part.tool_name, "arguments": part.args_as_json_str()},
    }


def usage_of(response: ModelResponse) -> dict[str, int]:
    return {"input": response.usage.input_tokens, "output": response.usage.output_tokens}


def _usage(response: ModelResponse) -> dict[str, int]:
    used = usage_of(response)
    return {
        "prompt_tokens": used["input"],
        "completion_tokens": used["output"],
        "total_tokens": used["input"] + used["output"],
    }


def to_response(response: ModelResponse, alias: str) -> dict[str, Any]:
    text = "".join(part.content for part in response.parts if isinstance(part, TextPart))
    calls = [_call(part) for part in response.parts if isinstance(part, ToolCallPart)]
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if calls:
        message["tool_calls"] = calls
    reason = FINISH_REASONS.get(response.finish_reason or "", "tool_calls" if calls else "stop")
    return {
        "id": response.provider_response_id or f"chatcmpl-{new_ulid()}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": alias,
        "choices": [{"index": 0, "message": message, "finish_reason": reason}],
        "usage": _usage(response),
    }


def _sse(data: Any) -> bytes:
    return f"data: {json.dumps(data)}\n\n".encode()


async def to_chunks(
    stream: Any, first: Any, events: AsyncIterator[Any], alias: str
) -> AsyncIterator[bytes]:
    """pydantic_ai's stream of events as OpenAI's server-sent chunks."""
    identifier = f"chatcmpl-{new_ulid()}"
    created = int(time.time())

    def chunk(
        delta: dict[str, Any], reason: str | None = None, usage: dict[str, int] | None = None
    ) -> bytes:
        body: dict[str, Any] = {
            "id": identifier,
            "object": "chat.completion.chunk",
            "created": created,
            "model": alias,
            "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
        }
        if usage is not None:
            body["usage"] = usage
        return _sse(body)

    tool_indexes: dict[int, int] = {}

    def convert(event: Any) -> bytes | None:
        if isinstance(event, PartStartEvent):
            part = event.part
            if isinstance(part, TextPart):
                return (
                    chunk({"role": "assistant", "content": part.content}) if part.content else None
                )
            if isinstance(part, ToolCallPart):
                tool_indexes[event.index] = len(tool_indexes)
                return chunk(
                    {
                        "tool_calls": [
                            {
                                "index": tool_indexes[event.index],
                                "id": part.tool_call_id,
                                "type": "function",
                                "function": {
                                    "name": part.tool_name,
                                    "arguments": part.args_as_json_str() if part.args else "",
                                },
                            }
                        ]
                    }
                )
        elif isinstance(event, PartDeltaEvent):
            delta = event.delta
            if isinstance(delta, TextPartDelta) and delta.content_delta:
                return chunk({"content": delta.content_delta})
            if (
                isinstance(delta, ToolCallPartDelta)
                and event.index in tool_indexes
                and isinstance(delta.args_delta, str)
            ):
                return chunk(
                    {
                        "tool_calls": [
                            {
                                "index": tool_indexes[event.index],
                                "function": {"arguments": delta.args_delta},
                            }
                        ]
                    }
                )
        return None

    if first is not None and (out := convert(first)):
        yield out
    async for event in events:
        if out := convert(event):
            yield out
    final = stream.get()
    reason = FINISH_REASONS.get(final.finish_reason or "", "tool_calls" if tool_indexes else "stop")
    yield chunk({}, reason, _usage(final))
    yield b"data: [DONE]\n\n"
