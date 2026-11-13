"""``storage.put`` stores binary files a flow receives as base64 or a data URL (an image picked in a browser), under the bucket's rules."""

import base64

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.flows.blocks.platform import decode_content
from pawabase_server.flows.engine import FlowError

ENV = "/platform/v1/envs/development"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
DATA_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(source, target):
    return {"id": f"{source}-{target}", "source": source, "target": target}


@pytest.fixture
async def flow(api):
    await api.studio.post(
        f"{ENV}/buckets",
        json={
            "name": "media",
            "public": True,
            "read_policy": "public",
            "write_policy": "service",
            "accepts": ["image/*"],
        },
    )
    await api.studio.post(
        f"{ENV}/flows",
        json={
            "name": "save-logo",
            "definition": {
                "nodes": [
                    node("start", "trigger.http", method="POST", path="/logo"),
                    node(
                        "put",
                        "storage.put",
                        bucket="media",
                        key="logos/{{ input.body.name }}",
                        content="{{ input.body.file }}",
                        encoding="data_url",
                    ),
                    node("reply", "response.return", status=200, body="{{ steps.put.output }}"),
                ],
                "edges": [edge("start", "put"), edge("put", "reply")],
            },
        },
    )
    return api


async def run(api, body):
    return await api.studio.post(f"{ENV}/flows/save-logo/run", json={"input": {"body": body}})


async def test_a_data_url_is_stored_as_the_image_it_holds_and_served_publicly(flow):
    done = await run(flow, {"name": "shop.png", "file": DATA_URL})
    assert done["status"] == "succeeded", done
    out = done["response"]["body"]
    assert (
        out["key"] == "logos/shop.png"
        and out["size"] == len(PNG)
        and out["content_type"] == "image/png"
    )
    assert out["url"].endswith("/storage/v1/files/development/media/logos/shop.png")
    served = await flow.http.get("/storage/v1/files/development/media/logos/shop.png")
    assert served.status_code == 200 and served.content == PNG


async def test_the_bucket_still_refuses_what_it_does_not_accept(flow):
    html = "data:image/png;base64," + base64.b64encode(b"<html><script>alert(1)</script>").decode()
    try:
        done = await run(flow, {"name": "evil.png", "file": html})
    except ServiceError as refused:
        assert refused.status in (400, 415, 422)
    else:
        assert done["status"] == "failed", done


def test_decoding():
    assert decode_content(DATA_URL, "data_url", "") == (PNG, "image/png")
    assert (
        decode_content(DATA_URL, "data_url", "image/webp")[1] == "image/webp"
    )  # an explicit type wins
    assert decode_content(base64.b64encode(PNG).decode(), "base64", "image/png") == (
        PNG,
        "image/png",
    )
    assert decode_content("data:text/plain,hello", "data_url", "") == (b"hello", "text/plain")
    assert decode_content({"a": 1}, "text", "") == (
        b'{"a": 1}',
        "text/plain",
    )  # unchanged: JSON as text
    for bad, encoding in (
        ("not a data url", "data_url"),
        ("data:image/png;base64,@@@", "data_url"),
        ("%%%", "base64"),
        (None, "base64"),
    ):
        with pytest.raises(FlowError):
            decode_content(bad, encoding, "")
