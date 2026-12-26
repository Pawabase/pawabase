"""What is sent to make, change and try a function."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

NAME = r"^[a-z][a-z0-9-]{0,62}$"
Access = Literal["key", "user", "public"]
STARTER = """export default async (request, { env, user }) => {
  const { name = "world" } = request.method === "POST" ? await request.json() : {};
  console.log("Saying hello to", name);

  return Response.json({ message: `Hello, ${name}` });
};
"""


class NewFunction(BaseModel):
    name: str = Field(pattern=NAME)
    source: str = STARTER
    access: Access = "key"


class Change(BaseModel):
    source: str | None = None
    #: Versions to use instead of the ones it has: ``{"zod": "3.23.8"}``, or ``latest``. Deploys again.
    packages: dict[str, str] | None = None
    access: Access | None = None
    #: With ``access: user``: only people with one of these roles.
    roles: list[str] | None = Field(default=None, max_length=50)
    #: Whether the code gets ``admin`` (the project's data past every policy) and ``sql``.
    admin: bool | None = None
    sql: bool | None = None


class Try(BaseModel):
    #: Code to run instead of what is deployed.
    source: str | None = None
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    path: str = Field(default="", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""
