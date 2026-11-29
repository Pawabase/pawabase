"""Bring your own database: a connector the owner runs next to it, so the project uses it without Pawabase holding its credentials.

All four routes act on the project of ``{env}``: a project has one database, shared by its environments (each in its own schema).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from pawabase_server.connectors import service
from pawabase_server.db.models import Project
from pawabase_server.platform import Platform
from pawabase_server.projects.manager import ProjectManager
from pawabase_server.routes.common import MANAGE, audit, get_environment


class NewConnector(BaseModel):
    name: str = Field(
        default="connector",
        min_length=1,
        max_length=80,
        description="What to call it, such as the server it runs on.",
    )


async def project_of(env: str) -> Project:
    environment = await get_environment(env)
    if not environment.project_id:
        raise HTTPException(status_code=409, detail="this environment belongs to no project")
    project = await Project.get_or_none(id=environment.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="this environment's project no longer exists")
    return project


def refused(exc: service.ConnectorError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def register(r: Router, platform: Platform) -> None:
    manager = ProjectManager(platform.settings, platform.box)

    def install_url() -> str:
        return platform.settings.connector_install_url or service.INSTALL_URL

    async def state(project: Project) -> dict[str, Any]:
        connector = await service.current(project)
        used = await service.in_use(project)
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
        return await state(await project_of(env))

    @r.post(
        "/envs/{env}/database/connector",
        auth=MANAGE,
        tags=["database connector"],
        request_model=NewConnector,
        summary="(Beta) Make a connector for your own database: returns its one-time token and the commands to install it",
    )
    async def make(ctx: HttpContext, env: str, body: NewConnector):
        """The token is shown once and works for 24 hours. The database's address is typed where the connector runs, never here."""
        project = await project_of(env)
        connector, token = await service.create(project, body.name)
        await audit(
            ctx,
            "database_connector.created",
            env=env,
            target=connector.id,
            details={"name": connector.name},
        )
        return created(
            {
                **await state(project),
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
        project = await project_of(env)
        connector = await service.current(project)
        if connector is None:
            raise HTTPException(
                status_code=404, detail="this project has no connector: make one first"
            )
        try:
            result = await service.use(platform.box, project, connector, manager.probe)
        except service.ConnectorError as exc:
            raise refused(exc) from exc
        await audit(ctx, "database_connector.used", env=env, target=connector.id)
        return {**await state(project), **result}

    @r.delete(
        "/envs/{env}/database/connector",
        auth=MANAGE,
        tags=["database connector"],
        summary="(Beta) Remove the connector: its key stops working, and the project goes back to the database it had before",
    )
    async def remove(ctx: HttpContext, env: str):
        project = await project_of(env)
        connector = await service.current(project)
        if connector is None:
            raise HTTPException(status_code=404, detail="this project has no connector")
        result = await service.remove(project, connector)
        tunnel = platform.connectors.tunnels.get(connector.id)
        if tunnel is not None:
            await tunnel.close(code=4401)
        await audit(ctx, "database_connector.removed", env=env, target=connector.id, details=result)
        return {**await state(project), **result}
