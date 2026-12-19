"""Pawa, the builder: conversations, tools and scheduled tasks."""

import asyncio
import logging

from mindr.builder import routes as routes
from mindr.builder import tasks
from mindr.builder.models import BuilderSession, PawaTask, PawaTaskRun  # noqa: F401
from mindr.platform.jobs import Kind

MODELS = ["mindr.builder.models"]
logger = logging.getLogger("mindr.builder")
LEASE = "mindr:pawa:lease"


def setup(platform) -> None:
    async def run_task(platform, env, payload):
        await tasks.run(platform, payload["task"])

    platform.jobs.register("pawa.task", Kind(run=run_task, timeout=900))


async def schedule_loop(platform) -> None:
    """Looks for Pawa tasks whose time has come. One process holds the Redis lease."""
    while True:
        try:
            held = True
            if platform.redis is not None:
                held = bool(await platform.redis.set(LEASE, "1", nx=True, ex=30))
            if held:
                await platform.in_db(lambda: tasks.dispatch_due(platform))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            logger.warning("the task scheduler could not look: %s", error)
        await asyncio.sleep(15)
