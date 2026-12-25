"""What Analytics shows about the files a project holds: which bucket, what kind, which are largest and when they were added.

The store is asked, since the database keeps no list of files. A walk stops at :data:`MOST` files, and its answer is kept for a minute.
"""

from __future__ import annotations

import asyncio
import heapq
import mimetypes
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit import manage
from sillo import HttpContext, Router

from storage_api.container import StorageApi, storage_api_of
from storage_api.objects import folders
from storage_api.usage.quotas import storage_used

MOST = 20_000
KEPT_SECONDS = 60
LISTED = 10
DAYS = 30
DOCUMENTS = ("pdf", "msword", "officedocument", "opendocument", "rtf", "ms-excel", "ms-powerpoint", "epub")
ARCHIVES = ("zip", "tar", "gzip", "x-7z", "x-rar", "bzip")
DATA = ("json", "xml", "csv", "sql", "parquet", "yaml")

_kept: dict[int, tuple[float, dict[str, Any]]] = {}
_lock = asyncio.Lock()


def kind_of(key: str, content_type: str = "") -> str:
    """What a file is to the person who stored it. Its name decides first: a store lists files without their type."""
    known = (mimetypes.guess_type(key)[0] or content_type or "").lower()
    family = known.split("/", 1)[0]
    if family in ("image", "video", "audio"):
        return {"image": "Images", "video": "Video", "audio": "Audio"}[family]
    for name, words in (("Documents", DOCUMENTS), ("Archives", ARCHIVES), ("Data", DATA)):
        if any(word in known for word in words):
            return name
    return "Text" if family == "text" else "Other"


async def files_of(driver: Any, most: int):
    """Every file of a bucket once, up to *most* of them."""
    seen: set[str] = set()
    pending = [""]
    while pending:
        prefix, cursor = pending.pop(), ""
        while True:
            page = await driver.page(prefix, cursor=cursor, limit=1000)
            for info in page.files:
                if info.key not in seen and not folders.is_marker(info.key):
                    if len(seen) >= most:
                        return
                    seen.add(info.key)
                    yield info
            pending.extend(p for p in page.prefixes if p != prefix)
            if not page.cursor:
                break
            cursor = page.cursor


async def read(storage_api: StorageApi) -> dict[str, Any]:
    state = await storage_api.states.load()
    today = datetime.now(UTC).date()
    days = {(today - timedelta(days=n)).isoformat(): {"files": 0, "bytes": 0} for n in reversed(range(DAYS))}
    kinds: dict[str, Counter[str]] = {}
    buckets, largest, total = [], [], 0
    left = MOST
    for name in state.buckets:
        files = size = 0
        newest = 0.0
        if left > 0:
            async for info in files_of(storage_api.storage.driver(state, name), left):
                held = int(info.size or 0)
                files, size = files + 1, size + held
                kind = kinds.setdefault(kind_of(info.key, info.content_type or ""), Counter())
                kind["files"] += 1
                kind["bytes"] += held
                entry = (held, name, info.key)
                heapq.heappush(largest, entry) if len(largest) < LISTED else heapq.heappushpop(largest, entry)
                if info.modified:
                    newest = max(newest, info.modified)
                    if day := days.get(datetime.fromtimestamp(info.modified, UTC).date().isoformat()):
                        day["files"] += 1
                        day["bytes"] += held
        left -= files
        total += size
        buckets.append({"name": name, "public": bool(state.buckets[name].public), "files": files, "bytes": size, "last_added": datetime.fromtimestamp(newest, UTC).isoformat() if newest else None})
    return {
        "bytes": total,
        "files": MOST - left,
        "complete": left > 0,
        "buckets": sorted(buckets, key=lambda b: (-b["bytes"], b["name"])),
        "kinds": sorted(({"kind": kind, **count} for kind, count in kinds.items()), key=lambda k: -k["bytes"]),
        "largest": [{"bucket": bucket, "key": key, "bytes": held} for held, bucket, key in sorted(largest, reverse=True)],
        "added": [{"t": f"{day}T00:00:00+00:00", **count} for day, count in days.items()],
    }


def register_manage(r: Router) -> None:
    @r.get("/storage-used", tags=["storage"], summary="How many bytes of files the project holds, as its plan counts them")
    async def used(ctx: HttpContext):
        manage(ctx)
        return {"bytes": await storage_used(storage_api_of(ctx))}

    @r.get("/storage-insights", tags=["storage"], summary="What the project's files are and how much they take")
    async def storage_insights(ctx: HttpContext):
        manage(ctx)
        storage_api = storage_api_of(ctx)
        async with _lock:  # two people looking are one walk
            at, answer = _kept.get(id(storage_api), (0.0, {}))
            if not answer or time.monotonic() - at > KEPT_SECONDS:
                answer = await read(storage_api)
                _kept.clear()
                _kept[id(storage_api)] = (time.monotonic(), answer)
        return answer
