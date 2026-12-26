"""The service with a fake idhub, a stand-in for the runner, and the real esbuild when the machine has one."""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path

import httpx
import pytest
from fakeredis import FakeAsyncRedis as FakeRedis
from gatekit.testing import FakeIdhub
from sillo.testclient import AsyncTestClient

from functions.app import create_app
from functions.container import Functions
from functions.definitions import service as definitions
from functions.deploy.build import Built
from functions.settings import Settings

ESBUILD = shutil.which("esbuild") or shutil.which("esbuild", path=str(Path(__file__).parents[1] / "runner/node_modules/.bin"))


class Runner:
    """Answers as the runner does, and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[dict, bytes]] = []
        self.status, self.headers, self.logs, self.silent = 200, [("content-type", "text/plain")], [["info", "called"]], False
        #: Called with the head while the call is running.
        self.during = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        raw = request.content
        code = 8 + int.from_bytes(raw[:4], "big")
        end = code + int.from_bytes(raw[4:8], "big")
        head = {**json.loads(raw[8:code]), "code": raw[code:end].decode()}
        self.asked.append((head, raw[end:]))
        if self.during is not None:
            self.during(head)
        extra = [] if self.silent else [("x-pawabase-logs", base64.b64encode(json.dumps(self.logs).encode()).decode())]
        return httpx.Response(self.status, headers=self.headers + extra, content=b"done")


class Outside:
    """Everything the service calls: the other services, webhooks' receivers and npm."""

    def __init__(self) -> None:
        self.asked: list[httpx.Request] = []
        self.answer = lambda request: httpx.Response(200, json={"data": []})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        return self.answer(request)


class Api:
    def __init__(self, http, idhub, runner, service, outside) -> None:
        self.http, self.idhub, self.runner, self.service, self.outside = http, idhub, runner, service, outside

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

        async def as_written(source, settings, packages, **_):
            return Built(source)

        monkeypatch.setattr(definitions, "build", as_written)
    idhub, runner, outside = FakeIdhub(), Runner(), Outside()
    settings = Settings(
        data=str(tmp_path),
        secret="test",
        spin="",
        project_url="https://shop.test",
        publishable_key="pk",
        service_key="service",
        esbuild=ESBUILD or "",
        run_worker=False,
        private_webhooks=True,
    )
    service = Functions(
        settings,
        kit=idhub.kit(),
        runner=httpx.MockTransport(runner),
        redis=FakeRedis(decode_responses=True),
        outside=httpx.MockTransport(outside),
    )
    async with AsyncTestClient(create_app(functions=service)) as http:
        yield Api(http, idhub, runner, service, outside)
