"""Moving a plane's files to another S3-compatible server (MinIO, Ceph, R2, S3) while it keeps serving.

``sync`` copies every bucket and object that the new server doesn't have yet or has differently (by size and checksum), keeping each
object's content type and the type its uploader declared. It can be run any number of times; each run copies only what changed. The
move is: sync while the plane runs, switch the plane to the new server, sync once more to catch what was uploaded to the old one during
the switch, then ``verify``. Objects deleted from the old server meanwhile are reported by ``verify``, not deleted from the new one.
"""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from pawabase_server.infra.storage.s3 import NS, S3Driver
from pawabase_server.plane.pg import MoveError

Log = Callable[[str], None]


@dataclass(frozen=True)
class Server:
    """An S3-compatible server and credentials that may list, read and write every bucket on it."""

    endpoint: str
    access_key: str
    secret_key: str
    region: str = "us-east-1"
    path_style: bool = True

    def bucket(self, name: str) -> S3Driver:
        return S3Driver(
            bucket=name,
            endpoint=self.endpoint,
            region=self.region,
            access_key=self.access_key,
            secret_key=self.secret_key,
            path_style=self.path_style,
        )

    def shown(self) -> str:
        return f"{self.access_key}@{self.endpoint}"


async def buckets(server: Server) -> list[str]:
    """Every bucket on the server (ListBuckets)."""
    driver = server.bucket("listing")
    url = server.endpoint.rstrip("/") + "/"
    headers = driver._headers("GET", url, "/")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise MoveError(f"cannot reach {server.shown()}: {type(exc).__name__}") from exc
    finally:
        await driver.close()
    if response.status_code >= 300:
        raise MoveError(
            f"{server.shown()} refused to list its buckets ({response.status_code}): {response.text[:200]}"
        )
    root = ET.fromstring(response.text)
    return sorted(b.findtext(f"{NS}Name", "") for b in root.iter(f"{NS}Bucket"))


async def objects(driver: S3Driver) -> AsyncIterator[dict[str, Any]]:
    """Every object in a bucket, at every depth: key, size and checksum."""
    cursor = ""
    while True:
        query = {"list-type": "2", "max-keys": "1000"}
        if cursor:
            query["continuation-token"] = cursor
        response = await driver._request("GET", "", query=query)
        if response.status_code == 404:
            return
        if response.status_code >= 300:
            raise MoveError(
                f"listing {driver.bucket} failed ({response.status_code}): {response.text[:200]}"
            )
        root = ET.fromstring(response.text)
        for item in root.findall(f"{NS}Contents"):
            yield {
                "key": item.findtext(f"{NS}Key", ""),
                "size": int(item.findtext(f"{NS}Size", "0")),
                "etag": item.findtext(f"{NS}ETag", "").strip('"'),
            }
        if root.findtext(f"{NS}IsTruncated") != "true":
            return
        cursor = root.findtext(f"{NS}NextContinuationToken", "")


def _same(old: dict[str, Any], new: dict[str, Any] | None) -> bool:
    if new is None or old["size"] != new["size"]:
        return False
    # A multipart upload's checksum ("…-3") depends on how it was split, so two servers can differ for the same bytes.
    if "-" in old["etag"] or "-" in new["etag"]:
        return True
    return old["etag"] == new["etag"]


async def _index(driver: S3Driver) -> dict[str, dict[str, Any]]:
    return {item["key"]: item async for item in objects(driver)}


async def _ensure(driver: S3Driver) -> None:
    response = await driver._request("HEAD", "")
    if response.status_code == 404:
        await driver.ensure_bucket()


async def sync(
    old: Server,
    new: Server,
    log: Log,
    *,
    only: list[str] | None = None,
    workers: int = 8,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy whatever the new server lacks or holds differently. Returns, per bucket, what was copied and what was already there."""
    names = await buckets(old)
    if only:
        missing = sorted(set(only) - set(names))
        if missing:
            raise MoveError(f"no bucket {', '.join(missing)} on {old.shown()}")
        names = [n for n in names if n in only]
    report: dict[str, Any] = {}
    for name in names:
        source, target = old.bucket(name), new.bucket(name)
        try:
            totals = await _sync_bucket(source, target, workers=workers, dry_run=dry_run)
        finally:
            await source.close()
            await target.close()
        report[name] = totals
        verb = "would copy" if dry_run else "copied"
        log(
            f"{name}: {totals['objects']} object(s), {_size(totals['bytes'])}; {verb} {totals['copied']} ({_size(totals['copied_bytes'])})"
            + (f", {len(totals['failed'])} FAILED" if totals["failed"] else "")
        )
        for failure in totals["failed"][:5]:
            log(f"  {failure}")
    return report


async def _sync_bucket(
    source: S3Driver, target: S3Driver, *, workers: int, dry_run: bool
) -> dict[str, Any]:
    """One bucket: list it, and copy (with *workers* at once) each object the target lacks or holds differently."""
    if not dry_run:
        await _ensure(target)
    there = await _index(target) if not dry_run else {}
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=workers * 4)
    totals: dict[str, Any] = {
        "objects": 0,
        "bytes": 0,
        "copied": 0,
        "copied_bytes": 0,
        "failed": [],
    }

    async def copy() -> None:
        while (item := await queue.get()) is not None:
            try:
                info = await source.stat(item["key"])
                await target.write(
                    item["key"],
                    source.read(item["key"]),
                    content_type=info.content_type,
                    declared_type=info.declared_type,
                )
                totals["copied"] += 1
                totals["copied_bytes"] += item["size"]
            except Exception as exc:  # one object failing must not stop the rest
                totals["failed"].append(f"{item['key']}: {type(exc).__name__}: {exc}"[:200])

    tasks = [asyncio.create_task(copy()) for _ in range(workers)] if not dry_run else []
    async for item in objects(source):
        totals["objects"] += 1
        totals["bytes"] += item["size"]
        if _same(item, there.get(item["key"])):
            continue
        if dry_run:
            totals["copied"] += 1
            totals["copied_bytes"] += item["size"]
        else:
            await queue.put(item)
    for _ in tasks:
        await queue.put(None)
    await asyncio.gather(*tasks)
    return totals


async def verify(old: Server, new: Server, *, only: list[str] | None = None) -> dict[str, Any]:
    """Per bucket: objects and bytes on each server, objects missing from the new one or different, and objects only the new one has."""
    names = [n for n in await buckets(old) if not only or n in only]
    out: dict[str, Any] = {}
    for name in names:
        source, target = old.bucket(name), new.bucket(name)
        try:
            a, b = await _index(source), await _index(target)
        finally:
            await source.close()
            await target.close()
        out[name] = {
            "objects": len(a),
            "bytes": sum(i["size"] for i in a.values()),
            "new_objects": len(b),
            "new_bytes": sum(i["size"] for i in b.values()),
            "missing": sorted(k for k in a if k not in b)[:50],
            "different": sorted(k for k in a if k in b and not _same(a[k], b[k]))[:50],
            "only_new": sorted(k for k in b if k not in a)[:50],
        }
    return out


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
