"""Carrying out one instruction, once.

An instruction's id is its idempotency key: it is recorded before anything is done, and a repeat of one that finished is answered with
what it produced, not done again. One that was left unfinished by a crash is finished (every operation underneath is itself safe to
repeat).

This instance serves exactly one project. Creating, binding, moving or deleting other projects is refused: Cloud owns projects, and the
databases of this instance already exist.
"""

from __future__ import annotations

import logging
from typing import Any

from tortoise.exceptions import IntegrityError

from tendo.container import Tendo
from tendo.databases import tools
from tendo.instance import project as projects
from tendo.platform.errors import AgentError
from tendo.platform.services import ServiceError
from tendo.station.models import AgentOperation
from tendo.station.protocol import ALLOWED

logger = logging.getLogger("tendo.station")


class OperationError(Exception):
    """An instruction that cannot be carried out; ``retryable`` says whether asking again could help."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class Executor:
    def __init__(self, t: Tendo) -> None:
        self.t = t

    def _own(self, job: dict[str, Any]) -> None:
        wanted = job.get("project_id")
        if wanted and wanted != self.t.settings.project_ref:
            raise OperationError("this instance serves one project")

    async def project_create(self, job: dict[str, Any]) -> dict[str, Any]:
        """The project already exists: record its name, limits and owner when the instruction names them."""
        self._own(job)
        payload = job.get("payload") or {}
        shown = await projects.update(
            self.t,
            name=payload.get("name"),
            limits=payload.get("limits") if "limits" in payload else None,
            owner=payload.get("owner"),
        )
        return {"project": shown, "created": False}

    async def project_update(self, job: dict[str, Any]) -> dict[str, Any]:
        self._own(job)
        payload = job.get("payload") or {}
        return await projects.update(
            self.t,
            name=payload.get("name"),
            limits=payload.get("limits") if "limits" in payload else None,
            owner=payload.get("owner"),
        )

    async def project_bind_database(self, job: dict[str, Any]) -> dict[str, Any]:
        raise OperationError("this instance's databases are already bound; binding another is not an operation it performs")

    async def project_delete(self, job: dict[str, Any]) -> dict[str, Any]:
        raise OperationError("this instance's project is not deleted by an instruction")

    async def environment_create(self, job: dict[str, Any]) -> dict[str, Any]:
        self._own(job)
        payload = job.get("payload") or {}
        name = payload.get("slug") or payload.get("name")
        if not name:
            raise OperationError("an environment needs a slug")
        try:
            made = await projects.create_environment(self.t, str(name), keys=bool(payload.get("keys", True)))
        except AgentError as exc:
            raise OperationError(exc.message) from exc
        except ServiceError as exc:
            raise OperationError(str(exc), retryable=exc.status in (0, 502, 503)) from exc
        if not payload.get("return_keys"):
            made = {**made, "keys": {key: "(created)" for key in made.get("keys") or {}}}
        return made

    async def project_status(self, job: dict[str, Any]) -> dict[str, Any]:
        self._own(job)
        database = await database_ok(self.t)
        return await projects.status(self.t, database=database)

    async def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        """Do what *job* says and return what to report. Raises :class:`OperationError` when it cannot be done."""
        kind = job["kind"]
        if kind not in ALLOWED:
            raise OperationError(f"{kind!r} is not an operation an agent performs")
        record = await AgentOperation.get_or_none(id=job["id"])
        if record is not None and record.status == "done":
            return {**record.result, "replayed": True}
        if record is None:
            try:
                record = await AgentOperation.create(id=job["id"], kind=kind, project_id=job.get("project_id"), status="running")
            except IntegrityError:
                record = await AgentOperation.get(id=job["id"])
                if record.status == "done":
                    return {**record.result, "replayed": True}
        else:
            record.attempts += 1
        handler = getattr(self, kind.replace(".", "_"))
        try:
            result = await handler(job)
        except OperationError as exc:
            record.status, record.error = "failed", str(exc)[:500]
            await record.save()
            raise
        except Exception as exc:
            record.status, record.error = "failed", str(exc)[:500]
            await record.save()
            raise OperationError(str(exc), retryable=True) from exc
        record.status, record.result, record.error = "done", result, None
        await record.save()
        return result


async def database_ok(t: Tendo) -> dict[str, Any]:
    """Whether every service database answers."""
    if not t.settings.database_admin_url:
        return {"ok": True, "configured": False}
    failed = []
    for database in t.settings.database_set():
        try:
            async with tools.connection(tools.on_database(t.settings.database_admin_url, database.name)) as db:
                await db.fetchval("SELECT 1")
        except Exception as error:  # noqa: BLE001
            failed.append(f"{database.service}: {error}")
    return {"ok": not failed, "configured": True, "failed": failed}
