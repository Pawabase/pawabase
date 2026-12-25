"""Several processes that each serve everything, on the same ports.

One Python process uses one CPU. With two or more, giving each service processes of its own sets CPUs aside that a busy service cannot use, and loads
the same libraries once per service. Here every process is the same: this one opens the ports and hands them to each, and whichever is free takes the
next connection. Work that must happen once (schedules, change capture, sweeps) runs in the process that holds its lock (:mod:`gatekit.leader`); the
others only answer requests and take jobs from the queue.

A process that stops is started again while the others keep answering.
"""

from __future__ import annotations

import logging
import multiprocessing
import signal
import socket
import time
from multiprocessing import connection
from typing import Any

from together.services import COMMON, Service
from together.serving import serve

logger = logging.getLogger("uvicorn.error")
#: A process gets this long to finish its requests (each server has 5 seconds, the process 10), then it is killed.
STOPPING_SECONDS = 13


def _bind(port: int) -> socket.socket:
    """Claim *port* without listening: until a process does, a connection is refused, so nothing waits on a server that is still starting."""
    opened = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    opened.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    opened.bind((COMMON["host"], port))
    return opened


def _work(services: list[Service], ports: dict[str, socket.socket], ready: Any) -> None:
    serve(services, ports, ready.set)


def share(count: int, services: list[Service]) -> int:
    """Keep *count* processes running all of *services* until told to stop. Returns the exit code."""
    spawn = multiprocessing.get_context("spawn")
    ports = {service.name: _bind(service.port) for service in services}
    running: list[Any] = [None] * count
    stopping = said = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)

    def start() -> tuple[Any, bool]:
        """A new process, and whether it came up. Waits for it: they create tables when they start, and take turns doing so."""
        ready = spawn.Event()
        process = spawn.Process(target=_work, args=(services, ports, ready), name="pawabase")
        process.ready = ready  # type: ignore[attr-defined]  # kept as long as the process: one told to stop early may not have opened it yet
        process.start()
        while process.is_alive() and not stopping and not ready.wait(0.2):
            pass
        return process, ready.is_set()

    while not stopping:
        for place, process in enumerate(running):
            if stopping or (process is not None and process.is_alive()):
                continue
            if process is not None:
                logger.error("process %s stopped (exit code %s); starting another", process.pid, process.exitcode)
            running[place], up = start()
            if not up and not stopping:
                if not any(p is not None and p.is_alive() for p in running):
                    logger.error("no process could start")
                    return 1
                time.sleep(1)
        if not said and not stopping and all(p.is_alive() for p in running):
            said = True
            logger.info("all %s processes are up", count)
        connection.wait([p.sentinel for p in running if p is not None], timeout=0.5)
    started = [p for p in running if p is not None]
    for process in started:
        if process.is_alive():
            process.terminate()
    until = time.monotonic() + STOPPING_SECONDS
    for process in started:
        process.join(max(0.0, until - time.monotonic()))
        if process.is_alive():
            process.kill()
            process.join()
    return 0
