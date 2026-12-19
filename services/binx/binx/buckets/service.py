"""Defining buckets: validation, and the bookkeeping every change shares."""

from __future__ import annotations

from typing import Any

from gatekit import actor
from pydantic import BaseModel, Field
from sillo import HttpContext
from sillo.exceptions import HTTPException
from tortoise.exceptions import IntegrityError
from vetto.engine import PolicyError

from binx.buckets.models import Bucket
from binx.container import Binx, binx_of
from binx.delivery import transform
from binx.usage import quotas

POLICIES = ("read_policy", "write_policy", "list_policy", "update_policy", "delete_policy")


class BucketBody(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    description: str = ""
    public: bool = False
    read_policy: Any = None
    write_policy: Any = None
    accepts: list[str] = Field(default_factory=list)
    max_bytes: int = Field(default=0, ge=0)
    signed_uploads: bool = True
    signed_downloads: bool = False
    #: Who may list, replace and delete. Unset follows ``read_policy`` (list) and ``write_policy`` (replace, delete).
    list_policy: Any = None
    update_policy: Any = None
    delete_policy: Any = None
    #: Delivery transformation settings; see ``delivery/transform.py``. ``{}`` is the defaults.
    transforms: dict[str, Any] = Field(default_factory=dict)
    #: ``max-age`` seconds for objects the gateway serves; 0 revalidates every time.
    cache_max_age: int = Field(default=0, ge=0, le=365 * 24 * 3600)


async def validate(binx: Binx, env: str, body: BucketBody) -> dict[str, Any]:
    """The columns of a definition, or a 422 that says what is wrong with it."""
    engine = await binx.states.engine(env)
    for label in POLICIES:
        value = getattr(body, label)
        if value is None:
            continue
        try:
            handler = engine.resolve_ref(value).handler
        except PolicyError as exc:
            raise HTTPException(status_code=422, detail=f"{label}: {exc}") from exc
        if handler is not None:
            raise HTTPException(status_code=422, detail=f"{label}: bucket policies are JSON conditions")
    try:
        transforms = transform.validate_settings(body.transforms)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"transforms: {exc}") from exc
    return {**body.model_dump(), "transforms": transforms}


async def changed(ctx: HttpContext, env: str, action: str, name: str) -> None:
    """A definition changed (``created``, ``updated``, ``deleted``): reload it everywhere, say so, and audit it."""
    binx = binx_of(ctx)
    await binx.states.bump(env)
    await binx.events.emit(env, f"buckets.{action}", {"name": name}, actor=actor(ctx), subject=name)
    await binx.events.audit(env, f"buckets.{action}", target=name, actor=actor(ctx))


async def create(ctx: HttpContext, env: str, body: BucketBody) -> Bucket:
    binx = binx_of(ctx)
    data = await validate(binx, env, body)
    if await Bucket.filter(env=env, name=body.name).exists():
        raise HTTPException(status_code=409, detail="bucket already exists")
    await quotas.check_buckets((await binx.registry.settings(env)).get("project_limits") or {})
    try:
        bucket = await Bucket.create(env=env, **data)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="bucket already exists") from exc
    await changed(ctx, env, "created", bucket.name)
    return bucket


async def ensure(ctx: HttpContext, env: str, body: BucketBody) -> tuple[Bucket, bool]:
    """The bucket called ``body.name``, made from *body* when it is missing. One that exists is left as its owner set it."""
    found = await Bucket.get_or_none(env=env, name=body.name)
    if found is not None:
        return found, False
    try:
        return await create(ctx, env, body), True
    except HTTPException as exc:
        if exc.status_code == 409 and (found := await Bucket.get_or_none(env=env, name=body.name)) is not None:
            return found, False  # made by another request meanwhile
        raise
