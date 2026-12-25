"""The services in one process: what they must not share, and all of them really started (with ``TOGETHER_TEST_REDIS`` and
``TOGETHER_TEST_POSTGRES``: the superuser's address of a new, empty Postgres on port 24583, which ``docker/db/init.sh`` sets up as it does a project's)."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
from gatekit.together import context_of, current_service, separate
from tortoise.backends.base import executor

from together.services import COMMON, SERVICES, Server, chosen

HERE = Path(__file__).resolve().parents[1]
REDIS = os.environ.get("TOGETHER_TEST_REDIS")
POSTGRES = os.environ.get("TOGETHER_TEST_POSTGRES")


def needs(app: str) -> list[str]:
    return tomllib.loads((HERE.parent / app / "pyproject.toml").read_text())["project"]["dependencies"]


def test_everything_a_service_needs_is_installed_here():
    name = lambda text: re.split(r"[\[<>=]", text)[0].lower()  # noqa: E731
    here = {name(d) for d in needs("together")}
    for service in SERVICES:
        assert {name(d) for d in needs(service.name)} <= here, service.name


def test_every_service_has_its_own_port_and_parts_can_be_left_out():
    assert len({s.port for s in SERVICES}) == len(SERVICES) == 7 and (SERVICES[0].name, SERVICES[-1].name) == ("idhub", "control")
    assert [s.name for s in chosen("studio, realtime,flowrun")] == ["idhub", "logs", "tablo", "storage_api", "control"]


def test_each_service_remembers_its_own_statements():
    before = executor.EXECUTOR_CACHE
    try:
        separate()
        key = ("default", None, "pb_usage_counters")
        one, two = context_of("realtime"), context_of("flowrun")
        one.run(executor.EXECUTOR_CACHE.__setitem__, key, "INSERT (metric)")
        assert not two.run(lambda: key in executor.EXECUTOR_CACHE)
        two.run(executor.EXECUTOR_CACHE.__setitem__, key, "INSERT (project_id, metric)")
        assert one.run(lambda: executor.EXECUTOR_CACHE[key]) == "INSERT (metric)"
    finally:
        executor.EXECUTOR_CACHE = before


async def test_a_request_and_its_tasks_know_their_service():
    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        said = await asyncio.create_task(asyncio.sleep(0, None)) or current_service()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(said)).encode())]})
        await send({"type": "http.response.body", "body": said.encode()})

    servers = {name: Server(uvicorn.Config(app, port=port, lifespan="off", log_level="error", **COMMON)) for name, port in (("one", 24611), ("two", 24612))}
    tasks = [asyncio.create_task(server.serve(), context=context_of(name)) for name, server in servers.items()]
    while not all(s.started for s in servers.values()):
        await asyncio.sleep(0.01)
    async with httpx.AsyncClient() as http:
        for _ in range(3):
            found = await asyncio.gather(http.get("http://127.0.0.1:24611/"), http.get("http://127.0.0.1:24612/"))
            assert [r.text for r in found] == ["one", "two"]
    for server in servers.values():
        server.should_exit = True
    await asyncio.gather(*tasks)
    assert current_service() == ""


@pytest.mark.skipif(not (REDIS and POSTGRES), reason="no Redis and Postgres to start the services with")
def test_all_of_them_start_talk_to_each_other_and_stop(tmp_path):
    spec = importlib.util.spec_from_file_location("instance_setup", HERE.parents[1] / "bin" / "setup.py")
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    made = setup.make()
    env = {**os.environ, **made, "PYTHONPATH": str(HERE), "LOGS_URL": "http://127.0.0.1:44219", "LOGS_PROJECT": "test", "LOGS_ACCESS_LOG": "", "LOGS_PUBLIC_KEYS": made["EDGE_PUBLIC_KEYS"]}
    server = urlsplit(POSTGRES)
    subprocess.run(["sh", str(HERE.parents[1] / "docker" / "db" / "init.sh")], check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, **made, "PGHOST": server.hostname, "PGPASSWORD": server.password, "POSTGRES_USER": server.username, "STUDIO_DB_PASSWORD": "studio"})  # fmt: skip
    for service in SERVICES:
        database = f"postgres://{service.name}:{made[f'{service.name.upper()}_DB_PASSWORD']}@{server.hostname}:24583/pawabase"
        prefix = service.name.upper()
        env |= {f"{prefix}_DATABASE_URL": database, f"{prefix}_GENERATE_SCHEMAS": "true", f"{prefix}_REDIS_URL": str(REDIS), f"{prefix}_SECRET": "s" * 40,
                **{f"{prefix}_{other.name.upper()}_URL": f"http://127.0.0.1:{other.port}" for other in SERVICES}, f"{prefix}_DATA_URL": database, f"{prefix}_ISSUER": "http://localhost", f"{prefix}_PUBLIC_URL": "http://localhost"}  # fmt: skip
    env |= {"FLOWRUN_INLINE_WORKER": "true", "FLOWRUN_INLINE_SCHEDULER": "true", "IDHUB_ADMIN_TOKEN": "a" * 24, "IDHUB_EDGE_PUBLIC_KEYS": made["EDGE_PUBLIC_KEYS"]}
    said = tmp_path / "out.txt"
    with said.open("w") as out:
        process = subprocess.Popen([sys.executable, "-m", "together"], cwd=tmp_path, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            until = time.monotonic() + 60
            waiting = {s.name: s.port for s in SERVICES}
            while waiting and time.monotonic() < until and process.poll() is None:
                for name, port in list(waiting.items()):
                    with contextlib.suppress(httpx.HTTPError):
                        if httpx.get(f"http://127.0.0.1:{port}/healthz").status_code == 200:
                            del waiting[name]
                time.sleep(0.2)
            assert not waiting, said.read_text()[-4000:]
            # control asks every other service for its routes, with its own key: they reach each other, and know who is asking
            open_routes = httpx.get("http://127.0.0.1:31748/.well-known/pawabase-open-routes", timeout=20).json()["routes"]
            assert {route.split("/")[1] for route in open_routes} >= {"auth", "storage", "status"}, (open_routes, said.read_text()[-3000:])
        finally:
            process.send_signal(signal.SIGTERM)
        assert process.wait(20) == 0, said.read_text()[-4000:]
    assert "Traceback" not in said.read_text() and "Warning" not in said.read_text(), said.read_text()[-4000:]

