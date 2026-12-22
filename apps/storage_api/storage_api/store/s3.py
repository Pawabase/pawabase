"""An S3-compatible driver for Sillo storage.

Sillo's storage defines the driver contract (``write``, ``read``, ``stat``,
``delete``, ``page``, ``close``) and ships local and memory drivers. Its
documentation describes an S3 driver the 1.0 release does not include, so
Pawabase provides one against the same contract. It works with AWS S3, MinIO,
Cloudflare R2, Backblaze B2, DigitalOcean Spaces, Wasabi and Ceph: each is a
different ``endpoint``.

Requests are signed with AWS Signature Version 4 (HMAC-SHA256), done here in
a few dozen lines rather than by pulling in boto3.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import hmac
import re
import ssl
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote, urlencode, urlparse

import httpx
from gatekit import span
from sillo.storage.base import Driver, FileInfo, Page, Stored
from sillo.storage.errors import FileNotFound, StorageError

from storage_api.store.lease import Lease, LeaseError

#: How long to wait for a connection to open before trying again, and how many tries. Some object stores (Nobus's, seen
#: 2026-11-23) now and then leave a new connection unanswered; a short connect timeout and a retry hide that from uploads.
CONNECT_TIMEOUT = 5.0
TRIES = 3
PART_SIZE = 64 * 1024 * 1024  # a larger object goes up in pieces this size (S3 allows 5 MB to 5 GB a piece, 10,000 pieces)
#: Failures where the request never reached the service, so sending it again is safe.
UNREACHED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class StorageUnreachable(StorageError):
    """The storage service could not be reached (after retrying). Answered as 502 by the routes, not 500."""


CHUNK = 64 * 1024
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def _sign(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


class S3Driver(Driver):
    """Objects in an S3-compatible bucket.

    Args:
        bucket: The remote bucket name.
        endpoint: The service URL (empty for AWS: ``https://s3.<region>.amazonaws.com``).
        region: The signing region.
        access_key, secret_key: Credentials.
        prefix: A key prefix, so several Pawabase buckets can share one remote bucket.
        path_style: Address the bucket in the path (MinIO, Ceph) instead of the host.
        public_endpoint: The origin browsers reach the service at, used only for
            presigned URLs. Set it when ``endpoint`` is an internal address (the
            ``minio`` container) that a client outside the network cannot resolve.
        ca_cert: A PEM certificate to trust for this service alone (a server with its
            own certificate, such as a dedicated project's storage): only it is trusted.
    """

    name = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint: str = "",
        region: str = "us-east-1",
        access_key: str = "",
        secret_key: str = "",
        prefix: str = "",
        path_style: bool = True,
        public_endpoint: str = "",
        timeout: float = 60.0,
        ca_cert: str = "",
        lease: Lease | None = None,
    ) -> None:
        super().__init__()
        if not bucket:
            raise ValueError("the s3 driver needs a bucket")
        self.bucket = bucket
        self.region = region or "us-east-1"
        self.endpoint = (endpoint or f"https://s3.{self.region}.amazonaws.com").rstrip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.lease = lease  # when set, the keys are the lease's (temporary, from Cloud) and the two above are unused
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.path_style = path_style
        self.public_endpoint = public_endpoint.rstrip("/")
        verify: ssl.SSLContext | bool = (
            ssl.create_default_context(cadata=ca_cert) if ca_cert else True
        )
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)), verify=verify
        )

    # ── addressing and signing ───────────────────────────────────────────

    def _url(self, key: str = "", *, public: bool = False) -> tuple[str, str]:
        parsed = urlparse((public and self.public_endpoint) or self.endpoint)
        object_path = quote(self.prefix + key, safe="/~") if key else ""
        if self.path_style:
            host = parsed.netloc
            path = f"/{self.bucket}/{object_path}" if key else f"/{self.bucket}"
        else:
            host = f"{self.bucket}.{parsed.netloc}"
            path = f"/{object_path}"
        return f"{parsed.scheme}://{host}{path}", path

    def _keys(self) -> tuple[str, str, str]:
        """``(access key, secret key, session token)`` to sign with now."""
        return self.lease.current() if self.lease else (self.access_key, self.secret_key, "")

    async def _renew(self) -> None:
        """Make sure a leased key is in date before signing."""
        if self.lease is not None:
            try:
                await self.lease.ensure()
            except LeaseError as error:
                raise StorageUnreachable(f"the storage key could not be renewed: {error}") from error

    def _signing_key(self, day: str) -> bytes:
        key = _sign(f"AWS4{self._keys()[1]}".encode(), day)
        key = _sign(key, self.region)
        key = _sign(key, "s3")
        return _sign(key, "aws4_request")

    def _headers(
        self,
        method: str,
        url: str,
        path: str,
        query: dict[str, str] | None = None,
        *,
        payload_hash: str = EMPTY_SHA256,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        now = dt.datetime.now(dt.UTC)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        day = now.strftime("%Y%m%d")
        host = urlparse(url).netloc
        headers = {
            "host": host,
            "x-amz-date": stamp,
            "x-amz-content-sha256": payload_hash,
            **{k.lower(): v for k, v in (extra or {}).items()},
        }
        access, _, token = self._keys()
        if token:
            headers["x-amz-security-token"] = token
        signed = ";".join(sorted(headers))
        canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
        canonical_query = urlencode(sorted((query or {}).items()), quote_via=quote, safe="~")
        canonical = "\n".join(
            [method, path, canonical_query, canonical_headers, signed, payload_hash]
        )
        scope = f"{day}/{self.region}/s3/aws4_request"
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        signature = hmac.new(self._signing_key(day), to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders={signed}, Signature={signature}"
        )
        headers.pop("host")
        return headers

    async def _request(
        self,
        method: str,
        key: str = "",
        *,
        query: dict[str, str] | None = None,
        content: Any = None,
        payload_hash: str = EMPTY_SHA256,
        extra: dict[str, str] | None = None,
    ) -> httpx.Response:
        url, path = self._url(key)
        await self._renew()
        with span("storage", f"s3 {method} {key or self.bucket}") as step:
            for attempt in range(TRIES):
                # signed again each time: the signature carries the time
                headers = self._headers(
                    method, url, path, query, payload_hash=payload_hash, extra=extra
                )
                try:
                    response = await self._client.request(
                        method, url, params=query, content=content, headers=headers
                    )
                except UNREACHED as exc:
                    if attempt + 1 == TRIES:
                        step.set(error=type(exc).__name__)
                        raise StorageUnreachable(
                            f"the storage service could not be reached ({type(exc).__name__}); try again"
                        ) from exc
                    await asyncio.sleep(0.3 * 2**attempt)
                    continue
                step.set(status=response.status_code, attempts=attempt + 1)
                return response
        raise AssertionError("unreachable")

    # ── the contract ─────────────────────────────────────────────────────

    async def ensure_bucket(self) -> bool:
        """Create the remote bucket when it does not exist.

        Idempotent: an existing bucket (``200`` on ``HEAD``, or ``409`` on
        ``PUT``) is left alone. That is what lets a fresh MinIO work with no
        setup step.

        Returns:
            ``True`` when this call created the bucket.

        Raises:
            StorageError: The service refused (bad credentials, no permission).
        """
        if self.lease is not None:  # the shared bucket is made by Cloud; a project's key could not make or inspect it anyway
            return False
        head = await self._request("HEAD")
        if head.status_code < 300:
            return False
        if head.status_code in (401, 403):
            raise StorageError(
                f"s3 refused access to bucket {self.bucket!r} ({head.status_code}): check the access key and secret"
            )
        body = (
            ""
            if self.region == "us-east-1"
            else f"<CreateBucketConfiguration><LocationConstraint>{self.region}</LocationConstraint></CreateBucketConfiguration>"
        )
        payload = body.encode()
        response = await self._request(
            "PUT", content=payload, payload_hash=hashlib.sha256(payload).hexdigest()
        )
        if response.status_code in (200, 409):
            return response.status_code == 200
        raise StorageError(
            f"could not create bucket {self.bucket!r} ({response.status_code}): {response.text[:200]}"
        )

    async def write(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        *,
        content_type: str = "",
        declared_type: str = "",
    ) -> Stored:
        # S3 needs the length and digest before the body, so nothing is sent until a whole piece is in hand. A small object is one PUT; a
        # big one is a multipart upload of PART_SIZE pieces, so memory never holds more than one piece however large the object is.
        resolved = content_type or "application/octet-stream"
        extra = {"content-type": resolved}
        if declared_type:
            extra["x-amz-meta-declared-type"] = declared_type
        pending = bytearray()
        size = 0
        upload: str | None = None
        etags: list[tuple[int, str]] = []
        try:
            async for chunk in stream:
                pending += chunk
                size += len(chunk)
                while len(pending) >= PART_SIZE:
                    if upload is None:
                        upload = await self._begin_multipart(key, extra)
                    piece = bytes(pending[:PART_SIZE])
                    del pending[:PART_SIZE]
                    etags.append((len(etags) + 1, await self._put_part(key, upload, len(etags) + 1, piece)))
            if upload is None:
                body = bytes(pending)
                digest = hashlib.sha256(body).hexdigest()
                single = {**extra, "content-length": str(size)}
                response = await self._request("PUT", key, content=body, payload_hash=digest, extra=single)
                if response.status_code == 404 and "NoSuchBucket" in response.text:
                    # A first upload to a fresh service: make the bucket, once, and retry.
                    await self.ensure_bucket()
                    response = await self._request("PUT", key, content=body, payload_hash=digest, extra=single)
                if response.status_code >= 300:
                    raise StorageError(f"s3 refused the write ({response.status_code}): {response.text[:200]}")
                return Stored(key, size, resolved, response.headers.get("etag", "").strip('"'))
            if pending:
                etags.append((len(etags) + 1, await self._put_part(key, upload, len(etags) + 1, bytes(pending))))
            return Stored(key, size, resolved, await self._finish_multipart(key, upload, etags))
        except BaseException:
            if upload is not None:
                with contextlib.suppress(Exception):
                    await self._request("DELETE", key, query={"uploadId": upload})
            raise

    async def _begin_multipart(self, key: str, extra: dict[str, str]) -> str:
        response = await self._request("POST", key, query={"uploads": ""}, extra=extra)
        if response.status_code == 404 and "NoSuchBucket" in response.text:
            await self.ensure_bucket()
            response = await self._request("POST", key, query={"uploads": ""}, extra=extra)
        found = re.search(r"<UploadId>([^<]+)</UploadId>", response.text)
        if response.status_code >= 300 or not found:
            raise StorageError(f"s3 refused to start a large upload ({response.status_code}): {response.text[:200]}")
        return found.group(1)

    async def _put_part(self, key: str, upload: str, number: int, piece: bytes) -> str:
        response = await self._request(
            "PUT", key, query={"partNumber": str(number), "uploadId": upload}, content=piece,
            payload_hash=hashlib.sha256(piece).hexdigest(), extra={"content-length": str(len(piece))},
        )
        if response.status_code >= 300:
            raise StorageError(f"s3 refused part {number} of a large upload ({response.status_code}): {response.text[:200]}")
        return response.headers.get("etag", "")

    async def _finish_multipart(self, key: str, upload: str, etags: list[tuple[int, str]]) -> str:
        parts = "".join(f"<Part><PartNumber>{n}</PartNumber><ETag>{tag}</ETag></Part>" for n, tag in etags)
        body = f"<CompleteMultipartUpload>{parts}</CompleteMultipartUpload>".encode()
        for attempt in range(6):
            response = await self._request(
                "POST", key, query={"uploadId": upload}, content=body, payload_hash=hashlib.sha256(body).hexdigest(),
                extra={"content-type": "application/xml", "content-length": str(len(body))},
            )
            # a store that has just taken the last piece may not list it yet; finishing again a moment later is allowed
            if response.status_code == 400 and "InvalidPart" in response.text and attempt < 5:
                await asyncio.sleep(1.5 * 2**attempt)
                continue
            break
        # S3 can answer 200 and still carry an error in the body
        if response.status_code >= 300 or "<Error>" in response.text:
            raise StorageError(f"s3 could not finish a large upload ({response.status_code}): {response.text[:200]}")
        found = re.search(r"<ETag>&quot;?([^<&]+)&quot;?</ETag>|<ETag>\"?([^<\"]+)\"?</ETag>", response.text)
        return (found.group(1) or found.group(2)) if found else ""

    async def read(self, key: str) -> AsyncIterator[bytes]:
        async for chunk in self._stream_get(key):
            yield chunk

    async def _stream_get(
        self, key: str, extra: dict[str, str] | None = None
    ) -> AsyncIterator[bytes]:
        """A GET streamed in chunks. Opening it is retried like any request; once bytes flow it is not (they were sent)."""
        url, path = self._url(key)
        await self._renew()
        for attempt in range(TRIES):
            headers = self._headers("GET", url, path, extra=extra)
            try:
                async with self._client.stream("GET", url, headers=headers) as response:
                    if response.status_code == 404:
                        raise FileNotFound(key)
                    if response.status_code >= 300:
                        raise StorageError(f"s3 refused the read ({response.status_code})")
                    async for chunk in response.aiter_bytes(CHUNK):
                        yield chunk
                return
            except UNREACHED as exc:
                if attempt + 1 == TRIES:
                    raise StorageUnreachable(
                        f"the storage service could not be reached ({type(exc).__name__}); try again"
                    ) from exc
                await asyncio.sleep(0.3 * 2**attempt)

    async def read_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        """Stream bytes ``start``..``end`` (inclusive) so a seek in a video fetches only what it plays."""
        async for chunk in self._stream_get(key, extra={"range": f"bytes={start}-{end}"}):
            yield chunk

    async def stat(self, key: str) -> FileInfo:
        response = await self._request("HEAD", key)
        if response.status_code == 404:
            raise FileNotFound(key)
        if response.status_code >= 300:
            raise StorageError(f"s3 refused the stat ({response.status_code})")
        modified = response.headers.get("last-modified")
        timestamp = 0.0
        if modified:
            try:
                timestamp = (
                    dt.datetime.strptime(modified, "%a, %d %b %Y %H:%M:%S %Z")
                    .replace(tzinfo=dt.UTC)
                    .timestamp()
                )
            except ValueError:
                timestamp = 0.0
        return FileInfo(
            key=key,
            size=int(response.headers.get("content-length", 0)),
            content_type=response.headers.get("content-type", "application/octet-stream"),
            modified=timestamp,
            etag=response.headers.get("etag", "").strip('"'),
            declared_type=response.headers.get("x-amz-meta-declared-type", ""),
        )

    async def delete(self, key: str) -> bool:
        if not await self.exists(key):
            return False
        # An eventually consistent service (OpenStack Swift's S3 API, as Nobus runs) can answer a delete with 404 just after a write while
        # the object is still there: a 404 counts only once the object is really gone.
        for attempt in range(4):
            response = await self._request("DELETE", key)
            if response.status_code >= 300 and response.status_code != 404:
                raise StorageError(f"s3 refused the delete ({response.status_code})")
            if response.status_code != 404 or not await self.exists(key):
                return True
            await asyncio.sleep(0.5 * (attempt + 1))
        raise StorageError("s3 kept the object after deleting it")

    async def page(self, prefix: str = "", *, cursor: str = "", limit: int = 100) -> Page:
        query = {
            "list-type": "2",
            "prefix": self.prefix + prefix,
            "delimiter": "/",
            "max-keys": str(max(1, min(limit, 1000))),
        }
        if cursor:
            query["continuation-token"] = cursor
        response = await self._request("GET", "", query=query)
        if response.status_code == 404 and "NoSuchBucket" in response.text:
            # The bucket is not made yet at this service (made on the first write, as after a move to a new storage
            # service): nothing is stored, so the listing is empty rather than an error.
            return Page(files=(), prefixes=(), cursor="")
        if response.status_code >= 300:
            raise StorageError(f"s3 refused the listing ({response.status_code})")
        root = ET.fromstring(response.text)
        strip = len(self.prefix)
        files = []
        for item in root.findall(f"{NS}Contents"):
            key = item.findtext(f"{NS}Key", "")[strip:]
            modified = item.findtext(f"{NS}LastModified", "")
            try:
                timestamp = dt.datetime.fromisoformat(modified.replace("Z", "+00:00")).timestamp()
            except ValueError:
                timestamp = 0.0
            files.append(
                FileInfo(
                    key=key,
                    size=int(item.findtext(f"{NS}Size", "0")),
                    modified=timestamp,
                    etag=item.findtext(f"{NS}ETag", "").strip('"'),
                )
            )
        prefixes = tuple(
            p.findtext(f"{NS}Prefix", "")[strip:] for p in root.findall(f"{NS}CommonPrefixes")
        )
        next_cursor = (
            root.findtext(f"{NS}NextContinuationToken", "")
            if root.findtext(f"{NS}IsTruncated") == "true"
            else ""
        )
        return Page(files=tuple(files), prefixes=prefixes, cursor=next_cursor)

    async def close(self) -> None:
        await self._client.aclose()

    def signed_url(
        self,
        key: str,
        *,
        method: str = "GET",
        expires_in: int = 300,
        content_type: str = "",
        max_bytes: int = 0,
    ) -> str:
        """A presigned S3 URL (SigV4 query signing).

        S3 presigned URLs cannot bound the upload size, so uploads that must be
        size-limited go through Pawabase's own signed upload route instead.
        """
        url, path = self._url(key, public=True)
        now = dt.datetime.now(dt.UTC)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        day = now.strftime("%Y%m%d")
        scope = f"{day}/{self.region}/s3/aws4_request"
        host = urlparse(url).netloc
        signed_headers = "host"
        query = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self._keys()[0]}/{scope}",
            "X-Amz-Date": stamp,
            "X-Amz-Expires": str(max(1, min(expires_in, 604800))),
            "X-Amz-SignedHeaders": signed_headers,
        }
        if self._keys()[2]:
            query["X-Amz-Security-Token"] = self._keys()[2]
        if content_type and method.upper() == "PUT":
            query["X-Amz-SignedHeaders"] = signed_headers = "content-type;host"
        canonical_query = urlencode(sorted(query.items()), quote_via=quote, safe="~")
        canonical_headers = f"host:{host}\n"
        if signed_headers == "content-type;host":
            canonical_headers = f"content-type:{content_type}\nhost:{host}\n"
        canonical = "\n".join(
            [
                method.upper(),
                path,
                canonical_query,
                canonical_headers,
                signed_headers,
                "UNSIGNED-PAYLOAD",
            ]
        )
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        signature = hmac.new(self._signing_key(day), to_sign.encode(), hashlib.sha256).hexdigest()
        return f"{url}?{canonical_query}&X-Amz-Signature={signature}"

    async def capabilities(self) -> dict[str, object]:
        return {"signed_urls": True, "server_side_copy": False, "driver": "s3"}
