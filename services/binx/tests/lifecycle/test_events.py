"""The background reader, started with the app as in production, acts on kessi's events."""

import asyncio

import pytest
from gatekit import EventBus

from binx.buckets.models import Bucket

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def overrides():
    return {"run_workers": True}


async def test_an_environment_kessi_deletes_is_emptied(api):
    for _ in range(200):  # the reader starts from the events after it joined
        if await api.binx.redis.exists("pawabase:events"):
            break
        await asyncio.sleep(0.01)
    await api.studio.post("/platform/v1/envs/staging/buckets", json={"name": "media", "public": True})
    headers = {**api.context_headers("staging", role="service"), "content-type": "image/png"}
    assert (await api.http.put("/storage/v1/object/media/a.png", content=PNG, headers=headers)).status_code == 201
    await api.environments("development")
    await EventBus("kessi", api.binx.redis).emit("staging", "environment.deleted", {"environment": "staging"})
    for _ in range(500):
        if not await api.db(lambda: Bucket.all().exists()):
            break
        await asyncio.sleep(0.01)
    else:
        raise AssertionError("the environment's buckets are still there")
    assert (await api.http.get("/storage/v1/files/staging/media/a.png")).status_code == 404
