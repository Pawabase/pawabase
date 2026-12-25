"""One process that serves every service: starting them in order, and stopping them together."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import logging.config
import multiprocessing
import os
import signal
import socket
import sys
from collections.abc import Callable
from pathlib import Path

import uvicorn
from gatekit.ship import shipper_for
from gatekit.together import SHARED, separate
from gatekit.tune import settle

from together.services import Server, Service, open_service

logger = logging.getLogger("uvicorn.error")  # said where the servers say theirs
#: The services' folders, side by side: ``/srv/apps/idhub/idhub``.
APPS = Path(__file__).resolve().parents[2]
STOPPING_SECONDS = 10


async def start(name: str, server: Server, context: contextvars.Context, port: socket.socket | None) -> asyncio.Task[None]:
    """Serve *name* and wait until it answers, on *port* when the process was given one."""
    task = asyncio.create_task(server.serve([port] if port else None), name=name, context=context)
    while not server.started:
        if task.done():
            task.result()
            raise RuntimeError(f"{name} did not start")
        await asyncio.sleep(0.02)
    return task


async def run(services: list[Service], ports: dict[str, socket.socket], ready: Callable[[], None]) -> int:
    """Serve until told to stop, or until one of *services* stops by itself. Returns the exit code."""
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    if (parent := multiprocessing.parent_process()) is not None:  # the one that shares the ports; without it nobody would stop this one
        asyncio.get_running_loop().add_reader(parent.sentinel, stop.set)
    told = asyncio.create_task(stop.wait())
    running: list[tuple[uvicorn.Server, asyncio.Task[None]]] = []
    shipper = shipper_for(SHARED, os.environ)
    code = 0
    try:
        # Import all of them before the first one listens: a process that shares its ports would take requests and then keep them waiting for imports.
        opened = [(service.name, *open_service(service)) for service in services]
        for name, server, context in opened:  # one after the other: a small CPU gains nothing from starting them at once, and the later ones ask the first
            starting = asyncio.create_task(start(name, server, context, ports.get(name)))
            await asyncio.wait({starting, told}, return_when=asyncio.FIRST_COMPLETED)
            if not starting.done():
                starting.cancel()
                return 0
            running.append((server, starting.result()))
        settle()
        ready()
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


def serve(services: list[Service], ports: dict[str, socket.socket], ready: Callable[[], None] = lambda: None) -> None:
    """One process: every one of *services*, until it is told to stop. Exits with 1 when one of them stopped by itself."""
    logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)
    separate()
    sys.path[:0] = [str(APPS / service.name) for service in services]
    with asyncio.Runner(loop_factory=uvicorn.Config("", loop="uvloop").get_loop_factory()) as runner:
        code = runner.run(run(services, ports, ready))
    sys.exit(code)
