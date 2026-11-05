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

from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.tools.base import Context, Offer, tool
from pawabase_server.ai.gateway import GatewayError
from pawabase_server.ai.providers import ProviderError, refusal
from pawabase_server.db.models import Bucket, Environment
from pawabase_server.environments.state import bump

BUCKET = "agent-images"
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MAX_BYTES = 20 * 1024 * 1024
SERVER = {"is_service": True, "role": "service", "scopes": []}
ASPECT_RATIOS = ("1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16")


async def _bucket(ctx: Context) -> Any:
    """The environment's state with the images bucket in it, making the bucket the first time."""
    state = await ctx.platform.state(ctx.env)
    if BUCKET in state.buckets:
        return state
    environment = await Environment.get(name=ctx.env)
    await Bucket.get_or_create(
        environment=environment,
        name=BUCKET,
        defaults={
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
    await bump(environment.id)
    return await ctx.platform.state(ctx.env)


async def _keep(ctx: Context, data: bytes, media_type: str) -> str:
    state = await _bucket(ctx)
    kind = media_type if media_type in EXTENSIONS else "image/png"
    key = f"{datetime.now(UTC):%Y-%m}/{secrets.token_hex(10)}.{EXTENSIONS[kind]}"

    async def body() -> Any:
        yield data

    await ctx.platform.storage.bucket(state, BUCKET, credential=SERVER).put(
        key, body(), content_type=kind
    )
    return ctx.platform.storage.object_url(state, BUCKET, key)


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
