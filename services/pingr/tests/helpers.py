"""Shared fakes and helpers for tests that need no database: a stand-in platform and real tokens from a stand-in kessi."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from gatekit.testing import PUBLISHABLE, SECRET, FakeKessi
from sillo.exceptions import HTTPException

KESSI = FakeKessi(envs=["dev", "prod"])


class Unavailable(RuntimeError):
    """The platform could not answer."""


class FakePlatform:
    """Stands in for the platform: serves one set of realtime rules and records the events it is sent."""

    def __init__(self, kit: Any = None) -> None:
        self.kit = kit
        self.events: list[dict[str, Any]] = []
        self.calls = 0
        self.fail = False
        self.missing = False
        self.realtime = {
            "version": 1,
            "channels": [
                {"pattern": "public:*", "subscribe": "public", "publish": "authenticated", "presence": True},
                {"pattern": "user:{{ auth.user_id }}", "subscribe": "authenticated", "publish": "service"},
                {"pattern": "admin:*", "subscribe": "role:admin", "publish": "role:admin"},
            ],
            "policies": {},
            "default_policy": "authenticated",
        }

    async def realtime_settings(self, env: str) -> Any:
        self.calls += 1
        if self.missing:
            raise HTTPException(status_code=404, detail=f"no environment {env!r}")
        if self.fail:
            raise Unavailable("unavailable")
        return self.realtime

    async def limits(self, env: str) -> dict[str, Any]:
        return {}

    def forget(self, env: str | None = None) -> None:
        return None

    async def in_db(self, work: Any) -> Any:
        return 0  # no durable channels here: only the sweep's purge asks

    async def emit_event(self, env: str, name: str, payload: Any, *, actor: Any = None) -> str:
        self.events.append({"env": env, "name": name, "payload": payload, "actor": actor})
        return "e"

    @property
    def usage(self) -> Any:
        """A meter that never refuses: these tests are not about plan limits."""

        async def consume(limits: Any, limit: str) -> None:
            return None

        return SimpleNamespace(consume=consume)


FakeApi = FakePlatform


def context_query(settings, env="dev", role="anon") -> dict[str, str]:
    return {"apikey": SECRET if role == "service" else PUBLISHABLE, "x-environment": env}


def studio(settings) -> dict[str, str]:
    return context_query(settings, role="service")


def token(settings, user_id="1", roles=(), env="dev", ttl=900) -> str:
    return KESSI.token(user_id, env, ttl=ttl, roles=list(roles))


def connect(client, settings, user=None, **kwargs):
    url = "/realtime/v1/socket" + (f"?token={user}" if user else "")
    ws = client.websocket_connect(url, headers=context_query(settings, **kwargs))
    ws.__enter__()
    welcome = ws.receive_json()
    assert welcome["type"] == "welcome"
    return ws


def subscribe(ws, channel):
    """Subscribe and consume the ack, and the presence state that follows success."""
    ws.send_json({"type": "subscribe", "channel": channel, "ref": channel})
    ack = ws.receive_json()
    if ack["ok"]:
        assert ws.receive_json()["type"] == "presence_state"
    return ack
