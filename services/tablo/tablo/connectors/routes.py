"""Bring your own database: a connector the owner runs next to it, so the project uses it without Pawabase holding its credentials.

All four routes act on the instance's project, whichever ``{env}`` is named: it has one database, shared by its environments (each in its own schema).
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from tablo.connectors import service
from tablo.container import Tablo
from tablo.engine.source import DataSource
from tablo.platform.http import MANAGE, audit

PROBE_SECONDS = 15.0


class NewConnector(BaseModel):
    name: str = Field(
        default="connector",
        min_length=1,
        max_length=80,
        description="What to call it, such as the server it runs on.",
    )


async def probe(address: str) -> str | None:
    """Why the database at *address* cannot be used, or ``None`` when it answers."""
    source = DataSource(address, "probe")
    try:
        await asyncio.wait_for(source.fetch("SELECT 1 AS ok"), timeout=PROBE_SECONDS)
    except TimeoutError:
        return "it did not answer in time"
    except Exception as exc:  # noqa: BLE001 - whatever went wrong is the answer
        return str(exc).splitlines()[0][:300]
    finally:
        with contextlib.suppress(Exception):
            await source.close()
    return None


def refused(exc: service.ConnectorError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def register(r: Router, platform: Tablo) -> None:
    def install_url() -> str:
        return platform.settings.connector_install_url or service.INSTALL_URL

    async def state() -> dict[str, Any]:
        connector = await service.current()
        used = await service.in_use()
        return {
            "connector": service.view(connector, used) if connector else None,
            "using_connector": bool(used),
        }

    @r.get(
        "/envs/{env}/database/connector",
        auth=MANAGE,
        tags=["database connector"],
        summary="(Beta) The project's database connector, and whether the project uses it",
    )
    async def show(ctx: HttpContext, env: str):
        await platform.environment(env)
        return await state()

    @r.post(
        "/envs/{env}/database/connector",
        auth=MANAGE,
        tags=["database connector"],
        request_model=NewConnector,
        summary="(Beta) Make a connector for your own database: returns its one-time token and the commands to install it",
    )
    async def make(ctx: HttpContext, env: str, payload: NewConnector):
        """The token is shown once and works for 24 hours. The database's address is typed where the connector runs, never here."""
        await platform.environment(env)
        connector, token = await service.create(payload.name)
        await audit(
            ctx,
            "database_connector.created",
            env=env,
            target=connector.id,
            details={"name": connector.name},
        )
        return created(
            {
                **await state(),
                "token": token,
                "install": service.install_commands(
                    platform.settings.public_url, token, install_url()
                ),
            }
        )

    @r.post(
        "/envs/{env}/database/connector/use",
        auth=MANAGE,
        tags=["database connector"],
        summary="(Beta) Switch the project to the database behind its connector (it must be connected)",
    )
    async def use(ctx: HttpContext, env: str):
        """Moves no data: the project's environments simply read and write the connector's database from now on."""
        await platform.environment(env)
        connector = await service.current()
        if connector is None:
            raise HTTPException(
                status_code=404, detail="this project has no connector: make one first"
            )
        try:
            result = await service.use(platform.box, connector, probe, platform.envs.bump_all)
        except service.ConnectorError as exc:
            raise refused(exc) from exc
        await audit(ctx, "database_connector.used", env=env, target=connector.id)
        return {**await state(), **result}

    @r.delete(
        "/envs/{env}/database/connector",
        auth=MANAGE,
        tags=["database connector"],
        summary="(Beta) Remove the connector: its key stops working, and the project goes back to the database it had before",
    )
    async def remove(ctx: HttpContext, env: str):
        await platform.environment(env)
        connector = await service.current()
        if connector is None:
            raise HTTPException(status_code=404, detail="this project has no connector")
        result = await service.remove(connector, platform.envs.bump_all)
        tunnel = platform.connectors.tunnels.get(connector.id)
        if tunnel is not None:
            await tunnel.close(code=4401)
        await audit(ctx, "database_connector.removed", env=env, target=connector.id, details=result)
        return {**await state(), **result}
