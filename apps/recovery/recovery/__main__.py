"""``python3 -m recovery watch`` is the container. The rest is for docker/vm/recovery.sh, inside the running container::

    status               what the project can go back to, as JSON
    rebuild <moment>     make the past beside the project
    end                  send the last changes and stop keeping, until "begin"
    forget               stop keeping without sending, until "begin": the data is about to be replaced
    swap, undo, tidy     put the rebuilt data in place (the database must be stopped), the old back, or delete what is left over
    begin                go on, with a new history
"""

from __future__ import annotations

import json
import logging
import signal
import sys
import threading

from recovery.agent import Agent, ask
from recovery.settings import Settings


def main(argv: list[str]) -> int:
    settings = Settings.read()
    match argv:
        case ["watch"]:
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
            stop = threading.Event()
            for name in (signal.SIGTERM, signal.SIGINT):
                signal.signal(name, lambda *_: stop.set())
            Agent(settings).run(stop)
            return 0
        case ["status"]:
            file = settings.state / "status.json"
            print(file.read_text() if file.exists() else json.dumps({"on": True, "engine": settings.engine, "days": settings.days, "problem": None, "ranges": []}))
            return 0
        case ["rebuild", moment]:
            reply = ask(settings, "rebuild", at=moment)
        case [("end" | "forget" | "swap" | "undo" | "tidy" | "begin") as do]:
            reply = ask(settings, do)
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    print(json.dumps(reply))
    return 0 if reply["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
