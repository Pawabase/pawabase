"""The service's settings, from ``FUNCTIONS_*`` environment variables."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    #: Where functions, their values and their runs are kept: one SQLite file of the service's own.
    data: str = "/data"
    idhub_url: str = "http://idhub:38471"
    service_key: str = ""
    #: Seals the values.
    secret: str = "change-me-in-production"
    #: What a function finds in ``env.PAWABASE_URL`` and ``env.PAWABASE_KEY``: the project's address and its publishable key.
    project_url: str = ""
    publishable_key: str = ""
    #: ``env.PAWABASE_PROJECT``: the project's id, which the SDK asks for.
    project_ref: str = "local"

    #: Seconds a call may take, the memory it may use, and how many run at the same time. Others wait a moment, then get a 503.
    timeout: int = 30
    memory_mb: int = 64
    at_once: int = 10
    #: Runs kept, across all functions.
    keep_runs: int = 5000

    #: The Spin program and the runner it serves, both in the image. Empty in tests, which answer for them.
    spin: str = "spin"
    runner: str = "/srv/runner.wasm"
    esbuild: str = "esbuild"
    #: Where packages a function may import are found.
    packages: str = "/srv/packages/node"
    debug: bool = False

    class Env:
        env_prefix = "FUNCTIONS_"
