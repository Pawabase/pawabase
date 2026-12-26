"""``/functions/v1/manage/function-values``."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content

from functions.common.errors import refuse
from functions.container import managing

NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
#: Names under this are the platform's own.
RESERVED = "PAWABASE_"


class Value(BaseModel):
    value: str = Field(max_length=32_000)


def register(r: Router) -> None:
    @r.get("/function-values", tags=["functions"], summary="The names of the values functions are given")
    async def values(ctx: HttpContext):
        return {"data": await managing(ctx).values.names()}

    @r.put("/function-values/{name}", tags=["functions"], request_model=Value, summary="Set a value. It is sealed, and never shown again")
    async def set_value(ctx: HttpContext, name: str, payload: Value):
        f = managing(ctx)
        if not NAME.match(name) or name.startswith(RESERVED):
            raise refuse(f"A name is capital letters, digits and _, and does not begin with {RESERVED}.", "invalid_name")
        await f.values.set(name, payload.value)
        return no_content()

    @r.delete("/function-values/{name}", tags=["functions"], summary="Remove a value")
    async def delete_value(ctx: HttpContext, name: str):
        await managing(ctx).values.delete(name)
        return no_content()
