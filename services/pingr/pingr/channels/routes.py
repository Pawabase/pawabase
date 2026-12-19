"""Studio's CRUD surface for durable/real channel rules: the DB-backed sibling of the hand-edited
``Environment.settings["realtime"]["channels"]`` JSON list (see ``RealtimeChannelConfig``). Unlike the
``definitions.py`` kinds, these rows are not branch-versioned — a channel rule is operational configuration,
checked on every publish/subscribe, not something you'd want to leave stranded on a feature branch.
"""

from __future__ import annotations

from typing import Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pingr.channels.models import RealtimeChannelConfig
from pingr.hub import Realtime

Kind = Literal["public", "private", "presence", "protected", "ephemeral", "durable"]


class ChannelBody(BaseModel):
    pattern: str = Field(min_length=1, max_length=200)
    kind: Kind = "public"
    subscribe: str = Field(default="authenticated", max_length=64)
    publish: str = Field(default="authenticated", max_length=64)
    presence: bool = True
    history: int = Field(default=50, ge=0, le=1000)
    message_size_limit: int = Field(default=0, ge=0)
    publish_rate_limit: int = Field(default=0, ge=0)
    subscription_limit: int = Field(default=0, ge=0)
    retention_seconds: int = Field(default=0, ge=0)
    description: str = Field(default="", max_length=300)


class ChannelPatch(BaseModel):
    kind: Kind | None = None
    subscribe: str | None = Field(default=None, max_length=64)
    publish: str | None = Field(default=None, max_length=64)
    presence: bool | None = None
    history: int | None = Field(default=None, ge=0, le=1000)
    message_size_limit: int | None = Field(default=None, ge=0)
    publish_rate_limit: int | None = Field(default=None, ge=0)
    subscription_limit: int | None = Field(default=None, ge=0)
    retention_seconds: int | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, max_length=300)


def register(r: Router, realtime: Realtime) -> None:
    base = "/envs/{env}/realtime-channels"
    platform = realtime.platform

    async def environment(ctx: HttpContext, env: str) -> None:
        """Refuse a key that does not reach *env*, and an environment that does not exist."""
        manage(ctx, env)
        await platform.settings(env)

    async def changed(ctx: HttpContext, env: str, action: str, target: str, pattern: str) -> None:
        realtime.forget_rules(env)
        await platform.events.audit(env, action, target=target, actor=actor(ctx), details={"pattern": pattern})

    async def row_of(ctx: HttpContext, env: str, channel_id: str) -> RealtimeChannelConfig:
        await environment(ctx, env)
        row = await RealtimeChannelConfig.get_or_none(id=channel_id, env=env)
        if row is None:
            raise HTTPException(status_code=404, detail="no such channel rule")
        return row

    @r.get(base, tags=["realtime"], summary="Durable channel rules, as real records")
    async def list_channels(ctx: HttpContext, env: str):
        await environment(ctx, env)
        rows = await RealtimeChannelConfig.filter(env=env)
        return {"data": [row.describe() for row in rows]}

    @r.post(
        base,
       
        tags=["realtime"],
        request_model=ChannelBody,
        summary="Add a channel rule",
    )
    async def add_channel(ctx: HttpContext, env: str, payload: ChannelBody):
        await environment(ctx, env)
        if await RealtimeChannelConfig.get_or_none(env=env, pattern=payload.pattern):
            raise HTTPException(
                status_code=409, detail=f"a rule for {payload.pattern!r} already exists"
            )
        row = await RealtimeChannelConfig.create(env=env, **payload.model_dump())
        await changed(ctx, env, "realtime.channel_added", row.id, row.pattern)
        return created(row.describe())

    @r.patch(
        f"{base}/{{channel_id}}",
       
        tags=["realtime"],
        request_model=ChannelPatch,
        summary="Change a channel rule",
    )
    async def patch_channel(ctx: HttpContext, env: str, channel_id: str, payload: ChannelPatch):
        row = await row_of(ctx, env, channel_id)
        for key, value in payload.model_dump(exclude_unset=True).items():
            setattr(row, key, value)
        await row.save()
        await changed(ctx, env, "realtime.channel_changed", row.id, row.pattern)
        return row.describe()

    @r.delete(
        f"{base}/{{channel_id}}", tags=["realtime"], summary="Delete a channel rule"
    )
    async def delete_channel(ctx: HttpContext, env: str, channel_id: str):
        row = await row_of(ctx, env, channel_id)
        pattern = row.pattern
        await row.delete()
        await changed(ctx, env, "realtime.channel_removed", channel_id, pattern)
        return no_content()
