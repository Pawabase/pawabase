"""What is sent to make and change a webhook."""

from __future__ import annotations

from pydantic import BaseModel, Field

from functions.webhooks.names import NAME


class NewWebhook(BaseModel):
    name: str = Field(pattern=NAME)
    url: str = Field(max_length=2000)
    events: list[str] = Field(min_length=1, max_length=50)
    #: Sent along with every message, such as the key the other side asks for. Never shown again.
    headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    enabled: bool = True


class ChangeWebhook(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    events: list[str] | None = Field(default=None, min_length=1, max_length=50)
    #: Replaces all of them.
    headers: dict[str, str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None


class NewSecret(BaseModel):
    #: Sign with the old secret as well for a day, so the other side can change over.
    keep_old: bool = True
