"""The bytes of an upload."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sillo import HttpContext
from sillo.exceptions import HTTPException
from sillo.storage import stream_upload


async def body_stream(ctx: HttpContext) -> tuple[AsyncIterator[bytes], str]:
    """The upload: a multipart ``file`` field, or the raw request body."""
    content_type = ctx.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        files = await ctx.files
        upload = files.get("file") or next(iter(files.values()), None)
        if upload is None:
            raise HTTPException(status_code=400, detail="send the file in a 'file' form field")
        return stream_upload(upload), upload.content_type or ""
    return ctx.stream(), content_type


async def limited(
    source: AsyncIterator[bytes], limit: int, message: str = "the upload is larger than this URL allows"
) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in source:
        total += len(chunk)
        if limit and total > limit:
            raise HTTPException(status_code=413, detail=message)
        yield chunk
