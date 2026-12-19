"""The plan's storage limits: bytes held, bytes in one upload, buckets."""

import pytest

from binx.usage import quotas
from binx.usage.models import UsageCounter
from tests.conftest import ServiceError

ENV = "/platform/v1/envs/development"


async def gauge(api):
    return (await api.db(lambda: UsageCounter.get(project_id="local", metric="storage_bytes"))).value


async def test_stored_bytes_are_metered_and_capped(api):
    await api.plan(max_storage_bytes=100)
    await api.studio.post(f"{ENV}/buckets", json={"name": "files", "public": False})
    headers = api.context_headers("development", role="service")

    async def put(key, size):
        return await api.http.put(f"/storage/v1/object/files/{key}", content=b"x" * size, headers=headers)

    assert (await put("a.txt", 60)).status_code == 201
    over = await put("b.txt", 60)
    assert over.status_code == 403 and over.json()["error"] == "quota_exceeded", over.text
    assert (await put("a.txt", 90)).status_code == 201  # a replacement counts the difference
    assert await gauge(api) == 90
    deleted = await api.http.delete("/storage/v1/object/files/a.txt", headers=headers)
    assert deleted.status_code in (200, 204)
    assert await gauge(api) == 0
    assert (await put("b.txt", 60)).status_code == 201
    assert await api.db(lambda: quotas.recount_storage(api.binx)) == 60


async def test_uploads_larger_than_the_plan_allows_are_refused(api):
    await api.plan(max_upload_bytes=10)
    await api.studio.post(f"{ENV}/buckets", json={"name": "files", "public": False})
    headers = api.context_headers("development", role="service")
    big = await api.http.put("/storage/v1/object/files/big.bin", content=b"x" * 11, headers=headers)
    assert big.status_code in (400, 413), big.text


async def test_buckets_past_the_plan_are_refused(api):
    await api.plan(max_buckets=1)
    await api.studio.post(f"{ENV}/buckets", json={"name": "one", "public": False})
    with pytest.raises(ServiceError) as error:
        await api.studio.post(f"{ENV}/buckets", json={"name": "two", "public": False})
    assert error.value.status == 403
    assert "quota_exceeded" in str(error.value.body) and "max_buckets" in str(error.value.body)
