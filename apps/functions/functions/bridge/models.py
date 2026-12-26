"""What the code of a function sends when it uses its second argument."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

#: The longest something is cached or put off for: 30 days.
LONGEST = 30 * 24 * 3600


class Can(BaseModel):
    policy: str = Field(max_length=200)
    record: dict[str, Any] | None = None


class Sql(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    params: list[Any] = Field(default_factory=list)


class Cache(BaseModel):
    do: Literal["get", "set", "delete", "increment"]
    key: str = Field(min_length=1, max_length=500)
    value: Any = None
    by: int = 1
    ttl: int | None = Field(default=None, ge=1, le=LONGEST)


class Emit(BaseModel):
    type: str = Field(max_length=128)
    data: Any = None


class Queue(BaseModel):
    name: str
    data: Any = None
    delay: float = Field(default=0, ge=0, le=LONGEST)
