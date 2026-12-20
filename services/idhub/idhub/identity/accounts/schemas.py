"""Request bodies for sign-up and the signed-in person's profile."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

CAPTCHA_TOKEN = Field(
    default=None,
    max_length=4096,
    description="A solved security check, when the environment asks for one. The `x-captcha-token` header works too.",
)


class SignUp(BaseModel):
    captcha_token: str | None = CAPTCHA_TOKEN
    email: str = Field(max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    username: str | None = Field(default=None, max_length=150)
    name: str = Field(default="", max_length=200)
    data: dict[str, Any] = Field(default_factory=dict, description="Initial user_metadata")
    accepted_terms: bool = Field(default=False, description="Required when the environment lists required legal documents")
    redirect_to: str | None = None


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    avatar_url: str | None = Field(default=None, max_length=2048)
    data: dict[str, Any] | None = Field(default=None, description="Merged into user_metadata")
    password: str | None = Field(default=None, max_length=1024)
    current_password: str | None = None
    email: str | None = None
