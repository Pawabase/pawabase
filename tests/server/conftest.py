"""The whole server, assembled the way it runs: one application, the public entry point in front of it, and Studio beside it."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import pytest

os.environ.setdefault("SILLO_ENV_FILE", "")


@dataclass
class Running:
    server: Any
    #: The public entry point: what a client of the deployed server sees.
    public: Any
    #: Management calls, authenticated the way Studio authenticates (a service token, in-process).
    manage: Any
    publishable: str
    secret: str


@pytest.fixture
async def running(tmp_path):
    from sillo.testclient import AsyncTestClient

    from pawabase_server.app import create_server
    from pawabase_server.core.clients import ServiceClient
    from pawabase_server.settings import Settings

    settings = Settings(
        _env_file=None,
        app_env="testing",
        database_url=f"sqlite://{tmp_path}/server.db",
        db_generate_schemas=True,
        default_data_url=f"sqlite://{tmp_path}/data/{{env}}.db",
        storage_root=str(tmp_path / "objects"),
        code_path=str(tmp_path / "code"),
        inline_worker=True,
        inline_scheduler=False,
        record_buffer_seconds=0,
        status_probe_interval=0,
        domain_refresh_interval=0,
    )
    server = create_server(settings)
    await server.app._startup()
    manage = ServiceClient(
        "http://internal", secret=settings.internal_secret, issuer="test", app=server.app
    )
    public = AsyncTestClient(server.public, base_url="http://api.test")
    base = "/platform/v1/envs/development/keys"
    publishable = (await manage.post(base, json={"name": "web", "role": "publishable"}))["key"]
    secret = (await manage.post(base, json={"name": "server", "role": "secret"}))["key"]
    try:
        yield Running(server, public, manage, publishable, secret)
    finally:
        await manage.close()
        await public.aclose()
        await server.app._shutdown()
