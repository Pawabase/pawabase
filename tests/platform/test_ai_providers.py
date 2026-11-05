"""The providers behind the gateway, through pydantic_ai, against fake servers (no network): the wire is pydantic_ai's, and this checks what Pawabase asks of it."""

import json

import httpx
import httpx2
import pytest
from pydantic_ai.direct import model_request, model_request_stream

from pawabase_server.ai import providers, wire
from pawabase_server.ai.providers import ProviderError


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def model(kind, c, upstream="m", address="https://x/v1", custom="", retries=False):
    return providers.chat_model(
        kind,
        upstream,
        address=address,
        custom_address=custom,
        key="sk-1",
        client=c,
        retries=retries,
    )


async def ask(kind, c, body, **options):
    messages, settings, parameters = wire.to_request(body)
    return await model_request(
        model(kind, c, **options),
        messages,
        model_settings=settings,
        model_request_parameters=parameters,
    )


def openai_reply(**message):
    return {
        "id": "x", "object": "chat.completion", "created": 1, "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }  # fmt: skip


async def test_an_openai_style_provider_gets_the_request_with_the_model_swapped():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["body"] = (
            str(request.url),
            request.headers["authorization"],
            json.loads(request.content),
        )
        return httpx.Response(200, json=openai_reply(content="hi"))

    async with client(handler) as c:
        body = {
            "model": "ignored",
            "messages": [{"role": "user", "content": "yo"}],
            "temperature": 0.2,
            "secret_extra": 1,
        }
        response = await ask(
            "openai", c, body, upstream="gpt-4o-mini", address="https://api.openai.com/v1"
        )
    assert (
        seen["url"] == "https://api.openai.com/v1/chat/completions"
        and seen["auth"] == "Bearer sk-1"
    )
    assert (
        seen["body"]["model"] == "gpt-4o-mini"
        and seen["body"]["temperature"] == 0.2
        and "secret_extra" not in seen["body"]
    )
    assert seen["body"]["messages"] == [{"role": "user", "content": "yo"}]
    answer = wire.to_response(response, "chat")
    assert answer["model"] == "chat" and answer["choices"][0]["message"]["content"] == "hi"
    assert answer["usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}


async def test_tool_calling_goes_there_and_back_in_openais_format():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        call = {
            "id": "c1",
            "type": "function",
            "function": {"name": "look_up", "arguments": '{"q":"x"}'},
        }
        reply = openai_reply(content=None, tool_calls=[call])
        reply["choices"][0]["finish_reason"] = "tool_calls"
        return httpx.Response(200, json=reply)

    body = {
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "find x"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c0",
                        "type": "function",
                        "function": {"name": "look_up", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c0", "content": "nothing"},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "look_up",
                    "description": "Look",
                    "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
                },
            }
        ],
        "tool_choice": "auto",
    }
    async with client(handler) as c:
        response = await ask("openai", c, body)
    sent = seen["body"]
    assert sent["tools"][0]["function"]["name"] == "look_up"
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "tool"]
    assert sent["messages"][3] == {"role": "tool", "tool_call_id": "c0", "content": "nothing"}
    answer = wire.to_response(response, "chat")["choices"][0]
    assert answer["finish_reason"] == "tool_calls"
    assert answer["message"]["tool_calls"] == [
        {"id": "c1", "type": "function", "function": {"name": "look_up", "arguments": '{"q":"x"}'}}
    ]


async def test_anthropic_is_translated_including_tools():
    seen = {}

    def handler(request):
        seen["url"], seen["key"], seen["body"] = (
            str(request.url),
            request.headers.get("x-api-key") or request.headers.get("authorization"),
            json.loads(request.content),
        )
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude", "stop_reason": "tool_use", "stop_sequence": None,
            "content": [{"type": "text", "text": "Checking."}, {"type": "tool_use", "id": "t1", "name": "look_up", "input": {"q": "x"}}],
            "usage": {"input_tokens": 11, "output_tokens": 4},
        })  # fmt: skip

    body = {
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "find x"},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "look_up",
                    "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
                },
            }
        ],
    }
    messages, settings, parameters = wire.to_request(body)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as modern:
        anthropic = providers.chat_model(
            "anthropic",
            "claude",
            address="",
            custom_address="",
            key="sk-1",
            client=None,
            client2=modern,
            retries=False,
        )
        response = await model_request(
            anthropic, messages, model_settings=settings, model_request_parameters=parameters
        )
    assert seen["url"].endswith("/v1/messages") and "sk-1" in seen["key"]
    assert seen["body"]["model"] == "claude" and seen["body"]["max_tokens"] > 0
    assert (
        seen["body"]["tools"][0]["name"] == "look_up"
        and seen["body"]["tools"][0]["input_schema"]["type"] == "object"
    )
    assert "Be brief." in json.dumps(seen["body"]["system"])
    answer = wire.to_response(response, "chat")
    choice = answer["choices"][0]
    assert choice["message"]["content"] == "Checking." and choice["finish_reason"] == "tool_calls"
    assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {"q": "x"}
    assert answer["usage"]["prompt_tokens"] == 11 and answer["usage"]["completion_tokens"] == 4


async def test_a_stream_becomes_openai_chunks_with_its_usage():
    head = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    frames = [
        {
            **head,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": "Hel"},
                    "finish_reason": None,
                }
            ],
        },
        {**head, "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": None}]},
        {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            **head,
            "choices": [],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
        },
    ]
    text = "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=text)

    messages, settings, parameters = wire.to_request(
        {"messages": [{"role": "user", "content": "hi"}]}
    )
    out = b""
    async with (
        client(handler) as c,
        model_request_stream(
            model("openai", c),
            messages,
            model_settings=settings,
            model_request_parameters=parameters,
        ) as stream,
    ):
        async for chunk in wire.to_chunks(stream, None, aiter(stream), "chat"):
            out += chunk
    lines = [line[6:] for line in out.decode().splitlines() if line.startswith("data: ")]
    assert lines[-1] == "[DONE]"
    chunks = [json.loads(line) for line in lines[:-1]]
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks) == "Hello"
    assert (
        chunks[-1]["choices"][0]["finish_reason"] == "stop"
        and chunks[-1]["usage"]["completion_tokens"] == 2
        and chunks[-1]["model"] == "chat"
    )


def test_what_cant_be_understood_is_refused_with_a_reason():
    with pytest.raises(wire.BadRequest):
        wire.to_request({"messages": [{"role": "narrator", "content": "x"}]})
    with pytest.raises(wire.BadRequest):
        wire.to_request({"messages": [{"role": "user", "content": [{"type": "audio"}]}]})
    with pytest.raises(wire.BadRequest):
        wire.to_request({"messages": [{"role": "user", "content": "x"}], "tool_choice": "maybe"})


async def test_embeddings_come_back_in_order_and_anthropic_has_none():
    def handler(request):
        inputs = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "m",
                "data": [
                    {"object": "embedding", "index": i, "embedding": [float(i), 1.0]}
                    for i, _ in enumerate(inputs)
                ],
                "usage": {"prompt_tokens": 5, "total_tokens": 5},
            },
        )

    from pydantic_ai.embeddings import Embedder

    async with client(handler) as c:
        embedder = Embedder(
            providers.embedding_model(
                "openai", "m", address="https://x/v1", custom_address="", key="k", client=c
            )
        )
        result = await embedder.embed_documents(["a", "b"])
    assert [list(v) for v in result.embeddings] == [
        [0.0, 1.0],
        [1.0, 1.0],
    ] and result.usage.input_tokens == 5
    with pytest.raises(ProviderError):
        providers.embedding_model(
            "anthropic", "m", address="", custom_address="", key="k", client=None
        )


@pytest.mark.parametrize(
    ("status", "answered", "retryable"),
    [
        (401, 502, False),
        (403, 502, False),
        (404, 404, False),
        (429, 429, True),
        (500, 502, True),
        (503, 502, True),
    ],
)
async def test_a_provider_failure_is_a_short_safe_message_with_the_right_status(
    status, answered, retryable
):
    def handler(request):
        return httpx.Response(
            status, json={"error": {"message": "bad key sk-secret-value " + "x" * 400}}
        )

    async with client(handler) as c:
        with pytest.raises(Exception) as caught:  # noqa: PT011
            await ask("openai", c, {"messages": [{"role": "user", "content": "p"}]})
    error = providers.refusal(caught.value)
    assert error.status == answered and error.retryable is retryable
    assert len(error.message) < 260 and "provider answered" in error.message


async def test_an_unreachable_provider_is_a_retryable_gateway_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    async with client(handler) as c:
        with pytest.raises(Exception) as caught:  # noqa: PT011
            await ask("openai", c, {"messages": [{"role": "user", "content": "p"}]})
    error = providers.refusal(caught.value)
    assert error.status in (502, 504) and error.retryable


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
