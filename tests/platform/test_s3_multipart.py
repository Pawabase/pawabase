"""A large object goes up in pieces, a small one in a single request, and a failed large upload is abandoned."""

import re

import httpx
import pytest

from pawabase_server.infra.storage import s3
from pawabase_server.infra.storage.s3 import S3Driver, StorageError


def _driver(handler) -> S3Driver:
    driver = S3Driver(bucket="b", endpoint="https://store.example", region="RegionOne", access_key="k", secret_key="s", path_style=True)
    driver._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return driver


async def _chunks(*parts: bytes):
    for part in parts:
        yield part


class FakeS3:
    def __init__(self, fail_part: int | None = None):
        self.parts: dict[int, bytes] = {}
        self.calls: list[str] = []
        self.fail_part = fail_part

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        self.calls.append(f"{request.method} {'&'.join(sorted(query))}")
        if request.method == "POST" and "uploads" in query:
            return httpx.Response(200, text="<InitiateMultipartUploadResult><UploadId>u1</UploadId></InitiateMultipartUploadResult>")
        if request.method == "PUT" and "partNumber" in query:
            number = int(query["partNumber"])
            if number == self.fail_part:
                return httpx.Response(500, text="boom")
            self.parts[number] = request.content
            return httpx.Response(200, headers={"etag": f'"etag{number}"'})
        if request.method == "POST" and "uploadId" in query:
            listed = re.findall(r"<PartNumber>(\d+)</PartNumber><ETag>([^<]+)</ETag>", request.content.decode())
            assert [int(n) for n, _ in listed] == sorted(self.parts)
            return httpx.Response(200, text='<CompleteMultipartUploadResult><ETag>"whole-1"</ETag></CompleteMultipartUploadResult>')
        if request.method == "DELETE" and "uploadId" in query:
            self.parts.clear()
            return httpx.Response(204)
        return httpx.Response(200, headers={"etag": '"single"'})


async def test_a_large_object_is_uploaded_in_pieces_and_put_back_together(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 10)
    fake = FakeS3()
    data = bytes(range(256)) * 1  # 256 bytes -> 25 full pieces and a remainder
    stored = await _driver(fake).write("big.dump", _chunks(data[:100], data[100:]))
    assert b"".join(fake.parts[n] for n in sorted(fake.parts)) == data
    assert len(fake.parts) == 26 and stored.size == 256 and stored.etag == "whole-1"
    assert fake.calls[0].startswith("POST uploads") and fake.calls[-1] == "POST uploadId"


async def test_a_small_object_is_one_request(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 1000)
    fake = FakeS3()
    stored = await _driver(fake).write("small.txt", _chunks(b"hello"))
    assert fake.calls == ["PUT "] and stored.size == 5 and stored.etag == "single"


async def test_an_object_of_exactly_one_piece_is_still_whole(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 5)
    fake = FakeS3()
    await _driver(fake).write("edge", _chunks(b"12345"))
    assert sorted(fake.parts) == [1]  # the piece filled the buffer, so it went the multipart way and finished with no remainder


async def test_a_failed_piece_abandons_the_upload(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 10)
    fake = FakeS3(fail_part=2)
    with pytest.raises(StorageError, match="part 2"):
        await _driver(fake).write("big.dump", _chunks(b"x" * 100))
    assert fake.calls[-1] == "DELETE uploadId" and not fake.parts


async def test_finishing_is_retried_while_the_store_does_not_list_the_last_piece_yet(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 10)

    async def no_wait(_):
        return None

    monkeypatch.setattr(s3.asyncio, "sleep", no_wait)

    class Late(FakeS3):
        refusals = 2

        def __call__(self, request):
            if request.method == "POST" and "uploadId" in dict(request.url.params) and self.refusals:
                self.refusals -= 1
                return httpx.Response(400, text="<Error><Code>InvalidPart</Code></Error>")
            return super().__call__(request)

    fake = Late()
    stored = await _driver(fake).write("big.dump", _chunks(b"x" * 25))
    assert stored.etag == "whole-1" and fake.refusals == 0  # refused twice, accepted the third time


async def test_finishing_gives_up_after_the_retries(monkeypatch):
    monkeypatch.setattr(s3, "PART_SIZE", 10)

    async def no_wait(_):
        return None

    monkeypatch.setattr(s3.asyncio, "sleep", no_wait)

    class Never(FakeS3):
        def __call__(self, request):
            if request.method == "POST" and "uploadId" in dict(request.url.params):
                return httpx.Response(400, text="<Error><Code>InvalidPart</Code></Error>")
            return super().__call__(request)

    with pytest.raises(StorageError, match="finish"):
        await _driver(Never()).write("big.dump", _chunks(b"x" * 25))
