"""The Studio API's door on the public listener: a token Pawabase Cloud signed for one project, checked on every request.

Studio runs in the browser as part of Pawabase Cloud's dashboard. Cloud checks who is asking and whether their organization owns the project,
then signs a short-lived token (HS256 with ``PAWABASE_STUDIO_API_SECRET``, ``iss=pawabase-cloud``, ``aud=studio-api``, a ``project``
claim, at most fifteen minutes). The browser sends it as ``Authorization: Bearer …``; a ``GET`` may carry it as ``?access_token=`` instead,
for what an ``<img>`` or a download link opens. Nothing is remembered between requests.

Every request is then held to the project's environments by the same allow-list Studio uses (:mod:`.scope`), and fails closed.
The realtime socket is the one exception: it carries a single-use ticket, which only a request that passed this gate can get.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import jwt

from nesto.control.studio.scope import ProjectScope

logger = logging.getLogger("nesto.studio.gate")

ISSUER, AUDIENCE = "pawabase-cloud", "studio-api"
MAX_TOKEN_SECONDS = 15 * 60
PROJECT = re.compile(r"[A-Za-z0-9_-]{8,64}")
#: Routes every confined token may call: what the project's Studio is opened with.
SESSION = "/studio/session"
SOCKET = "/studio/ws/realtime"


def claims_of(token: str, secret: str) -> dict[str, Any] | None:
    """A valid Studio token's claims (it names a well-formed project and lives no longer than a session), or ``None``."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "project"]},
        )
    except jwt.PyJWTError:
        return None
    if (
        claims["exp"] - time.time() > MAX_TOKEN_SECONDS
    ):  # a token that lives for days is a key, not a session
        return None
    return claims if PROJECT.fullmatch(str(claims["project"])) else None


def project_of(token: str, secret: str) -> str | None:
    """The project a valid token is for, or ``None``."""
    claims = claims_of(token, secret)
    return str(claims["project"]) if claims else None


def person_of(claims: dict[str, Any]) -> str | None:
    """Who is signed in to Studio, when the dashboard said (its token's ``sub`` is their email)."""
    subject = str(claims.get("sub") or "").strip()
    return subject if "@" in subject and len(subject) <= 254 else None


def token_of(scope: dict[str, Any]) -> str:
    headers = dict(scope.get("headers", ()))
    value = headers.get(b"authorization", b"").decode("latin-1")
    if value.lower().startswith("bearer "):
        return value[7:].strip()
    if scope.get("method") == "GET":
        for item in scope.get("query_string", b"").decode("latin-1").split("&"):
            name, _, found = item.partition("=")
            if name == "access_token":
                return found
    return ""


def studio_path(path: str) -> str:
    """The path as the allow-list knows it: Studio's own pages are ``/envs/…``, served here under ``/studio``."""
    return path[len("/studio") :] if path.startswith("/studio/envs/") else path


class StudioTokenGate:
    """ASGI middleware around the Studio API."""

    def __init__(self, app: Any, secret: str, scope: ProjectScope) -> None:
        self.app = app
        self.secret = secret
        self.scope = scope

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not path.startswith("/studio/"):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket" and path == SOCKET:
            await self.app(scope, receive, send)
            return
        if not self.secret:
            await self._refuse(
                scope,
                send,
                401,
                b'{"error":"studio_token_required","message":"Open Studio again from your dashboard."}',
            )
            return
        claims = claims_of(token_of(scope), self.secret)
        project = str(claims["project"]) if claims else None
        if project is None:
            await self._refuse(
                scope,
                send,
                401,
                b'{"error":"studio_token_required","message":"Open Studio again from your dashboard."}',
            )
            return
        scope["studio_project"] = project
        scope["studio_person"] = person_of(claims)
        await self._gated(scope, receive, send, project, path)

    async def _gated(self, scope, receive, send, project: str, path: str) -> None:
        if path == SESSION:
            allowed = True
        else:
            # The allow-list reads the path from the scope; it sees Studio's own spelling of it.
            view = {**scope, "path": studio_path(path)}
            allowed = await self.scope.guard(view, project)
            scope["studio_envs"] = view.get("studio_envs", frozenset())
        if not allowed:
            logger.warning(
                "Studio request outside its project refused: project=%s path=%s", project, path
            )
            await self._refuse(
                scope,
                send,
                403,
                b'{"error":"outside_project","message":"This part of Studio is not available for your project."}',
            )
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(scope, send, status: int, body: bytes) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4000 + status})
            return
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
