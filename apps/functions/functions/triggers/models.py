"""What is sent to make and change a trigger."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from functions.events.names import EVENT_PATTERN
from functions.triggers.schedule import is_cron, is_timezone


class NewTrigger(BaseModel):
    kind: Literal["event", "schedule"]
    #: The events that start it: ``orders.created``, or ``orders.*``.
    event: str | None = Field(default=None, pattern=EVENT_PATTERN)
    #: When it runs: ``0 9 * * 1`` in *timezone*, or *every* so many seconds.
    cron: str | None = Field(default=None, max_length=100)
    every: int | None = Field(default=None, ge=60, le=31 * 24 * 3600)
    timezone: str = "UTC"
    #: What a scheduled run is given.
    data: Any = None
    enabled: bool = True

    @model_validator(mode="after")
    def _whole(self) -> NewTrigger:
        if self.kind == "event":
            if not self.event:
                raise ValueError("say which event starts it")
            return self
        if (self.cron is None) == (self.every is None):
            raise ValueError("send either cron or every")
        if self.cron is not None and not is_cron(self.cron):
            raise ValueError("that is not a cron expression: five parts, such as 0 9 * * 1")
        if not is_timezone(self.timezone):
            raise ValueError(f"there is no time zone called {self.timezone}")
        return self


class ChangeTrigger(BaseModel):
    event: str | None = Field(default=None, pattern=EVENT_PATTERN)
    cron: str | None = None
    every: int | None = None
    timezone: str | None = None
    data: Any = None
    enabled: bool | None = None
