"""One running Spin, the program that serves the sandboxes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from pathlib import Path

import httpx

from functions.runtime.network import PRIVATE_NETWORKS, allowed_hosts, blocks_private
from functions.settings import Settings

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


def write_config(folder: Path, settings: Settings) -> None:
    """The two files :meth:`Spin.launch` starts from."""
    manifest = MANIFEST.format(source=json.dumps(settings.runner), hosts=json.dumps(allowed_hosts(settings)))
    (folder / "spin.toml").write_text(manifest)
    blocked = f"[outbound_networking]\nblock_networks = {json.dumps(PRIVATE_NETWORKS)}\n" if blocks_private(settings) else ""
    (folder / "config.toml").write_text(blocked)


class Spin:
    """A Spin process on a port of its own."""

    def __init__(self, port: int, process: asyncio.subprocess.Process | None, http: httpx.AsyncClient) -> None:
        self.port, self.process, self.http = port, process, http
        self.calls = 0
        #: Set when a call ran out of time: Spin cannot end that call, so this Spin is ended instead, once its other calls are done.
        self.worn = asyncio.Event()

    @classmethod
    async def launch(cls, folder: Path, port: int, settings: Settings, http: httpx.AsyncClient) -> Spin:
        """Start one from the files in *folder* and wait until it listens, or has ended."""
        process = await asyncio.create_subprocess_exec(
            settings.spin,
            "up",
            "--quiet",
            *("-f", str(folder / "spin.toml")),
            *("--runtime-config-file", str(folder / "config.toml")),
            *("--listen", f"127.0.0.1:{port}"),
            *("--max-instance-memory", str(settings.memory_mb * 1024 * 1024)),
            *("--log-dir", str(folder / "logs")),
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", "/tmp"),
                "RAYON_NUM_THREADS": "1",
                # a call that never pauses holds a thread: with one for each call the others carry on
                "TOKIO_WORKER_THREADS": str(settings.places() + 2),
            },
            cwd=folder,
            start_new_session=True,
            stdout=asyncio.subprocess.DEVNULL,
        )
        spin = cls(port, process, http)
        try:
            while spin.alive and not await spin.listening():
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            await spin.end()
            raise
        return spin

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.returncode is None

    async def listening(self) -> bool:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.port), 1)
        except (OSError, TimeoutError):
            return False
        writer.close()
        return True

    async def end(self) -> None:
        if self.alive:
            with contextlib.suppress(ProcessLookupError):
                # `spin up` runs the server as a child: both go. One that is busy looping does not hear SIGTERM
                os.killpg(self.process.pid, signal.SIGKILL)
            await self.process.wait()
        await self.http.aclose()
