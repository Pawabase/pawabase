"""The Studio API's door on the public listener: a token Pawabase Cloud signed for one project, checked on every request.

Studio runs in the browser as part of Pawabase Cloud's dashboard. Cloud checks who is asking and whether their organization owns the project,
then signs a short-lived service-role key with the project's own key pair (``sub`` is the person's email, at most fifteen minutes).
The browser sends it as the ``apikey`` header (the edge reads that one) and ``Authorization: Bearer …``; a ``GET`` may carry it as
``?apikey=`` instead, for what an ``<img>`` or a download link opens. Nothing is remembered between requests.

Every request is then held to the project by the same allow-list Studio uses (:mod:`.scope`), and fails closed.
The realtime socket is the one exception: it carries a single-use ticket, which only a request that passed this gate can get.
"""

from __future__ import annotations

import base64
import logging
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from control.control.studio.scope import ProjectScope

logger = logging.getLogger("control.studio.gate")

ISSUER, AUDIENCE = "pawabase-cloud", "studio-api"
MAX_TOKEN_SECONDS = 15 * 60
#: Routes every confined token may call: what the project's Studio is opened with.
SESSION = "/studio/session"
SOCKET = "/studio/ws/realtime"


def signers(entries: str) -> dict[str, Ed25519PublicKey]:
    found: dict[str, Ed25519PublicKey] = {}
    for entry in (e.strip() for e in entries.split(",")):
        if entry:
            kid, _, raw = entry.rpartition(":")
            found[kid] = Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return found


def claims_of(token: str, public_keys: str) -> dict[str, Any] | None:
    """A valid Studio token's claims, or ``None``. The token is a key the project's own key pair signed (the dashboard makes one per
    session): a service-role key that lives no longer than a session."""
    try:
        signer = signers(public_keys)[str(jwt.get_unverified_header(token).get("kid") or "")]
        claims = jwt.decode(token, signer, algorithms=["EdDSA"], options={"verify_aud": False, "verify_iss": False, "require": ["exp"]}, leeway=5)
    except (KeyError, ValueError, jwt.PyJWTError):
        return None
    if claims.get("role") != "service_role" or claims["exp"] - time.time() > MAX_TOKEN_SECONDS:  # a token that lives for days is a key, not a session
        return None
    return claims


def person_of(claims: dict[str, Any]) -> str | None:
    """Who is signed in to Studio, when the dashboard said (its token's ``sub`` is their email)."""
    subject = str(claims.get("sub") or "").strip()
    return subject if "@" in subject and len(subject) <= 254 else None


def token_of(scope: dict[str, Any]) -> str:
    headers = dict(scope.get("headers", ()))
    value = headers.get(b"authorization", b"").decode("latin-1")
    if value.lower().startswith("bearer "):
        return value[7:].strip()
    if given := headers.get(b"apikey", b"").decode("latin-1").strip():
        return given
    if scope.get("method") == "GET":
        for item in scope.get("query_string", b"").decode("latin-1").split("&"):
            name, _, found = item.partition("=")
            if name in ("access_token", "apikey"):
                return found
    return ""


def studio_path(path: str) -> str:
    """The path as the allow-list knows it."""
    return path


class StudioTokenGate:
    """ASGI middleware around the Studio API."""

    def __init__(self, app: Any, public_keys: str, project: str, scope: ProjectScope) -> None:
        self.app = app
        self.public_keys = public_keys
        self.project = project
        self.scope = scope

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not path.startswith("/studio/") or path.startswith("/studio/v1/"):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket" and path == SOCKET:
            await self.app(scope, receive, send)
            return
        if not self.public_keys:
            await self._refuse(
                scope,
                send,
                401,
                b'{"error":"studio_token_required","message":"Open Studio again from your dashboard."}',
            )
            return
        claims = claims_of(token_of(scope), self.public_keys)
        if claims is None:
            await self._refuse(
                scope,
                send,
                401,
                b'{"error":"studio_token_required","message":"Open Studio again from your dashboard."}',
            )
            return
        project = self.project  # an instance is one project: the key pair is the proof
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
