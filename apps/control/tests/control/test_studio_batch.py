"""Several of Studio's reads in one request: each answered on its own, each held to the project's allow-list."""

from __future__ import annotations

import base64
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from control.app import create_app
from control.control.services import services_of

KEY = Ed25519PrivateKey.generate()
PUBLIC = base64.urlsafe_b64encode(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode().rstrip("=")


def bearer(role: str = "service_role") -> dict[str, str]:
    token = jwt.encode({"role": role, "sub": "ada@example.com", "exp": int(time.time()) + 300}, KEY, algorithm="EdDSA", headers={"kid": "k1"})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def studio(control):
    control.settings.edge_public_keys = f"k1:{PUBLIC}"
    asked: list[tuple[str, str, dict]] = []

    async def send(method, path, *, service=None, headers=None, **kwargs):
        asked.append((service or "", path, dict(headers or {})))
        if path.endswith("/broken"):
            raise RuntimeError("boom")
        return httpx.Response(404 if path.endswith("/missing") else 200, json={"path": path, "params": kwargs.get("params")})

    services_of(control).send = send
    async with AsyncTestClient(create_app(control.settings, control=control)) as client:
        token = _current_context.set(control.db._root_context)
        try:
            client.asked = asked
            yield client
        finally:
            _current_context.reset(token)


async def ask(studio, calls, headers=None):
    reply = await studio.post("/studio/api/batch", json={"calls": calls}, headers=headers or bearer())
    return reply, {a["id"]: a for a in map(json.loads, reply.text.splitlines())} if reply.status_code == 200 else {}


async def test_each_read_is_answered_on_its_own(studio):
    reply, answers = await ask(studio, ["/studio/api/platform/keys?limit=5", "/studio/api/auth/missing", "/studio/api/platform/broken", "/logs/v1/overview?minutes=60", "/studio/session"])
    assert reply.status_code == 200, reply.text
    assert answers[0]["status"] == 200 and answers[0]["body"]["path"] == "/platform/v1/keys" and answers[0]["body"]["params"] == {"limit": "5"}
    assert [answers[i]["status"] for i in range(5)] == [200, 404, 502, 200, 200] and answers[4]["body"]["confined"] is True
    assert answers[3]["body"]["path"] == "/v1/overview"


async def test_the_logs_are_read_with_the_persons_own_key(studio):
    await ask(studio, ["/logs/v1/overview"])
    service, _, headers = next(a for a in studio.asked if a[1] == "/v1/overview")
    assert service == "logs" and headers["authorization"] == bearer()["Authorization"][:7] + headers["apikey"] and headers["apikey"].count(".") == 2


async def test_it_reaches_what_studio_may_read_and_nothing_else(studio):
    outside = ["/internal/v1/x", "/studio/api/unknown/x", "/studio/api/batch", "/studio/api/object/b/k", "/rest/v1/orders", "/logs/../internal/v1/x", "/studio/api/platform/%2e%2e/%2e%2e/internal/x", "http://elsewhere.test/internal/x"]
    before = len(studio.asked)
    _, answers = await ask(studio, outside)
    assert {a["status"] for a in answers.values()} <= {400, 403} and len(answers) == len(outside)
    assert len(studio.asked) == before


async def test_it_needs_a_studio_key_and_a_short_list(studio):
    assert (await studio.post("/studio/api/batch", json={"calls": ["/studio/api/platform/keys"]})).status_code == 401
    assert (await ask(studio, ["/studio/api/platform/keys"], bearer("anon")))[0].status_code == 401
    for calls in ([], ["/studio/api/platform/keys"] * 41, [1], "x"):
        assert (await ask(studio, calls))[0].status_code == 400
