"""Moving a project in from Supabase or Appwrite, off the request path (``importer/runs.py``)."""

from __future__ import annotations

from typing import Any

from pawabase_server.automation.jobs.base import PawabaseJob


class RunImportJob(PawabaseJob):
    """Deploys a move's definitions and copies its people, rows and files. A failure is kept on the run (with what it
    copied so far) rather than retried here: a person starts it again, and it carries on where it stopped."""

    queue = "default"
    tries = 1
    #: A large project's files take a while; a stuck run is stopped from Studio.
    timeout = 6 * 3600.0

    async def perform(self) -> Any:
        # Imported here like the other jobs' work: the importer reaches the Platform API's routes, which import the jobs.
        from pawabase_server.importer import runs

        platform, _ = await self.environment()
        return await runs.execute(platform, self.params["run"])
