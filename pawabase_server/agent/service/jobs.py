"""Long agent work that outlives one HTTP call.

A call that goes through a proxy is cut after about 100 seconds, however long the work takes. Archive and resume can take far longer, so a
caller asks for them with ``?async=1``: the agent starts the work here, answers 202 at once, and the caller reads the outcome from
``GET /projects/{ref}/database/job``. A job is kept in memory until it is read after it ends (or an hour passes).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pawabase_server.agent.service.errors import AgentError

logger = logging.getLogger("pawabase.agent.jobs")

_jobs: dict[str, dict[str, Any]] = {}
_tasks: set[asyncio.Task[Any]] = set()
KEEP = 3600


def _forget() -> None:
    cutoff = time.time() - KEEP
    for ref in [ref for ref, job in _jobs.items() if job["ended"] and job["ended"] < cutoff]:
        _jobs.pop(ref, None)


def start(ref: str, kind: str, work: Callable[[], Awaitable[Any]]) -> dict[str, Any]:
    """Run *work* in the background for project *ref*; refuse a second job for the same project while one runs."""
    _forget()
    current = _jobs.get(ref)
    if current and not current["ended"]:
        if current["kind"] == kind:
            return view(current)  # asking again joins the one already running
        raise AgentError(f"{ref} is busy: {current['kind']} is still running.", status=409, code="busy")
    job: dict[str, Any] = {"kind": kind, "started": time.time(), "ended": None, "result": None, "error": None}
    _jobs[ref] = job

    async def run() -> None:
        try:
            job["result"] = await work()
        except AgentError as error:
            job["error"] = error.body()
            job["error_status"] = error.status
        except Exception as error:  # noqa: BLE001 - the caller reads this; the agent keeps running
            logger.exception("%s of %s failed", kind, ref)
            job["error"] = {"error": "failed", "message": str(error)[:300] or type(error).__name__}
            job["error_status"] = 500
        finally:
            job["ended"] = time.time()

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return view(job)


def view(job: dict[str, Any]) -> dict[str, Any]:
    state = "running" if not job["ended"] else ("failed" if job["error"] else "done")
    out: dict[str, Any] = {"job": job["kind"], "state": state, "seconds": int((job["ended"] or time.time()) - job["started"])}
    if state == "done":
        out["result"] = job["result"]
    if state == "failed":
        out["error"] = job["error"]
        out["status"] = job.get("error_status", 500)
    return out


def read(ref: str) -> dict[str, Any]:
    job = _jobs.get(ref)
    if job is None:
        raise AgentError(f"No archive or resume of {ref} is known (the agent may have restarted).", status=404, code="no_job")
    return view(job)
