"""What an app does last when it stops."""

import threading

from sillo import SilloApp
from sillo.record import Record
from sillo.testclient import TestClient
from tortoise import connections

from gatekit.database import database
from gatekit.setup import close_last


def test_a_task_that_writes_as_it_ends_does_not_leave_the_database_open(tmp_path):
    app = SilloApp()
    close_last(app, app.install(Record(database(f"sqlite://{tmp_path}", generate_schemas=False, schema="public"), model_modules=[])))
    wrote = []

    @app.on_shutdown
    async def give_back():
        wrote.append(await connections.get("default").execute_query("SELECT 1"))

    with TestClient(app):
        pass
    assert wrote
    assert not [t for t in threading.enumerate() if "_connection_worker_thread" in t.name]  # one per open connection
