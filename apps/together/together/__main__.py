"""``python -m together``: the services of an instance in one process, or in a few that each run all of them (``PAWABASE_SHARED``).

A process of its own costs each service 60 to 100 MB before it does anything: Python, the framework and the same libraries again. On a small server
that is most of the memory, so there they share one. The services do not know: each keeps its settings, its database connections and its port, and
they still call each other over HTTP, so anything that works with separate processes works here.

What is given up is the walls between them: one that stops takes the others in its process with it, and all of them start again. With more than one
process the others keep answering meanwhile (:mod:`together.processes`). Larger servers run the services separately.
"""

from __future__ import annotations

import logging.config
import os
import sys

import uvicorn

from together.processes import share
from together.services import chosen
from together.serving import serve


def main() -> None:
    services = chosen(os.environ.get("PAWABASE_OFF", ""))
    count = int(os.environ.get("PAWABASE_SHARED") or 1)
    if count <= 1:
        serve(services, {})
    logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)
    sys.exit(share(count, services))


if __name__ == "__main__":
    main()
