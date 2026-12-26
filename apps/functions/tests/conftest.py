"""The service with a fake idhub, a stand-in for the runner, and the real esbuild when the machine has one."""

from __future__ import annotations

import base64
import json
import shutil

import httpx
import pytest
from gatekit.testing import FakeIdhub
from sillo.testclient import AsyncTestClient

from functions import routes
from functions.app import create_app
from functions.service import Functions
from functions.settings import Settings

ESBUILD = shutil.which("esbuild")


class Runner:
    """Answers as the runner does, and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[dict, bytes]] = []
        self.status, self.headers, self.logs, self.silent = 200, [("content-type", "text/plain")], [["info", "called"]], False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        raw = request.content
        length = int.from_bytes(raw[:4], "big")
        self.asked.append((json.loads(raw[4 : 4 + length]), raw[4 + length :]))
        extra = [] if self.silent else [("x-pawabase-logs", base64.b64encode(json.dumps(self.logs).encode()).decode())]
        return httpx.Response(self.status, headers=self.headers + extra, content=b"done")


class Api:
    def __init__(self, http, idhub, runner, service) -> None:
        self.http, self.idhub, self.runner, self.service = http, idhub, runner, service

    async def manage(self, method: str, path: str, **kwargs):
        return await self.http.request(method, f"/functions/v1/manage{path}", headers=self.idhub.headers(secret=True), **kwargs)

    async def make(self, name: str = "hello", **body):
        reply = await self.manage("POST", "/functions", json={"name": name, **body})
        assert reply.status_code == 201, reply.text
        return reply.json()


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    if not ESBUILD:

        async def as_written(source, settings):
            return source

        monkeypatch.setattr(routes, "build", as_written)
    idhub, runner = FakeIdhub(), Runner()
    settings = Settings(data=str(tmp_path), secret="test", spin="", project_url="https://shop.test", publishable_key="pk", esbuild=ESBUILD or "")
    service = Functions(settings, kit=idhub.kit(), runner=httpx.MockTransport(runner))
    async with AsyncTestClient(create_app(functions=service)) as http:
        yield Api(http, idhub, runner, service)
