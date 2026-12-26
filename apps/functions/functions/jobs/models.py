"""What is sent to run work again."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError, model_validator
from sillo import HttpContext

from functions.common.errors import refuse

#: At most this many are run again at once.
MAX_REPLAYED = 500


class Again(BaseModel):
    """Run it as it was, or with other *data*."""

    data: Any = None

    @property
    def changed(self) -> bool:
        return "data" in self.model_fields_set


class Replay(BaseModel):
    """Which ones: by their ids, or every failed one of the last *hours* that was not run again since."""

    ids: list[int] | None = Field(default=None, min_length=1, max_length=MAX_REPLAYED)
    failed: bool = False
    hours: int = Field(default=24, ge=1, le=24 * 30)
    target: str | None = None
    trigger: int | None = None

    @model_validator(mode="after")
    def _which(self) -> Replay:
        if (self.ids is None) == (not self.failed):
            raise ValueError("send either ids or failed")
        return self


async def read_again(ctx: HttpContext) -> Again:
    """The body is optional: without one it runs as it was."""
    sent = await ctx.body
    try:
        return Again.model_validate_json(sent) if sent.strip() else Again()
    except ValidationError as exc:
        raise refuse('Send nothing, or {"data": …}.', "invalid_body") from exc
