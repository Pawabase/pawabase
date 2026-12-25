"""``python -m together``: the services of an instance in one process.

A process of its own costs each service 60 to 100 MB before it does anything: Python, the framework and the same libraries again. On a small server
that is most of the memory, so there they share one. The services do not know: each keeps its settings, its database connections and its port, and
they still call each other over HTTP, so anything that works with separate processes works here.

What is given up is the walls between them. One that stops takes the others with it (the supervisor starts them all again), and they share a CPU.
Larger servers run them separately.
"""

from __future__ import annotations

import asyncio
import logging
import logging.config
import os
import signal
import sys
from pathlib import Path

import uvicorn
from gatekit.ship import shipper_for
from gatekit.together import SHARED, separate
from gatekit.tune import settle

from together.services import Service, chosen, open_service

logger = logging.getLogger("uvicorn.error")  # said where the servers say theirs
#: The services' folders, side by side: ``/srv/apps/idhub/idhub``.
APPS = Path(__file__).resolve().parents[2]
STOPPING_SECONDS = 10


async def start(service: Service) -> tuple[uvicorn.Server, asyncio.Task[None]]:
    """Import *service* and wait until it answers."""
    server, context = open_service(service)
    task = asyncio.create_task(server.serve(), name=service.name, context=context)
    while not server.started:
        if task.done():
            task.result()
            raise RuntimeError(f"{service.name} did not start")
        await asyncio.sleep(0.02)
    return server, task


async def run(services: list[Service]) -> int:
    """Serve until told to stop, or until one of *services* stops by itself. Returns the exit code."""
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    told = asyncio.create_task(stop.wait())
    running: list[tuple[uvicorn.Server, asyncio.Task[None]]] = []
    shipper = shipper_for(SHARED, os.environ)
    code = 0
    try:
        for service in services:  # one after the other: a small CPU gains nothing from starting them at once, and the later ones ask the first
            starting = asyncio.create_task(start(service))
            await asyncio.wait({starting, told}, return_when=asyncio.FIRST_COMPLETED)
            if not starting.done():
                starting.cancel()
                return 0
            running.append(starting.result())
        settle()
        if shipper is not None:
            await shipper.start()
        await asyncio.wait({told, *(task for _, task in running)}, return_when=asyncio.FIRST_COMPLETED)
        if not told.done():
            ended = next(task for _, task in running if task.done())
            logger.error("%s stopped by itself; stopping the others so that all start again", ended.get_name())
            code = 1
    finally:
        if shipper is not None:
            await shipper.stop()
        for server, _ in running:
            server.should_exit = True
        if running:
            _, late = await asyncio.wait([task for _, task in running], timeout=STOPPING_SECONDS)
            for task in late:
                task.cancel()
    return code


def main() -> None:
    logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)
    separate()
    services = chosen(os.environ.get("PAWABASE_OFF", ""))
    sys.path[:0] = [str(APPS / service.name) for service in services]
    with asyncio.Runner(loop_factory=uvicorn.Config("", loop="uvloop").get_loop_factory()) as runner:
        code = runner.run(run(services))
    sys.exit(code)


if __name__ == "__main__":
    main()
