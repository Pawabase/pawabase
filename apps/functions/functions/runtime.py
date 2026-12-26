"""Spin, the program that runs the sandboxes: kept running beside the service, and asked over this machine's own network.

One Spin serves one component, the runner, for every function: a component each would cost about 30 MB of memory per function. The runner gets a
function's code and values with every call (:mod:`runner/src/index.js`), so a deploy changes nothing here.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import itertools
import json
import logging
import os
import signal
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from functions.settings import Settings
from functions.turns import Turns

logger = logging.getLogger("functions")

PORT = 47213
WAIT_SECONDS = 5.0
#: Spin is up in a second or two. The very first time on a new kind of processor it has to compile the runner again, which takes longer than anyone waits.
START_SECONDS = 15.0
#: Networks a function may not reach. This machine itself is let through, on the one port :meth:`Runtime.hosts` allows.
PRIVATE = ["0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/3",
           "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "fc00::/7", "fe80::/10"]  # fmt: skip
#: A header is about one hop, or is worked out again on the way.
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "te", "trailer", "proxy-authenticate", "proxy-authorization", "date"}
LOGS, FAILED = "x-pawabase-logs", "x-pawabase-failed"

MANIFEST = """spin_manifest_version = 2
[application]
name = "functions"
version = "1.0.0"
[[trigger.http]]
route = "/..."
component = "runner"
[component.runner]
source = {source}
allowed_outbound_hosts = {hosts}
"""


@dataclass
class Answer:
    status: int
    headers: list[tuple[str, str]]
    body: bytes
    logs: list[list[str]]
    failed: bool
    ms: float


def refused(status: int, code: str, message: str, ms: float = 0.0) -> Answer:
    body = json.dumps({"error": code, "message": message}).encode()
    return Answer(status, [("content-type", "application/json")], body, [["error", message]], True, ms)


def packed(head: dict[str, Any], body: bytes) -> bytes:
    """A call as the runner reads it (runner/src/index.js). The code goes as it is: as JSON, a large one would take the sandbox twice as long to read."""
    code = head["code"].encode()
    rest = json.dumps({key: value for key, value in head.items() if key != "code"}, default=str).encode()
    return b"".join((len(rest).to_bytes(4, "big"), len(code).to_bytes(4, "big"), rest, code, body))


class Spin:
    """One running Spin, on a port of its own."""

    def __init__(self, port: int, process: asyncio.subprocess.Process | None, http: httpx.AsyncClient) -> None:
        self.port, self.process, self.http = port, process, http
        self.calls = 0
        #: Set when a call ran out of time: Spin cannot end that call, so this Spin is ended instead, once its other calls are done.
        self.worn = asyncio.Event()

    async def listening(self) -> bool:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.port), 1)
        except (OSError, TimeoutError):
            return False
        writer.close()
        return True

    async def end(self) -> None:
        if self.process is not None and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGKILL)  # `spin up` runs the server as a child: both go. A looping one does not hear SIGTERM
            await self.process.wait()
        await self.http.aclose()


class Runtime:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.transport = transport
        self.places = settings.places()
        self.room = asyncio.Semaphore(self.places)
        self.turns = Turns()
        self.ports = itertools.cycle(range(PORT, PORT + 8))
        self.current: Spin | None = Spin(PORT, None, self._http(PORT)) if transport is not None else None
        self.up = asyncio.Event()
        self.used = time.monotonic()
        self.task: asyncio.Task[None] | None = None
        self.ending: set[asyncio.Task[None]] = set()

    def _http(self, port: int) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=self.settings.timeout, transport=self.transport,
                                 limits=httpx.Limits(max_connections=self.places))  # fmt: skip

    def hosts(self) -> list[str]:
        """Where functions may connect: any https address, the project's own, and this service, their way into the project."""
        own = urlsplit(self.settings.project_url)
        project = [f"{own.scheme}://{own.hostname}:{own.port or (443 if own.scheme == 'https' else 80)}"] if own.hostname else []
        return ["https://*:443", f"http://127.0.0.1:{self.settings.port}", *project]

    def outside_only(self) -> bool:
        """Whether private addresses are refused, whatever name leads to them. Not on a project that is itself at one, such as localhost."""
        host = urlsplit(self.settings.project_url).hostname or "localhost"
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return host != "localhost" and not host.endswith((".localhost", ".local", ".test", ".internal"))

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.used = time.monotonic()
            self.task = asyncio.create_task(self._keep())

    async def _launch(self, folder: Path) -> Spin:
        port = next(self.ports)
        process = await asyncio.create_subprocess_exec(
            self.settings.spin, "up", "--quiet", "-f", str(folder / "spin.toml"), "--runtime-config-file", str(folder / "config.toml"), "--listen", f"127.0.0.1:{port}",
            "--max-instance-memory", str(self.settings.memory_mb * 1024 * 1024), "--log-dir", str(folder / "logs"),
            # a call that never pauses holds a thread: with one for each call the others carry on
            env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), "RAYON_NUM_THREADS": "1",
                 "TOKIO_WORKER_THREADS": str(self.places + 2)}, cwd=folder, start_new_session=True, stdout=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        spin = Spin(port, process, self._http(port))
        try:
            while process.returncode is None and not await spin.listening():
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            await spin.end()
            raise
        return spin

    async def _keep(self) -> None:
        """Keep one Spin answering, until nobody has called for a while: another takes its place when it ends, or when a call in it ran out of time."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "spin.toml").write_text(MANIFEST.format(source=json.dumps(self.settings.runner), hosts=json.dumps(self.hosts())))
            (folder / "config.toml").write_text(f"[outbound_networking]\nblock_networks = {json.dumps(PRIVATE)}\n" if self.outside_only() else "")
            while True:
                spin = await self._launch(folder)
                old, self.current = self.current, spin
                if old is not None:
                    task = asyncio.create_task(self._retire(old))
                    self.ending.add(task)
                    task.add_done_callback(self.ending.discard)
                if spin.process.returncode is None:
                    self.up.set()
                if await self._watch(spin):
                    return
                if spin.process.returncode is not None:
                    self.up.clear()
                    self.current = None
                    await spin.end()
                    logger.warning("the function runtime ended with %s; starting it again", spin.process.returncode)
                    await asyncio.sleep(1)

    async def _watch(self, spin: Spin) -> bool:
        """Until *spin* has to be replaced. True when it was stopped because nobody called."""
        ended, worn = asyncio.create_task(spin.process.wait()), asyncio.create_task(spin.worn.wait())
        idle = self.settings.sleep_after
        try:
            while not (await asyncio.wait({ended, worn}, return_when=asyncio.FIRST_COMPLETED, timeout=min(5, idle) if idle else None))[0]:
                if not spin.calls and time.monotonic() - self.used > idle:
                    self.up.clear()
                    self.current = None  # from here on a call starts another one
                    self.task = None
                    await spin.end()
                    return True
        finally:
            ended.cancel(), worn.cancel()
        return False

    async def _retire(self, spin: Spin) -> None:
        until = time.monotonic() + self.settings.timeout + 1
        while spin.calls and time.monotonic() < until and spin.process.returncode is None:
            await asyncio.sleep(0.1)
        await spin.end()

    async def stop(self) -> None:
        for task in [self.task, *self.ending]:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if self.current is not None:
            await self.current.end()

    async def ready(self) -> bool:
        """Whether a call would be answered. Asleep counts: the call wakes it."""
        return self.task is None or (self.current is not None and await self.current.listening())

    async def _awake(self) -> None:
        self.used = time.monotonic()
        if self.current is None:
            self.start()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.up.wait(), START_SECONDS)

    async def run(self, head: dict[str, Any], body: bytes, *, patient: bool = False) -> Answer:
        """Run one call. *head* is what the runner reads: ``code``, ``env``, ``user``, ``method``, ``url``, ``path``, ``headers`` and what started it."""
        try:
            async with asyncio.timeout(None if patient else WAIT_SECONDS):
                await self._place()
        except TimeoutError:
            return refused(503, "busy", "Too many functions are running. Try again in a moment.")
        try:
            await self._awake()
            spin = self.current
            if spin is None:
                return refused(503, "starting", "Functions are starting. Try again in a moment.")
            return await self._call(spin, head, body)
        finally:
            self.used = time.monotonic()
            self.turns.done()
            self.room.release()

    async def _place(self) -> None:
        """Memory for one more, then a processor for it."""
        await self.room.acquire()
        try:
            await self.turns.take()
        except asyncio.CancelledError:
            self.room.release()
            raise

    async def _call(self, spin: Spin, head: dict[str, Any], body: bytes) -> Answer:
        spin.calls += 1
        started = time.perf_counter()
        spent = lambda: (time.perf_counter() - started) * 1000  # noqa: E731
        try:
            reply = await asyncio.wait_for(spin.http.post("/", content=packed(head, body), headers={"accept-encoding": "identity"}), self.settings.timeout)
        except (TimeoutError, httpx.TimeoutException):
            spin.worn.set()
            return refused(504, "timed_out", f"The function took longer than {self.settings.timeout} seconds.", spent())
        except httpx.HTTPError:
            return refused(503, "starting", "Functions are starting. Try again in a moment.", spent())
        finally:
            spin.calls -= 1
        if LOGS not in reply.headers:  # the sandbox was ended before the runner could answer
            return refused(500, "function_stopped", f"The function was stopped. It may have used more than {self.settings.memory_mb} MB of memory.", spent())
        logs = json.loads(base64.b64decode(reply.headers[LOGS]))
        headers = [(k, v) for k, v in reply.headers.multi_items() if k not in HOP and k not in (LOGS, FAILED)]
        return Answer(reply.status_code, headers, reply.content, logs, FAILED in reply.headers, spent())
