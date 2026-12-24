"""Services that share a process each send their own logs."""

import logging

from gatekit.ship import Shipper, action
from gatekit.together import context_of, current_service


def test_a_line_and_an_action_go_to_the_service_they_belong_to():
    make = lambda name: Shipper(url="http://logs", token="t", project="p", service=name)  # noqa: E731
    contexts = {name: context_of(name) for name in ("idhub", "tablo")}
    shippers = {name: context.run(make, name) for name, context in contexts.items()} | {"pawabase": make("pawabase")}
    for shipper in shippers.values():
        logging.getLogger().addHandler(shipper)
    try:
        contexts["tablo"].run(logging.getLogger("x").warning, "from tablo")
        logging.getLogger("x").warning("from the process")
        assert {name: [line["message"] for line in s.logs] for name, s in shippers.items()} == {"idhub": [], "tablo": ["from tablo"], "pawabase": ["from the process"]}
        action("nobody.listens")  # nothing has started: not an error
        assert current_service() == ""
    finally:
        for shipper in shippers.values():
            logging.getLogger().removeHandler(shipper)
