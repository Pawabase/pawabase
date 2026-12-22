"""Default object storage: MinIO (any S3-compatible service) unless the instance says otherwise."""

import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
from storage_api.buckets.state import StorageState
from storage_api.settings import Settings
from storage_api.store.manager import StorageManager
from storage_api.store.s3 import S3Driver


def settings(**values) -> Settings:
    return Settings(**values)


def state() -> StorageState:
    return StorageState()


def manager(**values) -> StorageManager:
    return StorageManager(SimpleNamespace(settings=settings(**values), events=None))


def driver_with(handler, **kwargs) -> S3Driver:
    driver = S3Driver(
        bucket="pawabase",
        endpoint="http://minio:9000",
        access_key="key",
        secret_key="secret",
        **kwargs,
    )
    driver._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return driver


# ── the platform default ─────────────────────────────────────────────────


def test_s3_without_an_endpoint_means_aws():
    assert settings(backend="s3").default_storage()["driver"] == "s3"
    assert manager(backend="s3").driver(state(), "avatars").endpoint == "https://s3.us-east-1.amazonaws.com"
    with pytest.raises(ValueError, match="unknown storage driver"):
        manager(backend="floppy").driver(state(), "avatars")


def test_an_endpoint_selects_s3():
    config = settings(
        s3_endpoint="http://minio:9000", s3_access_key="a", s3_secret_key="b"
    ).default_storage()
    assert config["driver"] == "s3"
    assert config["endpoint"] == "http://minio:9000"
    assert config["bucket"] == "pawabase"
    assert config["path_style"] is True


def test_an_explicit_driver_wins_over_the_endpoint():
    assert (
        settings(backend="memory", s3_endpoint="http://x").default_storage()["driver"]
        == "memory"
    )


def test_the_instance_store_is_the_default():
    storage = manager(s3_endpoint="http://minio:9000", s3_bucket="files")
    config = storage.config(state())
    assert config["driver"] == "s3" and config["bucket"] == "files"
    driver = storage.driver(state(), "avatars")
    assert isinstance(driver, S3Driver)
    assert driver.prefix == "avatars/"


# ── the S3 driver ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_ensure_bucket_leaves_an_existing_bucket_alone():
    calls = []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(200)

    assert await driver_with(handler).ensure_bucket() is False
    assert calls == ["HEAD"]


@pytest.mark.asyncio
async def test_ensure_bucket_creates_a_missing_bucket():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(404 if request.method == "HEAD" else 200)

    assert await driver_with(handler).ensure_bucket() is True
    assert calls == [("HEAD", "/pawabase"), ("PUT", "/pawabase")]


@pytest.mark.asyncio
async def test_ensure_bucket_reports_bad_credentials():
    from sillo.storage.errors import StorageError

    with pytest.raises(StorageError, match="access key"):
        await driver_with(lambda request: httpx.Response(403)).ensure_bucket()


@pytest.mark.asyncio
async def test_a_first_write_creates_the_bucket_and_retries():
    made = {"bucket": False}
    calls = []

    def handler(request):
        calls.append(request.method)
        if request.method == "PUT" and request.url.path == "/pawabase":
            made["bucket"] = True
            return httpx.Response(200)
        if request.method == "HEAD":
            return httpx.Response(200 if made["bucket"] else 404)
        if not made["bucket"]:
            return httpx.Response(404, text="<Error><Code>NoSuchBucket</Code></Error>")
        return httpx.Response(200, headers={"etag": '"abc"'})

    async def body():
        yield b"hello"

    stored = await driver_with(handler).write("a.txt", body(), content_type="text/plain")
    assert stored.size == 5 and stored.etag == "abc"
    assert calls == ["PUT", "HEAD", "PUT", "PUT"]


def test_presigned_urls_use_the_public_endpoint():
    driver = driver_with(
        lambda request: httpx.Response(200), public_endpoint="http://localhost:9000"
    )
    url = driver.signed_url("a/b.png")
    assert url.startswith("http://localhost:9000/pawabase/a/b.png?")
    assert "X-Amz-Signature=" in url
    internal = driver_with(lambda request: httpx.Response(200)).signed_url("a/b.png")
    assert internal.startswith("http://minio:9000/pawabase/")


@pytest.mark.asyncio
async def test_prepare_default_reports_a_down_service():
    storage = manager(s3_endpoint="http://127.0.0.1:1", s3_bucket="x")
    message = await storage.prepare_default()
    assert "NOT READY" in message
    assert await manager(backend="memory").prepare_default() == "storage: memory (default)"


# ── live (opt-in) ────────────────────────────────────────────────────────
# PAWABASE_TEST_S3_ENDPOINT=http://127.0.0.1:9000 PAWABASE_TEST_S3_KEY=... PAWABASE_TEST_S3_SECRET=... pytest


@pytest.mark.asyncio
async def test_against_a_real_s3_compatible_service():
    endpoint = os.environ.get("PAWABASE_TEST_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("set PAWABASE_TEST_S3_ENDPOINT to run against MinIO or another S3 service")
    driver = S3Driver(
        bucket=f"pawabase-test-{uuid.uuid4().hex[:8]}",
        endpoint=endpoint,
        access_key=os.environ.get("PAWABASE_TEST_S3_KEY", ""),
        secret_key=os.environ.get("PAWABASE_TEST_S3_SECRET", ""),
        public_endpoint=endpoint,
    )

    async def body():
        yield b"hello"

    try:
        assert await driver.ensure_bucket() is True
        assert (await driver.write("dir/a.txt", body(), content_type="text/plain")).size == 5
        assert b"".join([chunk async for chunk in driver.read("dir/a.txt")]) == b"hello"
        assert [f.key for f in (await driver.page("dir/")).files] == ["dir/a.txt"]
        async with httpx.AsyncClient() as client:
            assert (await client.get(driver.signed_url("dir/a.txt"))).text == "hello"
        assert await driver.delete("dir/a.txt") is True
    finally:
        await driver.close()


# ── local disk: what a self-hosted instance uses until a store is set up ────
def test_without_any_store_files_stay_on_the_instance(tmp_path):
    assert settings(local_path=str(tmp_path)).resolved_backend() == "local"
    assert settings(s3_endpoint="http://x").resolved_backend() == "s3"
    assert settings(s3_role_arn="arn:aws:iam::1:role/r").resolved_backend() == "s3"
    assert settings(s3_access_key="k").resolved_backend() == "s3"


@pytest.mark.asyncio
async def test_the_local_backend_keeps_objects_under_the_prefix_and_bucket(tmp_path):
    storage = manager(local_path=str(tmp_path), s3_prefix="proj/")
    assert (await storage.prepare_default()).startswith("storage: local ")
    driver = storage.driver(state(), "avatars")

    async def body():
        yield b"hello"

    await driver.write("a/b.txt", body(), content_type="text/plain")
    assert (tmp_path / "proj" / "avatars" / "a" / "b.txt").read_bytes() == b"hello"
    assert b"".join([chunk async for chunk in driver.read("a/b.txt")]) == b"hello"
    assert (await driver.stat("a/b.txt")).size == 5
