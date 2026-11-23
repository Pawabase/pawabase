"""The S3 driver retries a connection that never opens, and says so plainly when the service stays unreachable."""

import httpx
import pytest

from pawabase_server.infra.storage import s3
from pawabase_server.infra.storage.s3 import S3Driver, StorageUnreachable


async def _chunks():
    yield b"hello\n"


def _driver(handler) -> S3Driver:
    driver = S3Driver(
        bucket="b",
        endpoint="https://store.example",
        region="RegionOne",
        access_key="k",
        secret_key="s",
    )
    driver._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return driver


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    async def sleep(_):
        return None

    monkeypatch.setattr(s3.asyncio, "sleep", sleep)


async def test_a_connection_that_times_out_is_tried_again():
    calls = []

    def handler(request):
        calls.append(request.method)
        if len(calls) < 3:
            raise httpx.ConnectTimeout("no answer", request=request)
        return httpx.Response(200, headers={"etag": '"abc"'})

    stored = await _driver(handler).write("a.txt", _chunks(), content_type="text/plain")
    assert stored.size == 6 and calls == ["PUT", "PUT", "PUT"]


async def test_an_unreachable_service_is_a_clear_storage_error():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    driver = _driver(handler)
    with pytest.raises(StorageUnreachable, match="could not be reached"):
        await driver.exists("a.txt")
    with pytest.raises(StorageUnreachable):
        async for _ in driver.read("a.txt"):
            pass


async def test_a_read_that_opens_on_the_second_try_streams_normally():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("no answer", request=request)
        return httpx.Response(200, content=b"file body")

    body = b"".join([chunk async for chunk in _driver(handler).read("a.txt")])
    assert body == b"file body" and len(calls) == 2


async def test_a_bucket_not_made_yet_lists_as_empty():
    def handler(request):
        return httpx.Response(404, text="<Error><Code>NoSuchBucket</Code></Error>")

    page = await _driver(handler).page("env/test/")
    assert page.files == () and page.prefixes == () and page.cursor == ""
