"""The AI flow blocks, run as real flows with a fake provider."""

import json

import httpx
import pytest

ENV = "/platform/v1/envs/development"


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(a, b):
    return {"id": f"{a}-{b}", "source": a, "target": b}


@pytest.fixture
async def ai(api):
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if str(request.url).endswith("/embeddings"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"object": "embedding", "index": i, "embedding": [1.0, 0.0]}
                        for i, _ in enumerate(body["input"])
                    ],
                    "object": "list",
                    "model": "toy",
                    "usage": {"prompt_tokens": 2, "total_tokens": 2},
                },
            )
        last = body["messages"][-1]["content"]
        text = '```json\n{"city": "Lagos"}\n```' if "JSON" in last else f"echo: {last}"
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 1,
                "model": "toy",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
            },
        )

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "fake", "kind": "openai", "key": "k"}
    )
    await api.studio.post(
        f"{ENV}/ai/models", json={"alias": "chat", "provider": "fake", "upstream": "m"}
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={"alias": "embed", "provider": "fake", "upstream": "e", "kind": "embedding"},
    )
    api.sent = sent
    return api


async def run_flow(api, name, nodes, edges, data=None):
    await api.studio.post(
        f"{ENV}/flows",
        json={
            "name": name,
            "definition": {"nodes": [node("start", "trigger.manual"), *nodes], "edges": edges},
        },
    )
    return await api.studio.post(f"{ENV}/flows/{name}/run", json={"input": data or {}})


async def test_ask_a_model_and_get_json_back(ai):
    plain = await run_flow(
        ai,
        "ask",
        [
            node(
                "q",
                "ai.chat",
                model="chat",
                system="Be brief.",
                prompt="Hello {{ input.who }}",
                temperature=0.2,
            )
        ],
        [edge("start", "q")],
        {"who": "Ada"},
    )
    assert plain["status"] == "succeeded", plain
    out = next(s for s in plain["trace"] if s["node"] == "q")["output"]
    assert out["text"] == "echo: Hello Ada" and out["usage"]["prompt_tokens"] == 5
    assert (
        ai.sent[-1]["messages"][0] == {"role": "system", "content": "Be brief."}
        and ai.sent[-1]["temperature"] == 0.2
    )

    structured = await run_flow(
        ai,
        "extract",
        [node("q", "ai.chat", model="chat", prompt="Give JSON for the city", json=True)],
        [edge("start", "q")],
    )
    out = next(s for s in structured["trace"] if s["node"] == "q")["output"]
    assert out["json"] == {"city": "Lagos"} and ai.sent[-1]["response_format"] == {
        "type": "json_object"
    }


async def test_embed_text_in_a_flow_and_clear_errors_for_bad_setups(ai):
    done = await run_flow(
        ai, "embed", [node("e", "ai.embed", model="embed", input=["a", "b"])], [edge("start", "e")]
    )
    out = next(s for s in done["trace"] if s["node"] == "e")["output"]
    assert out["vectors"] == [[1.0, 0.0], [1.0, 0.0]] and out["vector"] == [1.0, 0.0]

    wrong = await run_flow(
        ai, "wrong", [node("q", "ai.chat", model="embed", prompt="hi")], [edge("start", "q")]
    )
    assert wrong["status"] == "failed" and "embedding model" in json.dumps(wrong)
    empty = await run_flow(ai, "empty", [node("q", "ai.chat", model="chat")], [edge("start", "q")])
    assert empty["status"] == "failed" and "set prompt or messages" in json.dumps(empty)
