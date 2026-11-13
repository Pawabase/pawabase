"""Running the server: two listeners, one process.

The **public** listener serves the application behind the edge: clients, SDKs and the CLI. The **internal** listener serves the application
itself, for the services that manage it (Studio), which authenticate with service tokens. It is the same process and the same objects, so
what Studio manages is exactly what the public side serves.

Signals stop both. If either listener ends on its own the other is stopped too, so a container's restart policy sees one process end.

The queue worker and the scheduler are not part of this process. Unless ``worker_mode`` is ``external``, ``serve`` starts them as child
processes and keeps them running; either way they run in processes of their own, so a slow job never shares the server's event loop.

With ``server_processes`` above one (``0``: one per CPU), ``serve`` becomes a small parent: it prepares the database, binds both ports once
and starts that many server processes on the shared sockets, so the kernel spreads connections across every core. It restarts a server
process that dies and stops them all on a signal. The processes stay one server through ``core/cluster.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import multiprocessing
import os
import signal
import socket
import time

import uvicorn
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from pawabase_server.app import Server, create_server
from pawabase_server.automation.supervisor import Supervisor
from pawabase_server.core.cluster import process_count
from pawabase_server.db.database import prepare
from pawabase_server.edge.clientip import KeepPeer
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.server")


class _Listener(uvicorn.Server):
    """A listener that leaves signal handling to the primary one."""

    def capture_signals(self):  # type: ignore[override]
        return contextlib.nullcontext()


def listeners(server: Server) -> list[uvicorn.Server]:
    """The uvicorn servers for *server*, the public one first."""
    return [
        uvicorn.Server(config) if i == 0 else _Listener(config)
        for i, config in enumerate(configs(server))
    ]


def configs(server: Server) -> list[uvicorn.Config]:
    """The uvicorn configuration of each listener, the public one first."""
    s = server.settings

    # uvicorn's own proxy-header handling, applied here instead of by uvicorn so KeepPeer can record the connection's address
    # first (observability/geo.py trusts a CDN's country header by who connected, not by the rewritten client).
    def wrap(app):
        return KeepPeer(ProxyHeadersMiddleware(app, trusted_hosts=s.forwarded_allow_ips))

    common = dict(
        log_level=s.log_level,
        proxy_headers=False,
        access_log=s.log_level == "debug",
        loop=s.http_loop,
        http=s.http_protocol,
        backlog=s.http_backlog,
        timeout_keep_alive=s.http_keep_alive,
        limit_concurrency=s.http_limit_concurrency or None,
    )
    public = uvicorn.Config(wrap(server.public), host=s.host, port=s.port, **common)
    # The application's lifespan is run by the public listener; this one only serves.
    internal = uvicorn.Config(
        wrap(server.app), host=s.internal_host, port=s.internal_port, lifespan="off", **common
    )
    return [public, internal]


def planned_children(settings: Settings) -> list[tuple[str, str]]:
    """The ``(name, command)`` of each child process ``serve`` starts: none when something else runs them, or when they were put
    in this process on purpose."""
    if settings.worker_mode != "process":
        return []
    children = []
    if not settings.inline_worker:
        children.append(("worker", "worker"))
    if not settings.inline_scheduler:
        children.append(("scheduler", "scheduler"))
    return children


async def serve(settings: Settings | None = None) -> None:
    settings = settings or Settings()
    count = process_count(settings)
    if count > 1:
        await serve_processes(settings, count)
        return
    if outcome := await prepare(settings):
        logger.info("database %s", outcome)
    server = create_server(settings)
    running = listeners(server)
    s = server.settings
    logger.info(
        "public on %s:%s, internal on %s:%s", s.host, s.port, s.internal_host, s.internal_port
    )

    async def run(listener: uvicorn.Server) -> None:
        try:
            await listener.serve()
        finally:
            for other in running:
                other.should_exit = True

    supervisor = Supervisor()
    for name, command in planned_children(settings):
        supervisor.add(name, command)
    supervisor.start()
    # Children are stopped by the application's shutdown, not after the listeners return: on a signal uvicorn finishes its shutdown and
    # then re-raises the signal, which ends this process before anything placed after it would run, and would leave the children behind.
    server.app.shutdown_handlers.insert(0, supervisor.stop)
    try:
        await asyncio.gather(*(run(listener) for listener in running))
    finally:
        await supervisor.stop()


# ── several server processes ─────────────────────────────────────────────

#: A server process that dies within this many seconds of starting is restarted after a growing pause, so a broken start does not spin.
QUICK_DEATH = 10.0
MAX_PAUSE = 30.0


def bind(host: str, port: int) -> socket.socket:
    """A listening socket every server process will accept on."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.set_inheritable(True)
    return sock


def _child(
    settings: Settings, index: int, count: int, sockets: list[socket.socket], parent: int
) -> None:
    """One server process: the whole server, on the sockets the parent bound."""
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(levelname)s %(name)s: %(message)s",
    )
    settings = settings.model_copy(update={"process_index": index, "process_count": count})
    asyncio.run(_serve_child(settings, sockets, parent))


async def _serve_child(settings: Settings, sockets: list[socket.socket], parent: int) -> None:
    server = create_server(settings)
    public_config, internal_config = configs(server)
    running = [uvicorn.Server(public_config), _Listener(internal_config)]

    async def run(listener: uvicorn.Server, sock: socket.socket) -> None:
        try:
            await listener.serve(sockets=[sock])
        finally:
            for other in running:
                other.should_exit = True

    async def watch_parent() -> None:
        # If the parent is gone (killed outright), nobody will restart or stop this process: end it.
        while os.getppid() == parent:
            await asyncio.sleep(2.0)
        logger.warning("server process %d lost its parent; stopping", settings.process_index)
        for listener in running:
            listener.should_exit = True

    watcher = asyncio.create_task(watch_parent())
    try:
        await asyncio.gather(
            *(run(listener, sock) for listener, sock in zip(running, sockets, strict=True))
        )
    finally:
        watcher.cancel()


async def serve_processes(settings: Settings, count: int) -> None:
    """Run *count* server processes on shared sockets, keep them running, and stop them on a signal."""
    if outcome := await prepare(settings):
        logger.info("database %s", outcome)
    sockets = [
        bind(settings.host, settings.port),
        bind(settings.internal_host, settings.internal_port),
    ]
    for sock in sockets:
        sock.listen(settings.http_backlog)
    logger.info(
        "%d server processes: public on %s:%s, internal on %s:%s",
        count,
        settings.host,
        settings.port,
        settings.internal_host,
        settings.internal_port,
    )
    context = multiprocessing.get_context("spawn")
    parent = os.getpid()
    processes: dict[int, multiprocessing.process.BaseProcess] = {}
    started: dict[int, float] = {}
    pauses: dict[int, float] = {}

    def start(index: int) -> None:
        process = context.Process(
            target=_child,
            args=(settings, index, count, sockets, parent),
            name=f"pawabase-server-{index}",
        )
        process.start()
        processes[index] = process
        started[index] = time.monotonic()

    supervisor = Supervisor()
    for name, command in planned_children(settings):
        supervisor.add(name, command)
    supervisor.start()
    for index in range(count):
        start(index)

    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stopping.set)
    restart_at: dict[int, float] = {}
    try:
        while not stopping.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stopping.wait(), 1.0)
            if stopping.is_set():
                break
            now = time.monotonic()
            for index, process in list(processes.items()):
                if process.is_alive() or index in restart_at:
                    continue
                quick = now - started[index] < QUICK_DEATH
                pause = min(MAX_PAUSE, pauses.get(index, 0.5) * 2) if quick else 0.5
                pauses[index] = pause
                logger.error(
                    "server process %d stopped (exit %s); starting it again in %.1fs",
                    index,
                    process.exitcode,
                    pause,
                )
                restart_at[index] = now + pause
            for index, when in list(restart_at.items()):
                if now >= when:
                    del restart_at[index]
                    start(index)
    finally:
        logger.info("stopping %d server processes", len(processes))
        for process in processes.values():
            if process.is_alive() and process.pid:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process.pid, signal.SIGTERM)
        deadline = time.monotonic() + settings.drain_grace + 15
        for process in processes.values():
            await asyncio.to_thread(process.join, max(0.1, deadline - time.monotonic()))
            if process.is_alive():
                process.kill()
        await supervisor.stop()
        for sock in sockets:
            sock.close()
