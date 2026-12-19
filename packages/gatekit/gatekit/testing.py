"""A stand-in for kessi, so a service's tests run without it: real Ed25519 tokens and the real HTTP contract.

    kessi = FakeKessi(envs=["development", "production"])
    kit = kessi.kit()
    headers = kessi.headers(user="u1", roles=["editor"])      # publishable key + a signed-in person
    headers = kessi.headers(secret=True, env="production")    # secret key
    kessi.policies["development"]["editors"] = {"role": "editor"}
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from gatekit.kit import AUDIENCE, ISSUER, GateSettings, Kit

PUBLISHABLE = "pb_pk_test_publishable"
SECRET = "pb_sk_test_secret"


class FakeKessi:
    def __init__(self, envs: list[str] | None = None, default: str | None = None) -> None:
        self.envs = envs or ["development", "production"]
        self.default = default or self.envs[0]
        self.policies: dict[str, dict[str, Any]] = {env: {} for env in self.envs}
        #: raw key -> overrides of its answer (``role``, ``scopes``, ``environments``, ``allowed_ips``…).
        self.keys: dict[str, dict[str, Any]] = {PUBLISHABLE: {"role": "anon", "key_id": "pk"}, SECRET: {"role": "service", "key_id": "sk"}}
        self.exchanges: dict[str, dict[str, Any]] = {}
        self.down = False
        self.calls: list[str] = []
        self._private = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))

    def kit(self, *, redis: Any = None, **settings: Any) -> Kit:
        return Kit(GateSettings("http://kessi.test", SECRET, **settings), redis=redis, transport=httpx.MockTransport(self.handle))

    def token(self, sub: str, env: str | None = None, *, ttl: int = 900, **claims: Any) -> str:
        now = int(time.time())
        body = {"iss": ISSUER, "aud": AUDIENCE, "typ": "access", "env": env or self.default, "sub": sub, "sid": "s1", "jti": "j1", "iat": now, "exp": now + ttl}
        body |= {"aal": "aal1", "email": f"{sub}@example.com", "roles": [], "perms": [], "org": None, "org_role": None, **claims}
        return jwt.encode(body, self._private, algorithm="EdDSA", headers={"kid": "ktest"})

    def headers(self, user: str | None = None, *, secret: bool = False, env: str | None = None, **claims: Any) -> dict[str, str]:
        out = {"apikey": SECRET if secret else PUBLISHABLE, "x-environment": env or self.default}
        if user:
            out["authorization"] = "Bearer " + self.token(user, env, **claims)
        return out

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if self.down:
            return httpx.Response(503)
        if path == "/.well-known/jwks.json":
            raw = self._private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            x = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
            return httpx.Response(200, json={"keys": [{"kty": "OKP", "crv": "Ed25519", "x": x, "kid": "ktest", "use": "sig", "alg": "EdDSA"}]})
        if path == "/access/v1/policies":
            named = self.policies.get(request.url.params["env"], {})
            return httpx.Response(200, json={"data": [{"name": n, "description": "", "condition": c} for n, c in named.items()]})
        body = json.loads(request.content or b"{}")
        if path == "/internal/v1/keys/resolve":
            held = self.keys.get(body["key"])
            if held is None:
                return httpx.Response(401, json="invalid API key")
            env = body.get("env") or self.default
            reach = held.get("environments") or self.envs
            if env not in reach:
                return httpx.Response(401, json=f"this key does not reach environment {env!r}")
            answer = {"env": env, "project_ref": "test", "scopes": [], "allowed_ips": [], "allowed_routes": [], "cors_origins": [], "ip_allowlist": [], "maintenance": {}, "expires_at": None}
            return httpx.Response(200, json=answer | held | {"environments": reach})
        if path == "/internal/v1/tokens/exchange":
            held = self.exchanges.get(body["token"])
            if held is None:
                return httpx.Response(401, json="invalid API key")
            return httpx.Response(200, json={"access_token": self.token(env=body["env"], **held), "expires_in": 300})
        return httpx.Response(404, json="not found")
