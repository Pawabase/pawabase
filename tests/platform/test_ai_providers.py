"""The AI gateway's provider adapters, against a fake provider (no network)."""

import json

import httpx
import pytest

from pawabase_server.ai import providers
from pawabase_server.ai.providers import ProviderError


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def sse(*events):
    out = ""
    for name, data in events:
        out += (f"event: {name}\n" if name else "") + f"data: {json.dumps(data)}\n\n"
    return out


async def test_an_openai_style_provider_gets_the_request_with_the_model_swapped():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["body"] = (
            str(request.url),
            request.headers["authorization"],
            json.loads(request.content),
        )
        return httpx.Response(
            200,
            json={
                "id": "x",
                "choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    async with client(handler) as c:
        body = {
            "model": "ignored",
            "messages": [{"role": "user", "content": "yo"}],
            "temperature": 0.2,
            "secret_extra": 1,
        }
        result, usage = await providers.chat(
            c, "openai", "https://api.openai.com/v1", "sk-1", "gpt-4o-mini", body
        )
    assert (
        seen["url"] == "https://api.openai.com/v1/chat/completions"
        and seen["auth"] == "Bearer sk-1"
    )
    assert seen["body"] == {
        "messages": body["messages"],
        "temperature": 0.2,
        "model": "gpt-4o-mini",
    }
    assert usage == {"input": 7, "output": 3} and result["choices"][0]["message"]["content"] == "hi"


async def test_anthropic_requests_and_answers_are_translated_including_tools():
    seen = {}

    def handler(request):
        seen["headers"], seen["body"] = request.headers, json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "model": "claude-haiku-5-5",
                "stop_reason": "tool_use",
                "content": [
                    {"type": "text", "text": "Checking."},
                    {"type": "tool_use", "id": "tu_1", "name": "lookup", "input": {"id": 4}},
                ],
                "usage": {"input_tokens": 11, "output_tokens": 5},
            },
        )

    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Order 4?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "tu_0",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": '{"id": 3}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "tu_0", "content": "shipped"},
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "lookup",
                "description": "Find an order",
                "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}},
            },
        }
    ]
    async with client(handler) as c:
        result, usage = await providers.chat(
            c,
            "anthropic",
            "https://api.anthropic.com",
            "sk-ant",
            "claude-haiku-5-5",
            {"messages": messages, "tools": tools, "stop": "END", "max_tokens": 50},
        )
    assert seen["headers"]["x-api-key"] == "sk-ant" and seen["headers"]["anthropic-version"]
    body = seen["body"]
    assert (
        body["system"] == "Be brief."
        and body["max_tokens"] == 50
        and body["stop_sequences"] == ["END"]
    )
    assert body["messages"][1] == {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "tu_0", "name": "lookup", "input": {"id": 3}}],
    }
    assert body["messages"][2] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "tu_0", "content": "shipped"}],
    }
    assert body["tools"][0]["input_schema"]["properties"]["id"]["type"] == "integer"
    choice = result["choices"][0]
    assert choice["finish_reason"] == "tool_calls" and choice["message"]["content"] == "Checking."
    call = choice["message"]["tool_calls"][0]
    assert call["id"] == "tu_1" and json.loads(call["function"]["arguments"]) == {"id": 4}
    assert usage == {"input": 11, "output": 5} and result["usage"]["total_tokens"] == 16


async def test_anthropic_defaults_max_tokens_and_refuses_non_text_content():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {}})

    async with client(handler) as c:
        await providers.chat(
            c, "anthropic", "https://a", "k", "m", {"messages": [{"role": "user", "content": "x"}]}
        )
        assert seen["body"]["max_tokens"] == providers.DEFAULT_MAX_TOKENS
        with pytest.raises(ProviderError, match="only text"):
            await providers.chat(
                c,
                "anthropic",
                "https://a",
                "k",
                "m",
                {
                    "messages": [
                        {
                            "role": "user",
                            "content": [{"type": "image_url", "image_url": {"url": "x"}}],
                        }
                    ]
                },
            )


async def test_an_openai_stream_is_relayed_and_its_usage_is_read():
    body = sse(
        (None, {"choices": [{"delta": {"content": "Hel"}}]}),
        (None, {"choices": [{"delta": {"content": "lo"}}]}),
        (None, {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}}),
    )
    body += "data: [DONE]\n\n"

    def handler(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        return httpx.Response(
            200, content=body.encode(), headers={"content-type": "text/event-stream"}
        )

    usage = {}
    async with client(handler) as c:
        stream = await providers.chat_stream(
            c,
            "openai",
            "https://x/v1",
            "k",
            "gpt",
            {"messages": [{"role": "user", "content": "hi"}]},
            usage,
        )
        text = b"".join([part async for part in stream]).decode()
    assert text.count("data:") == 4 and "[DONE]" in text and usage == {"input": 4, "output": 2}


async def test_an_anthropic_stream_becomes_openai_chunks_with_tool_calls_and_usage():
    body = sse(
        ("message_start", {"message": {"model": "claude-x", "usage": {"input_tokens": 9}}}),
        ("content_block_start", {"content_block": {"type": "text"}}),
        ("content_block_delta", {"delta": {"type": "text_delta", "text": "Hi"}}),
        (
            "content_block_start",
            {"content_block": {"type": "tool_use", "id": "tu_1", "name": "lookup"}},
        ),
        ("content_block_delta", {"delta": {"type": "input_json_delta", "partial_json": '{"id":'}}),
        ("content_block_delta", {"delta": {"type": "input_json_delta", "partial_json": " 4}"}}),
        ("message_delta", {"delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 6}}),
        ("message_stop", {}),
    )

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, content=body.encode())

    usage = {}
    async with client(handler) as c:
        stream = await providers.chat_stream(
            c,
            "anthropic",
            "https://a",
            "k",
            "claude-x",
            {"messages": [{"role": "user", "content": "hi"}]},
            usage,
        )
        parts = [part async for part in stream]
        lines = [json.loads(part.decode()[6:]) for part in parts if b"[DONE]" not in part]
    deltas = [chunk["choices"][0]["delta"] for chunk in lines if chunk["choices"]]
    assert deltas[0]["role"] == "assistant" and any(d.get("content") == "Hi" for d in deltas)
    args = "".join(
        d["tool_calls"][0]["function"].get("arguments", "") for d in deltas if "tool_calls" in d
    )
    assert json.loads(args) == {"id": 4}
    assert [c["choices"][0]["finish_reason"] for c in lines if c["choices"]][-1] == "tool_calls"
    assert lines[-1]["usage"] == {
        "prompt_tokens": 9,
        "completion_tokens": 6,
        "total_tokens": 15,
    } and usage == {"input": 9, "output": 6}


async def test_embeddings_come_back_in_order_and_anthropic_has_none():
    def handler(request):
        sent = json.loads(request.content)
        assert sent["model"] == "text-embedding-3-small" and sent["dimensions"] == 2
        rows = [{"index": 1, "embedding": [3, 4]}, {"index": 0, "embedding": [1, 2]}]
        return httpx.Response(200, json={"data": rows, "usage": {"prompt_tokens": 5}})

    async with client(handler) as c:
        vectors, usage = await providers.embed(
            c, "openai", "https://x/v1", "k", "text-embedding-3-small", ["a", "b"], 2
        )
        assert vectors == [[1.0, 2.0], [3.0, 4.0]] and usage == {"input": 5, "output": 0}
        with pytest.raises(ProviderError, match="no embedding"):
            await providers.embed(c, "anthropic", "https://a", "k", "m", ["a"])


@pytest.mark.parametrize(
    ("status", "answered", "retryable"),
    [(401, 502, False), (400, 400, False), (429, 429, True), (500, 502, True), (404, 404, False)],
)
async def test_a_provider_failure_is_a_short_safe_message_with_the_right_status(
    status, answered, retryable
):
    def handler(request):
        return httpx.Response(
            status, json={"error": {"message": "bad key sk-secret-value " + "x" * 400}}
        )

    async with client(handler) as c:
        with pytest.raises(ProviderError) as caught:
            await providers.chat(
                c,
                "openai",
                "https://x/v1",
                "k",
                "m",
                {"messages": [{"role": "user", "content": "p"}]},
            )
    error = caught.value
    assert error.status == answered and error.retryable is retryable
    assert len(error.message) < 260 and "provider answered" in error.message


async def test_an_unreachable_provider_is_a_retryable_gateway_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    async with client(handler) as c:
        with pytest.raises(ProviderError) as caught:
            await providers.embed(c, "openai", "https://x/v1", "k", "m", ["a"])
    assert caught.value.status == 502 and caught.value.retryable


async def test_the_models_a_provider_offers_are_listed_filtered_and_typed():
    def openai(request):
        assert (
            str(request.url) == "https://api.openai.com/v1/models"
            and request.headers["authorization"] == "Bearer k"
        )
        ids = ["gpt-4o", "whisper-1", "text-embedding-3-small", "dall-e-3", "gpt-4o-mini"]
        return httpx.Response(200, json={"data": [{"id": i} for i in ids]})

    async with client(openai) as c:
        got = await providers.list_models(c, "openai", "https://api.openai.com/v1", "k")
    assert [(m["id"], m["kind"]) for m in got] == [
        ("gpt-4o", "chat"),
        ("gpt-4o-mini", "chat"),
        ("text-embedding-3-small", "embedding"),
    ]

    def gemini(request):
        return httpx.Response(
            200,
            json={
                "data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-embedding-001"}]
            },
        )

    async with client(gemini) as c:
        got = await providers.list_models(c, "gemini", "https://g/v1beta/openai", "k")
    assert [m["id"] for m in got] == ["gemini-2.5-flash", "gemini-embedding-001"]

    def anthropic(request):
        assert (
            str(request.url).startswith("https://api.anthropic.com/v1/models")
            and request.headers["x-api-key"] == "k"
        )
        return httpx.Response(
            200, json={"data": [{"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5"}]}
        )

    async with client(anthropic) as c:
        got = await providers.list_models(c, "anthropic", "https://api.anthropic.com", "k")
    assert got == [{"id": "claude-sonnet-5-5", "kind": "chat", "label": "Claude Sonnet 5.5"}]

    def refused(request):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    async with client(refused) as c:
        with pytest.raises(ProviderError) as caught:
            await providers.list_models(c, "openai", "https://x/v1", "k")
    assert caught.value.status == 502
