"""Creating, changing and removing projects: the database, the bucket and the registration in this installation, as one operation.

``create`` is safe to repeat: every step re-asserts what it makes, so a request that failed halfway is finished by asking again with the same
project id. The names of the role, the database and the bucket come from the project id and the role's password from the secret seed, so asking
twice cannot make two of anything.
"""

from __future__ import annotations

import logging
from typing import Any

from pawabase_server.agent.executor import Executor, OperationError, derive_password
from pawabase_server.agent.service.dataplane import DataPlane, names_for
from pawabase_server.agent.service.errors import AgentError
from pawabase_server.db.models import (
    AuditEntry,
    Environment,
    EventLog,
    FlowRun,
    JobRun,
    MailLog,
    ProjectDatabaseBinding,
    RequestLog,
)
from pawabase_server.identity import backup as identity_backup
from pawabase_server.projects.manager import ProjectError, ProjectManager
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.agent.service")


def translate(error: Exception) -> AgentError:
    """A refusal of the project manager or the executor, as the service reports it."""
    if isinstance(error, AgentError):
        return error
    if isinstance(error, ProjectError):
        status = {"not_found": 404, "slug_taken": 409, "key_taken": 409, "already_bound": 409}.get(
            error.code, 502 if error.code == "unreachable" else 400
        )
        return AgentError(str(error), status=status, code=error.code)
    if isinstance(error, OperationError):
        return AgentError(
            str(error), status=502 if error.retryable else 400, code="operation_failed"
        )
    raise error


class Provisioner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.manager = ProjectManager(settings)
        self.executor = Executor(settings)
        self.plane = DataPlane.from_settings(settings)

    def seed(self) -> str:
        if not self.settings.agent_secret_seed:
            raise AgentError(
                "PAWABASE_AGENT_SECRET_SEED is not set: run `pawabase-server agent credentials`",
                status=503,
                code="not_configured",
            )
        return self.settings.agent_secret_seed

    # ── create ───────────────────────────────────────────────────────────

    async def create(
        self,
        *,
        id: str,
        name: str,
        slug: str,
        limits: dict[str, Any] | None = None,
        environment: str | None = None,
        return_keys: bool = False,
    ) -> dict[str, Any]:
        seed = self.seed()
        names = names_for(id)
        environment = environment or self.settings.agent_default_environment
        try:
            await self.plane.create_database(
                role=names["role"],
                database=names["database"],
                password=derive_password(seed, names["role"]),
            )
            await self.plane.create_bucket(names["bucket"])
            job = {"project_id": id, "payload": {"name": name, "slug": slug, "limits": limits}}
            if self.plane.has_storage:
                job["payload"]["storage"] = {"bucket": names["bucket"]}
            made = await self.executor.project_create(job)
            await self.executor.project_bind_database(
                {
                    "project_id": id,
                    "payload": {
                        "database": {
                            "mode": "managed",
                            "host": self.settings.agent_database_host,
                            "database": names["database"],
                            "role": names["role"],
                        }
                    },
                }
            )
            # Keys are shown once, so they are only made for a caller that asked to receive them: otherwise they would use up the
            # plan's API-key limit while nobody holds their values.
            created = await self.executor.environment_create(
                {
                    "project_id": id,
                    "payload": {
                        "slug": environment,
                        "keys": return_keys,
                        "return_keys": return_keys,
                    },
                }
            )
            status = await self.executor.project_status({"project_id": id})
        except (ProjectError, OperationError) as error:
            raise translate(error) from error
        return {
            **await self.show(id),
            "created": made["created"],
            "ready": status["ready"],
            "environment": {k: v for k, v in created.items() if k != "keys" or return_keys},
            "storage": {"bucket": names["bucket"] if self.plane.has_storage else None},
        }

    # ── read ─────────────────────────────────────────────────────────────

    async def show(self, ref: str) -> dict[str, Any]:
        try:
            shown = await self.manager.show(ref)
        except ProjectError as error:
            raise translate(error) from error
        return {**shown, "names": names_for(shown["id"])}

    async def listing(self) -> list[dict[str, Any]]:
        return await self.manager.list_projects()

    async def status(self, ref: str) -> dict[str, Any]:
        try:
            project = await self.manager.find(ref)
            return await self.executor.project_status({"project_id": project.id})
        except (ProjectError, OperationError) as error:
            raise translate(error) from error

    # ── change ───────────────────────────────────────────────────────────

    async def update(
        self, ref: str, *, name: str | None = None, limits: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            return await self.manager.update(ref, name=name, limits=limits)
        except ProjectError as error:
            raise translate(error) from error

    async def add_environment(
        self, ref: str, slug: str, *, return_keys: bool = False
    ) -> dict[str, Any]:
        try:
            project = await self.manager.find(ref)
            made = await self.executor.environment_create(
                {
                    "project_id": project.id,
                    "payload": {"slug": slug, "keys": return_keys, "return_keys": return_keys},
                }
            )
        except (ProjectError, OperationError) as error:
            raise translate(error) from error
        return made

    async def rotate_database_password(self, ref: str) -> dict[str, Any]:
        """Re-assert the project's role with the password the seed derives, and rebind the project to it.

        A new password comes from changing ``PAWABASE_AGENT_SECRET_SEED`` (which re-derives every project's), then calling this for each project.
        """
        try:
            project = await self.manager.find(ref)
            names = names_for(project.id)
            await self.plane.create_database(
                role=names["role"],
                database=names["database"],
                password=derive_password(self.seed(), names["role"]),
            )
            url, _, _ = self.executor.database_address(
                {
                    "mode": "managed",
                    "host": self.settings.agent_database_host,
                    "database": names["database"],
                    "role": names["role"],
                }
            )
            return await self.manager.rotate_credentials(project.id, url=url)
        except (ProjectError, OperationError) as error:
            raise translate(error) from error

    # ── remove ───────────────────────────────────────────────────────────

    async def delete(self, ref: str) -> dict[str, Any]:
        """Remove a project and everything of it: its environments' records and users, its database and role, and its bucket.

        This process is not the runtime's, so a runtime that has the project's environments cached keeps answering for them until its caches
        expire (a minute for API keys).
        """
        try:
            project = await self.manager.find(ref)
            if project.is_default:
                raise ProjectError("the default project cannot be deleted", "protected")
            removed = []
            for environment in await Environment.filter(project_id=project.id):
                await identity_backup.purge(environment.name)
                for model in (RequestLog, FlowRun, EventLog, MailLog, JobRun, AuditEntry):
                    await model.filter(env=environment.name).delete()
                removed.append(environment.name)
                await environment.delete()
            names = names_for(project.id)
            await self.plane.drop_database(role=names["role"], database=names["database"])
            await self.plane.drop_bucket(names["bucket"])
            await ProjectDatabaseBinding.filter(project_id=project.id).delete()
            await self.manager.delete(project.id)
        except (ProjectError, OperationError) as error:
            raise translate(error) from error
        logger.info("project %s removed", ref)
        return {"deleted": ref, "environments": removed}
