"""Agent work off the request path: embedding a document, and running an agent nobody is waiting on."""

from __future__ import annotations

from typing import Any

from pawabase_server.automation.jobs.base import PawabaseJob


class IngestDocumentJob(PawabaseJob):
    """Splits and embeds one document. A provider having a bad minute shouldn't lose it, so it tries a few times."""

    queue = "default"
    tries = 3
    backoff = 15
    timeout = 600.0

    async def perform(self) -> Any:
        from pawabase_server.ai.agents import knowledge

        platform, _ = await self.environment()
        document = await knowledge.ingest(platform, self.env, self.params["document"])
        return {"chunks": document.chunks if document else 0}


class RunAgentJob(PawabaseJob):
    """Carries on a run that was started in the background, or that someone has just approved."""

    queue = "flows"
    tries = 1
    timeout = 600.0

    async def perform(self) -> Any:
        from pawabase_server.ai.agents import engine

        platform, state = await self.environment()
        run = await engine.resume(platform, state, self.params["run"])
        return {"run_id": run.id, "status": run.status}


class RunPawaTaskJob(PawabaseJob):
    """One run of a Pawa task, queued when its time came. A failed run is recorded on the task, not retried here: the task's own
    schedule (or loop) decides when it goes again."""

    queue = "flows"
    tries = 1
    timeout = 900.0

    async def perform(self) -> Any:
        from pawabase_server.builder import tasks

        platform, _ = await self.environment()
        run = await tasks.run(platform, self.params["task"])
        return {"run_id": run.id, "status": run.status} if run else {"skipped": True}
