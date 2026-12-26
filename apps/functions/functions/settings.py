"""The service's settings, from ``FUNCTIONS_*`` environment variables."""

from __future__ import annotations

from pathlib import Path

from sillo.config import Config


class Settings(Config):
    #: Where functions, what starts them, their values and their history are kept: one SQLite file of the service's own.
    data: str = "/data"
    idhub_url: str = "http://idhub:38471"
    #: Where the events of the instance are read, and where ``cache`` keeps things. Without it only calls and schedules start functions.
    redis_url: str = ""
    service_key: str = ""
    #: Seals the values and the webhooks' secrets.
    secret: str = "change-me-in-production"
    #: What a function finds in ``env.PAWABASE_URL`` and ``env.PAWABASE_KEY``: the project's address and its publishable key.
    project_url: str = ""
    publishable_key: str = ""
    #: ``env.PAWABASE_PROJECT``: the project's id, which the SDK asks for.
    project_ref: str = "local"

    #: Seconds a call may take, the memory it may use, and how many run at the same time (0: what fits the memory).
    #: Others wait a moment, then get a 503.
    timeout: int = 30
    memory_mb: int = 64
    at_once: int = 0
    #: Seconds without a call after which the runtime is stopped, to give its memory back. The next call starts it, in about
    #: half a second. 0 keeps it running.
    sleep_after: int = 600
    #: How much history is kept, across all functions.
    keep_runs: int = 5000
    keep_events: int = 5000
    #: Functions that wait to be run, after which no more are taken.
    max_waiting: int = 10_000

    #: The Spin program and the runner it serves, both in the image. Empty in tests, which answer for them.
    spin: str = "spin"
    runner: str = "/srv/runner.wasm"
    esbuild: str = "esbuild"
    #: Where the packages functions import are fetched from.
    registry: str = "https://registry.npmjs.org"
    #: This service's own port, where a running function reaches it (functions/bridge).
    port: int = 37619
    #: Lets webhooks go to private addresses, for a project on someone's own machine.
    private_webhooks: bool = False
    #: Reading events, schedules and queued work. Off in tests, which do it step by step.
    run_worker: bool = True
    debug: bool = False

    class Env:
        env_prefix = "FUNCTIONS_"

    @property
    def address(self) -> str:
        """The project's address, without a slash at the end."""
        return (self.project_url or "http://localhost").rstrip("/")

    def places(self) -> int:
        """How many calls run together. Few use all the memory they may, so twice as many are let in as would fit if they did."""
        if self.at_once:
            return self.at_once
        try:
            room = int(Path("/sys/fs/cgroup/memory.max").read_text()) // 2**20 - 200  # what the service and Spin need themselves
        except (OSError, ValueError):  # no limit
            return 10
        return min(50, max(2, room * 2 // self.memory_mb))
