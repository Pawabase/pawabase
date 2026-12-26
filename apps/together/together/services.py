"""The services of an instance, in the order they start, and how each is served (the options each has when it runs alone)."""

from __future__ import annotations

import contextlib
import contextvars
import importlib
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from gatekit.together import context_of

#: The same for all. Logging is set up once, by the process: a server that did it again would close what the others log with. Requests are in the
#: gateway's log, so no service writes them a second time.
COMMON = {"host": "0.0.0.0", "loop": "none", "http": "httptools", "backlog": 4096, "timeout_keep_alive": 65, "timeout_graceful_shutdown": 5, "log_config": None, "access_log": False}


@dataclass(frozen=True)
class Service:
    name: str
    port: int
    options: dict[str, Any] = field(default_factory=dict)
    #: Its module holds what makes the app, not the app.
    factory: bool = False


SERVICES = (
    Service("idhub", 38471, {"limit_concurrency": 250, "proxy_headers": True}),  # first: the others ask it who is calling
    Service("logs", 44219),
    Service("tablo", 29653, {"proxy_headers": True}),
    Service("storage_api", 35219, {"proxy_headers": True}),
    Service("realtime", 41827, {"ws_ping_interval": 30, "ws_ping_timeout": 90, "ws_max_size": 1048576, "proxy_headers": True}),
    Service("flowrun", 46093, {"proxy_headers": True}),
    Service("mail", 33917, {"proxy_headers": True}),
    Service("functions", 37619, {"proxy_headers": True}, factory=True),  # only in a single process: it owns its database (docker/aio/service.sh)
    Service("control", 31748, {"proxy_headers": True}),  # last: it writes down who is up the moment it starts
)


def chosen(off: str) -> list[Service]:
    """Every service except the ones *off* names (``PAWABASE_OFF``, which can also name parts that are not services)."""
    left_out = {part.strip() for part in off.split(",")}
    return [service for service in SERVICES if service.name not in left_out]


class Server(uvicorn.Server):
    """One of several: the process, not each server, decides what a signal means."""

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        yield


def open_service(service: Service) -> tuple[Server, contextvars.Context]:
    """Import *service*'s app in a context of its own and make its server. Whatever it serves must run in that context too."""
    context = context_of(service.name)

    def load() -> Any:
        app = importlib.import_module(f"{service.name}.app").app
        return app() if service.factory else app

    app = context.run(load)
    return Server(uvicorn.Config(app, port=service.port, **{**COMMON, **service.options})), context
