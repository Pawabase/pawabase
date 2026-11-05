"""The AI gateway end to end: connect a provider, expose models, call them, and read the usage. The provider is a fake."""

import json

import httpx
import pytest

from pawabase_server.db.models import AiRequest

ENV = "/platform/v1/envs/development"
CHAT_OK = {
    "created": 1,
    "model": "toy",
    "id": "c1",
    "object": "chat.completion",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "ready"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
}


@pytest.fixture
async def gateway(api):
    calls = []
    state = {"fail": 0}

    def handler(request):
        body = json.loads(request.content)
        calls.append(
            {"url": str(request.url), "auth": request.headers.get("authorization"), "body": body}
        )
        if state["fail"] and "primary" in str(request.url) + body.get("model", ""):
            state["fail"] -= 1
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        if str(request.url).endswith("/embeddings"):
            inputs = body["input"]
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"object": "embedding", "index": i, "embedding": [float(len(t)), 1.0, 0.0]}
                        for i, t in enumerate(inputs)
                    ],
                    "object": "list",
                    "model": "toy",
                    "usage": {"prompt_tokens": 3, "total_tokens": 3},
                },
            )
        return httpx.Response(200, json=CHAT_OK)

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    api.calls, api.fake = calls, state
    api.service = api.context_headers("development", role="service")
    api.anon = api.context_headers("development")
    r = await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "acme", "kind": "openai", "key": "sk-live-secret-1234"}
    )
    assert r["has_key"] is True and "key" not in r and "sk-live" not in json.dumps(r)
    await api.studio.post(
        f"{ENV}/ai/models",
        json={
            "alias": "chat",
            "provider": "acme",
            "upstream": "gpt-4o-mini",
            "input_price": 1.0,
            "output_price": 2.0,
            "params": {"system": "Be brief.", "temperature": 0.1},
        },
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={
            "alias": "embed",
            "provider": "acme",
            "upstream": "text-embedding-3-small",
            "kind": "embedding",
        },
    )
    return api


async def test_a_secret_key_chats_through_an_alias_and_the_provider_key_never_leaks(gateway):
    api = gateway
    answer = await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]},
        headers=api.service,
    )
    assert answer.status_code == 200, answer.text
    assert (
        answer.json()["choices"][0]["message"]["content"] == "ready"
        and answer.json()["model"] == "chat"
    )
    sent = api.calls[-1]
    assert sent["auth"] == "Bearer sk-live-secret-1234" and sent["body"]["model"] == "gpt-4o-mini"
    assert (
        sent["body"]["messages"][0] == {"role": "system", "content": "Be brief."}
        and sent["body"]["temperature"] == 0.1
    )
    assert "sk-live" not in answer.text
    row = await AiRequest.filter(alias="chat").first()
    assert (
        row.ok
        and row.input_tokens == 10
        and row.output_tokens == 4
        and round(row.cost, 8) == round((10 * 1.0 + 4 * 2.0) / 1e6, 8)
    )
    assert "hi" not in json.dumps(
        {"error": row.error, "actor": row.actor}
    )  # the prompt is never recorded


async def test_who_may_call_a_model_is_its_policy(gateway):
    api = gateway
    body = {"model": "chat", "messages": [{"role": "user", "content": "hi"}]}
    anon = await api.http.post("/ai/v1/chat/completions", json=body, headers=api.anon)
    assert anon.status_code == 401 and anon.json()["error"]["code"] == "unauthenticated"
    person = api.user_headers("development", user_id="u1")
    assert (
        await api.http.post("/ai/v1/chat/completions", json=body, headers=person)
    ).status_code == 403
    await api.studio.patch(f"{ENV}/ai/models/chat", json={"policy": "authenticated"})
    assert (
        await api.http.post("/ai/v1/chat/completions", json=body, headers=person)
    ).status_code == 200
    assert (
        await api.http.post("/ai/v1/chat/completions", json=body, headers=api.anon)
    ).status_code == 401
    await api.studio.patch(f"{ENV}/ai/models/chat", json={"policy": "public"})
    assert (
        await api.http.post("/ai/v1/chat/completions", json=body, headers=api.anon)
    ).status_code == 200
    listed = (await api.http.get("/ai/v1/models", headers=api.anon)).json()["data"]
    assert [m["id"] for m in listed] == ["chat"]


async def test_embeddings_come_back_in_the_openai_shape(gateway):
    api = gateway
    answer = await api.http.post(
        "/ai/v1/embeddings", json={"model": "embed", "input": ["ab", "abcd"]}, headers=api.service
    )
    body = answer.json()
    assert (
        answer.status_code == 200
        and [d["embedding"][0] for d in body["data"]] == [2.0, 4.0]
        and body["usage"]["prompt_tokens"] == 3
    )
    wrong = await api.http.post(
        "/ai/v1/embeddings", json={"model": "chat", "input": "x"}, headers=api.service
    )
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "wrong_kind"
    missing = await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "nope", "messages": [{"role": "user", "content": "x"}]},
        headers=api.service,
    )
    assert missing.status_code == 404


async def test_a_failing_model_falls_back_to_the_next_alias(gateway):
    api = gateway
    await api.studio.post(
        f"{ENV}/ai/models", json={"alias": "backup", "provider": "acme", "upstream": "gpt-4o"}
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={
            "alias": "primary",
            "provider": "acme",
            "upstream": "primary-model",
            "fallback": "backup",
        },
    )
    api.fake["fail"] = 1
    answer = await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "primary", "messages": [{"role": "user", "content": "x"}]},
        headers=api.service,
    )
    assert answer.status_code == 200 and api.calls[-1]["body"]["model"] == "gpt-4o"
    assert (
        await AiRequest.filter(alias="primary", ok=False).count() == 1
        and await AiRequest.filter(alias="backup", ok=True).count() == 1
    )
    api.fake["fail"] = 5
    await api.studio.patch(f"{ENV}/ai/models/primary", json={"fallback": None})
    failed = await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "primary", "messages": [{"role": "user", "content": "x"}]},
        headers=api.service,
    )
    assert failed.status_code == 502 and "overloaded" in failed.json()["error"]["message"]


async def test_a_stream_is_relayed_as_server_sent_events_and_logged(gateway):
    api = gateway
    head = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "toy"}
    frames = [
        {
            **head,
            "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": "he"}, "finish_reason": None}
            ],
        },
        {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            **head,
            "choices": [],
            "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
        },
    ]
    chunks = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"

    def handler(request):
        return httpx.Response(
            200, content=chunks.encode(), headers={"content-type": "text/event-stream"}
        )

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    answer = await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "chat", "stream": True, "messages": [{"role": "user", "content": "x"}]},
        headers=api.service,
    )
    assert answer.status_code == 200 and "text/event-stream" in answer.headers["content-type"]
    assert answer.text.count("data:") == 3 and "[DONE]" in answer.text
    row = await AiRequest.filter(alias="chat").first()
    assert row.input_tokens == 6 and row.output_tokens == 2


async def test_management_validates_providers_models_and_never_returns_keys(gateway):
    api = gateway
    from pawabase_server.core.clients import ServiceError

    for path, body, why in (
        ("providers", {"name": "x", "kind": "nope", "key": "k"}, "kind must be"),
        ("providers", {"name": "x", "kind": "openai"}, "needs an API key"),
        ("providers", {"name": "x", "kind": "openai_compatible"}, "needs the address"),
        ("providers", {"name": "acme", "kind": "openai", "key": "k"}, "already exists"),
        ("models", {"alias": "m", "provider": "nope", "upstream": "u"}, "no such provider"),
        (
            "models",
            {"alias": "m", "provider": "acme", "upstream": "u", "params": {"bogus": 1}},
            "unknown model setting",
        ),
    ):
        with pytest.raises(ServiceError) as refused:
            await api.studio.post(f"{ENV}/ai/{path}", json=body)
        assert why in str(refused.value), (path, body)
    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "claude", "kind": "anthropic", "key": "k"}
    )
    with pytest.raises(ServiceError, match="does not offer embedding"):
        await api.studio.post(
            f"{ENV}/ai/models",
            json={"alias": "e2", "provider": "claude", "upstream": "u", "kind": "embedding"},
        )
    listed = await api.studio.get(f"{ENV}/ai/providers")
    assert all("key" not in p and "key_ciphertext" not in p for p in listed["data"]) and {
        p["name"] for p in listed["data"]
    } == {"acme", "claude"}
    assert any(
        p["id"] == "anthropic" and p["models"]
        for p in (await api.studio.get(f"{ENV}/ai/catalog"))["data"]
    )


async def test_the_playground_and_usage_report(gateway):
    api = gateway
    tried = await api.studio.post(f"{ENV}/ai/models/chat/try", json={})
    assert tried["text"] == "ready" and tried["usage"]["prompt_tokens"] == 10
    emb = await api.studio.post(f"{ENV}/ai/models/embed/try", json={"input": ["hello"]})
    assert emb["dimensions"] == 3
    await api.http.post(
        "/ai/v1/chat/completions",
        json={"model": "chat", "messages": [{"role": "user", "content": "x"}]},
        headers=api.service,
    )
    usage = await api.studio.get(f"{ENV}/ai/usage")
    chat = next(m for m in usage["models"] if m["alias"] == "chat")
    assert (
        usage["calls"] == 3
        and chat["calls"] == 2
        and chat["input_tokens"] == 20
        and usage["cost"] > 0
    )
    recent = (await api.studio.get(f"{ENV}/ai/requests"))["data"]
    assert len(recent) == 3 and {r["source"] for r in recent} == {"studio", "api"}


async def test_a_private_address_is_refused_for_an_openai_compatible_provider_outside_local_use(
    gateway,
):
    api = gateway
    api.platform.settings.app_env = "production"
    try:
        await api.studio.post(
            f"{ENV}/ai/providers",
            json={
                "name": "local",
                "kind": "openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
            },
        )
        await api.studio.post(
            f"{ENV}/ai/models", json={"alias": "ollama", "provider": "local", "upstream": "llama3"}
        )
        answer = await api.http.post(
            "/ai/v1/chat/completions",
            json={"model": "ollama", "messages": [{"role": "user", "content": "x"}]},
            headers=api.service,
        )
        assert answer.status_code == 503 and "private address" in answer.json()["error"]["message"]
    finally:
        api.platform.settings.app_env = "testing"


async def test_a_connected_provider_lists_its_models_or_falls_back_to_suggestions(gateway):
    api = gateway
    live = [{"id": "gpt-4o"}, {"id": "text-embedding-3-small"}]

    def handler(request):
        return (
            httpx.Response(200, json={"data": live})
            if request.method == "GET"
            else httpx.Response(500)
        )

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    got = await api.studio.get(f"{ENV}/ai/providers/acme/models")
    assert got["source"] == "provider" and [(m["id"], m["kind"]) for m in got["data"]] == [
        ("gpt-4o", "chat"),
        ("text-embedding-3-small", "embedding"),
    ]
    assert (
        next(m for m in got["data"] if m["kind"] == "embedding")["dimensions"] == 1536
    )  # the catalog knows the size

    def down(request):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(down))
    fallback = await api.studio.get(f"{ENV}/ai/providers/acme/models")
    assert (
        fallback["source"] == "catalog"
        and "provider answered" in fallback["error"]
        and any(m["id"] == "gpt-4o-mini" for m in fallback["data"])
    )
