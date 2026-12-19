"""A document arriving over HTTP: a file upload, a page's address, or plain text."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext

from mindr.connections import reach as connections
from mindr.connections.reach import ToolFailure
from mindr.knowledge import service as knowledge
from mindr.knowledge.documents import DocumentError, extract
from mindr.knowledge.models import KnowledgeBase, KnowledgeDocument

MAX_UPLOAD = 20 * 1024 * 1024


class TextDocument(BaseModel):
    title: str = ""
    #: What identifies it, so adding it again replaces it.
    source: str = Field(default="", max_length=1000)
    text: str | None = None
    #: A web page to read instead of sending text.
    url: str | None = None
    #: Set, only this user's searches find it.
    owner_id: str = ""


async def add_from_request(
    platform: Any,
    env: str,
    base: KnowledgeBase,
    ctx: HttpContext,
    *,
    owner_id: str | None,
    created_by: str,
) -> KnowledgeDocument:
    """A document from a file upload, a page's address or plain text. *owner_id* set means it isn't the sender's to choose."""
    if ctx.headers.get("content-type", "").startswith("multipart/form-data"):
        files = await ctx.files
        upload = files.get("file") or next(iter(files.values()), None)
        if upload is None:
            raise knowledge.KnowledgeError(400, "send the file in a 'file' form field")
        data = await upload.read()
        if len(data) > MAX_UPLOAD:
            raise knowledge.KnowledgeError(
                413, f"a file can be at most {MAX_UPLOAD // (1024 * 1024)} MB"
            )
        name = upload.filename or "document"
        try:
            text = extract(data, filename=name, content_type=upload.content_type or "")
        except DocumentError as error:
            raise knowledge.KnowledgeError(422, str(error)) from error
        return await knowledge.add_document(
            platform,
            env,
            base,
            text=text,
            title=name,
            source="upload",
            source_ref=name,
            owner_id=owner_id or "",
            created_by=created_by,
        )
    body = TextDocument(**(await ctx.json))
    owner = owner_id if owner_id is not None else body.owner_id
    if body.url:
        try:
            page = await connections.read_page(platform, body.url)
        except ToolFailure as error:
            raise knowledge.KnowledgeError(422, str(error)) from error
        return await knowledge.add_document(
            platform,
            env,
            base,
            text=page["content"],
            title=body.title or page["title"] or body.url,
            source="url",
            source_ref=body.source or body.url,
            owner_id=owner,
            created_by=created_by,
        )
    return await knowledge.add_document(
        platform,
        env,
        base,
        text=body.text or "",
        title=body.title,
        source="text",
        source_ref=body.source,
        owner_id=owner,
        created_by=created_by,
    )
