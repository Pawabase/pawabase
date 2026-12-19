"""Studio's object routes, under ``/platform/v1/envs/{env}/buckets/{bucket}``.

A bucket's rules about types and size still apply here; its access policies do not.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException
from sillo.storage import FileNotFound, StorageError, UnsafeKey
from sillo.storage.paths import normalise

from binx.buckets.state import EnvironmentState
from binx.container import binx_of
from binx.delivery import transform
from binx.delivery.reader import SERVICE
from binx.links import shares
from binx.links.models import ObjectShare
from binx.objects import folders
from binx.objects.body import body_stream, limited
from binx.objects.routes import page_view
from binx.store.s3 import StorageUnreachable

BASE = "/envs/{env}/buckets/{bucket}"


class MoveBody(BaseModel):
    source: str = Field(min_length=1, max_length=1024)
    target: str = Field(min_length=1, max_length=1024)


class FolderBody(BaseModel):
    prefix: str = Field(min_length=1, max_length=1024)


async def service_bucket(ctx: HttpContext, env: str, bucket: str) -> tuple[EnvironmentState, Any]:
    """The bucket with Studio's own authority, once the caller is known to manage the environment."""
    manage(ctx, env)
    binx = binx_of(ctx)
    state = await binx.states.load(env)
    return state, binx.storage.bucket(state, bucket, credential=SERVICE)


async def audit(ctx: HttpContext, action: str, env: str, target: str) -> None:
    await binx_of(ctx).events.audit(env, f"storage.{action}", target=target, actor=actor(ctx))


def object_key(ctx: HttpContext) -> str:
    key = ctx.query_params.get("key", "")
    if not key:
        raise HTTPException(400, "pass the object's key as ?key=")
    return key


def folder_root(prefix: str) -> str:
    try:
        return folders.clean(prefix)
    except UnsafeKey as exc:
        raise HTTPException(400, "a folder needs a safe name") from exc


async def _marker() -> AsyncIterator[bytes]:
    """The bytes of a folder marker: written once to make a folder exist, never served."""
    yield folders.MARKER_BODY


def register_platform(r: Router) -> None:
    @r.get(f"{BASE}/objects", tags=["storage"], summary="List objects in a bucket")
    async def objects(ctx: HttpContext, env: str, bucket: str):
        state, held = await service_bucket(ctx, env, bucket)
        q = ctx.query_params
        try:
            page = await held.page(q.get("prefix", ""), cursor=q.get("cursor", ""), limit=min(int(q.get("limit", 100)), 1000))
        except StorageError as exc:
            raise HTTPException(502, "the storage provider could not be reached; try again") from exc
        return page_view(ctx, state, bucket, page)

    @r.get(f"{BASE}/object", tags=["storage"], summary="One object's details: metadata, gateway URL, visibility")
    async def object_details(ctx: HttpContext, env: str, bucket: str):
        state, held = await service_bucket(ctx, env, bucket)
        key = object_key(ctx)
        if folders.is_marker(key):
            raise HTTPException(404, "no such object")
        try:
            info = await held.stat(key)
        except (FileNotFound, UnsafeKey) as exc:
            raise HTTPException(404, "no such object") from exc
        except StorageError as exc:
            raise HTTPException(502, "the storage provider could not be reached") from exc
        model = state.buckets[bucket]
        name = info.key.rsplit("/", 1)[-1]
        links = await ObjectShare.filter(env=env, bucket=bucket, key=info.key).all()
        return {
            "bucket": bucket,
            "key": info.key,
            "name": name,
            "extension": name.rsplit(".", 1)[-1].lower() if "." in name else "",
            "size": info.size,
            "content_type": info.content_type,
            "declared_type": info.declared_type,
            "etag": info.etag,
            "modified": info.modified,
            #: S3-compatible stores record the last modification and nothing earlier.
            "created": None,
            "provider": held.driver.name,
            "url": binx_of(ctx).storage.object_url(state, bucket, info.key),
            "visibility": "public" if model.public or model.read_policy == "public" else "restricted",
            "transforms": transform.settings(model.transforms),
            "transformable": info.content_type in transform.SOURCES,
            "shares": sum(1 for row in links if shares.status(row) == "active"),
        }

    @r.put(f"{BASE}/object", tags=["storage"], summary="Upload or replace an object as Studio (the bucket's access policies do not apply)")
    async def put_object(ctx: HttpContext, env: str, bucket: str):
        state, held = await service_bucket(ctx, env, bucket)
        storage = binx_of(ctx).storage
        key = object_key(ctx)
        source, content_type = await body_stream(ctx)
        body = limited(source, storage.environment_limit(env), "the upload is larger than this environment allows")
        try:
            replacing = await held.driver.exists(normalise(key))
            stored = await held.put(key, body, content_type=content_type)
        except StorageUnreachable as exc:
            raise HTTPException(502, "the storage provider could not be reached; try the upload again") from exc
        except (UnsafeKey, StorageError) as exc:
            raise HTTPException(400, str(exc)) from exc
        storage.variants.purge(env, bucket, stored.key)
        await audit(ctx, "replaced" if replacing else "uploaded", env, f"{bucket}/{stored.key}")
        return {
            "bucket": bucket,
            "key": stored.key,
            "size": stored.size,
            "content_type": stored.content_type,
            "etag": stored.etag,
            "replaced": replacing,
            "url": storage.object_url(state, bucket, stored.key),
        }

    @r.post(f"{BASE}/object/move", tags=["storage"], request_model=MoveBody, summary="Rename or move an object inside its bucket")
    async def move_object(ctx: HttpContext, env: str, bucket: str, payload: MoveBody):
        state, held = await service_bucket(ctx, env, bucket)
        storage = binx_of(ctx).storage
        try:
            source = normalise(payload.source)
            target = normalise(payload.target)
            if source == target:
                raise HTTPException(400, "the new key is the same as the old one")
            if await held.driver.exists(target):
                raise HTTPException(409, "an object with that key already exists")
            info = await held.stat(source)
            await held.put(target, held.get(source), content_type=info.content_type)
            await held.delete(source)
        except FileNotFound as exc:
            raise HTTPException(404, "no such object") from exc
        except (UnsafeKey, StorageError) as exc:
            raise HTTPException(400, str(exc)) from exc
        storage.variants.purge(env, bucket, source)
        await shares.revoke_object(env, bucket, source)
        await audit(ctx, "moved", env, f"{bucket}/{source} -> {target}")
        return {"bucket": bucket, "key": target, "url": storage.object_url(state, bucket, target)}

    @r.delete(f"{BASE}/objects/{{key:path}}", tags=["storage"], summary="Delete an object")
    async def delete_object(ctx: HttpContext, env: str, bucket: str, key: str):
        _, held = await service_bucket(ctx, env, bucket)
        if not await held.delete(key, signed=True):
            raise HTTPException(status_code=404, detail="no such object")
        binx_of(ctx).storage.variants.purge(env, bucket, key)
        await shares.revoke_object(env, bucket, key)
        await audit(ctx, "deleted", env, f"{bucket}/{key}")
        return no_content()

    @r.post(f"{BASE}/folders", tags=["storage"], request_model=FolderBody, summary="Create an empty folder (a marker object under the prefix)")
    async def create_folder(ctx: HttpContext, env: str, bucket: str, payload: FolderBody):
        _, held = await service_bucket(ctx, env, bucket)
        root = folder_root(payload.prefix)
        if await held.driver.exists(root):
            raise HTTPException(409, "an object already has that name")
        marker = folders.marker_key(root)
        # Written on the driver, not held.put: a folder must not answer to the bucket's accepted types. Idempotent besides.
        if not await held.driver.exists(marker):
            await held.driver.write(marker, _marker(), content_type="application/octet-stream", declared_type="")
        await audit(ctx, "folder.created", env, f"{bucket}/{root}/")
        return {"bucket": bucket, "prefix": f"{root}/", "key": marker}

    @r.delete(f"{BASE}/folders/{{prefix:path}}", tags=["storage"], summary="Delete an empty folder")
    async def delete_folder(ctx: HttpContext, env: str, bucket: str, prefix: str):
        _, held = await service_bucket(ctx, env, bucket)
        root = folder_root(prefix)
        marker = folders.marker_key(root)
        if not await held.driver.exists(marker):
            raise HTTPException(status_code=404, detail="no such folder")
        page = await held.page(f"{root}/", limit=1000)
        if page.prefixes or any(not folders.is_marker(f.key) for f in page.files):
            raise HTTPException(409, "the folder is not empty")
        await held.driver.delete(marker)
        await audit(ctx, "folder.deleted", env, f"{bucket}/{root}/")
        return no_content()
