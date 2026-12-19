"""Making images with pydantic_ai's image models (GPT Image, Imagen, Gemini), kept in the environment's storage.

The picture goes into a public ``agent-images`` bucket, made the first time it's needed, and the agent gets its address back, so it can
hand the link to whoever asked. The bucket is an ordinary bucket afterwards.
"""

from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime
from typing import Any

from pydantic_ai.exceptions import UserError

from mindr.agents.tools.base import Context, Offer, tool
from mindr.connections.reach import ToolFailure
from mindr.gateway.gateway import GatewayError
from mindr.gateway.providers import ProviderError, refusal
from mindr.platform.services import ServiceError, segment

BUCKET = "agent-images"
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MAX_BYTES = 20 * 1024 * 1024
ASPECT_RATIOS = ("1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16")


async def _bucket(ctx: Context) -> None:
    """The images bucket, made in binx the first time."""
    await ctx.platform.services.request(
        "POST",
        "/storage/v1/admin/buckets/ensure",
        env=ctx.env,
        json={
            "name": BUCKET,
            "description": "Images your agents made. Made for you; change it like any bucket.",
            "public": True,
            "write_policy": "service",
            "update_policy": "service",
            "delete_policy": "service",
            "accepts": list(EXTENSIONS),
            "max_bytes": MAX_BYTES,
            "cache_max_age": 86400,
        },
    )


async def _keep(ctx: Context, data: bytes, media_type: str) -> str:
    await _bucket(ctx)
    kind = media_type if media_type in EXTENSIONS else "image/png"
    key = f"{datetime.now(UTC):%Y-%m}/{secrets.token_hex(10)}.{EXTENSIONS[kind]}"

    try:
        stored = await ctx.platform.services.request(
            "PUT", f"/storage/v1/object/{BUCKET}/{key}", env=ctx.env, content=data, headers={"content-type": kind}
        )
    except ServiceError as error:
        raise ToolFailure(error.message) from error
    return stored.get("url") or f"{ctx.platform.settings.public_url}/storage/v1/object/public/{segment(ctx.env)}/{BUCKET}/{key}"


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    try:
        provider, model = await ctx.platform.ai.image_model(
            ctx.env, spec["provider"], spec["model"]
        )
    except (GatewayError, ProviderError) as error:
        raise ToolFailure(error.message) from error

    async def generate(prompt: str, aspect_ratio: str | None = None) -> Any:
        started = time.perf_counter()
        try:
            result = await model.generate(
                prompt, settings={"aspect_ratio": aspect_ratio} if aspect_ratio else None
            )
        except UserError as error:
            raise ToolFailure(str(error)) from error
        except Exception as error:  # the provider's own refusal, said plainly
            failure = refusal(error)
            await ctx.platform.ai.record(
                ctx.env, spec["model"], None, provider, "image", started, {},
                status=failure.status, error=failure.message, actor=ctx.caller.user_id, source="agent",
            )  # fmt: skip
            raise ToolFailure(failure.message) from error
        await ctx.platform.ai.record(
            ctx.env,
            spec["model"],
            None,
            provider,
            "image",
            started,
            {},
            actor=ctx.caller.user_id,
            source="agent",
        )
        urls = [
            await _keep(ctx, image.content.data, image.content.media_type)
            for image in result.images
        ]
        return {"images": urls}

    offer.functions.append(
        tool(
            "generate_image",
            spec.get("description")
            or "Make an image from a description. Give the address it returns to whoever asked.",
            {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "What the image should show, in detail.",
                    },
                    "aspect_ratio": {"type": "string", "enum": list(ASPECT_RATIOS)},
                },
                "required": ["prompt"],
            },
            generate,
        )
    )
