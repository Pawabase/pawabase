"""What is sent to make and change an address other services send to."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from functions.jobs.models import MAX_REPLAYED
from functions.webhooks.names import NAME

#: Names that are this service's own addresses.
TAKEN = {"manage"}
Kind = Literal["stripe", "paystack", "github", "shopify", "slack", "standard", "hmac", "token", "none"]


class Options(BaseModel):
    """What ``hmac`` and ``token`` need to know; the services known by name need none of it."""

    header: str = Field(default="", max_length=100)
    algorithm: Literal["sha256", "sha512", "sha1"] = "sha256"
    encoding: Literal["hex", "base64"] = "hex"
    #: What stands before the signature, such as ``sha256=``.
    prefix: str = Field(default="", max_length=20)
    #: The header with the message's own id, to notice one that comes twice.
    id_header: str = Field(default="", max_length=100)


class ChangeSource(BaseModel):
    kind: Kind | None = None
    #: What the sender signs with. Never shown again.
    secret: str | None = Field(default=None, max_length=1000)
    options: Options | None = None
    #: The function that is run with each message. Without one they are only kept.
    function: str | None = Field(default=None, max_length=63)
    enabled: bool | None = None


class NewSource(ChangeSource):
    name: str = Field(pattern=NAME)
    kind: Kind = "standard"
    options: Options = Field(default_factory=Options)
    enabled: bool = True

    @model_validator(mode="after")
    def _whole(self) -> NewSource:
        if self.name in TAKEN:
            raise ValueError("that name is taken")
        return self


class ReplayReceived(BaseModel):
    """These messages, or without *ids* every one whose function failed in the last *hours*."""

    ids: list[int] | None = Field(default=None, min_length=1, max_length=MAX_REPLAYED)
    source: str | None = None
    hours: int = Field(default=24, ge=1, le=24 * 30)
