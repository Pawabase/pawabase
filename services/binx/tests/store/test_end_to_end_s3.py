"""The whole API over the S3 driver and a small in-memory S3: where objects land, and what a deleted environment leaves behind."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from xml.sax.saxutils import escape

import httpx
import pytest

from binx.buckets.models import Bucket
from binx.lifecycle.environments import handle
from binx.links.models import ObjectShare
from binx.store.s3 import S3Driver

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class FakeS3:
    """One bucket called ``pawabase``: PUT, GET (ranges), HEAD, DELETE and ListObjectsV2 with two keys to a page."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str, datetime]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256")
        key = request.url.path.removeprefix("/pawabase").removeprefix("/")
        if not key:
            return self.listing(dict(request.url.params))
        if request.method == "PUT":
            self.objects[key] = (request.content, request.headers["content-type"], datetime.now(UTC))
            return httpx.Response(200, headers={"etag": f'"{len(request.content)}"'})
        if key not in self.objects:
            return httpx.Response(404)
        if request.method == "DELETE":
            del self.objects[key]
            return httpx.Response(204)
        data, kind, modified = self.objects[key]
        headers = {"content-type": kind, "etag": f'"{len(data)}"', "last-modified": format_datetime(modified, usegmt=True)}
        if request.method == "HEAD":
            return httpx.Response(200, headers={**headers, "content-length": str(len(data))})
        if wanted := request.headers.get("range"):
            start, end = wanted.removeprefix("bytes=").split("-")
            return httpx.Response(206, headers=headers, content=data[int(start) : int(end) + 1])
        return httpx.Response(200, headers=headers, content=data)

    def listing(self, query: dict[str, str]) -> httpx.Response:
        prefix, entries = query["prefix"], {}
        for key in sorted(k for k in self.objects if k.startswith(query["prefix"])):
            inner, slash, _ = key[len(prefix) :].partition("/")
            entries[prefix + inner + slash] = not slash
        names = [n for n in entries if n > query.get("continuation-token", "")]
        page, more = names[:2], len(names) > 2
        files = "".join(
            f"<Contents><Key>{escape(n)}</Key><Size>{len(self.objects[n][0])}</Size>"
            f"<LastModified>{self.objects[n][2].isoformat()}</LastModified></Contents>"
            for n in page
            if entries[n]
        )
        folders = "".join(f"<CommonPrefixes><Prefix>{escape(n)}</Prefix></CommonPrefixes>" for n in page if not entries[n])
        token = f"<NextContinuationToken>{escape(page[-1])}</NextContinuationToken>" if more else ""
        body = f"{files}{folders}{token}<IsTruncated>{str(more).lower()}</IsTruncated>"
        return httpx.Response(200, text=f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{body}</ListBucketResult>')


@pytest.fixture
def overrides():
    return {"backend": "s3", "s3_endpoint": "http://store.test", "s3_access_key": "k", "s3_secret_key": "s", "s3_prefix": "acme/"}


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    original = S3Driver.__init__

    def connected(self, **kwargs):
        original(self, **kwargs)
        self._client = httpx.AsyncClient(transport=httpx.MockTransport(fake))

    monkeypatch.setattr(S3Driver, "__init__", connected)
    return fake


@pytest.fixture
async def store(s3, api):
    for env in ("development", "staging"):
        await api.studio.post(f"/platform/v1/envs/{env}/buckets", json={"name": "media", "public": True, "write_policy": "authenticated"})
        for n in range(3):
            path = f"/storage/v1/object/media/{n}/a.png"
            sent = await api.http.put(path, content=PNG, headers={**api.context_headers(env, role="service"), "content-type": "image/png"})
            assert sent.status_code == 201, sent.text
    return api


async def deleted(api, env, at=None):
    at = at or datetime.now(UTC)
    await handle(api.binx, {"type": "environment.deleted", "env": env, "id": "1", "time": at.isoformat(), "data": {"environment": env}})


async def test_objects_are_kept_by_prefix_environment_and_bucket(store, s3):
    assert "acme/development/media/0/a.png" in s3.objects and "acme/staging/media/0/a.png" in s3.objects
    url = "/storage/v1/files/development/media/0/a.png"
    assert (await store.http.get(url)).content == PNG
    part = await store.http.get(url, headers={"range": "bytes=1-3"})
    assert part.status_code == 206 and part.content == b"PNG"
    first = await store.studio.get("/platform/v1/envs/development/buckets/media/objects?limit=2")
    assert first["prefixes"] == ["0/", "1/"] and first["cursor"]
    rest = await store.studio.get("/platform/v1/envs/development/buckets/media/objects", params={"cursor": first["cursor"]})
    assert rest["prefixes"] == ["2/"] and rest["cursor"] == ""


async def test_a_deleted_environment_takes_its_objects_buckets_and_links(store, s3):
    await store.studio.post("/platform/v1/envs/staging/buckets/media/shares", json={"key": "0/a.png"})
    await store.environments("development")
    await deleted(store, "staging")
    assert sorted(s3.objects) == [f"acme/development/media/{n}/a.png" for n in range(3)]
    assert await store.db(lambda: Bucket.all().values_list("env", flat=True)) == ["development"]
    assert await store.db(lambda: ObjectShare.all().count()) == 0
    assert (await store.http.get("/storage/v1/files/staging/media/0/a.png")).status_code == 404
    await deleted(store, "staging")  # delivered twice: nothing more happens
    assert len(s3.objects) == 3


async def test_a_late_event_spares_an_environment_made_again_since(store, s3):
    await deleted(store, "staging", at=datetime.now(UTC) - timedelta(hours=1))  # staging is in the registry: it exists again
    assert len(s3.objects) == 6
    assert (await store.http.get("/storage/v1/files/staging/media/0/a.png")).status_code == 200
