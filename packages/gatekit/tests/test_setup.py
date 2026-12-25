"""What an app does last when it stops."""

from sillo import SilloApp
from sillo.testclient import TestClient

from gatekit.setup import close_last


def test_the_database_closes_after_a_task_that_writes_as_it_ends():
    app, order = SilloApp(), []

    class Database:
        async def shutdown(self):
            order.append("database")

    database = Database()
    database.shutdown = database.shutdown  # one bound method, the one the app registers
    app.on_shutdown(database.shutdown)
    close_last(app, database)

    @app.on_shutdown
    async def give_back():
        order.append("lease")

    with TestClient(app):
        pass
    assert order == ["lease", "database"]
