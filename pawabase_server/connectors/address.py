"""Where a project's database is while it uses a connector: ``connector:<id>`` turned into a Postgres address, or why it cannot be."""

from __future__ import annotations

from urllib.parse import quote

from pawabase_server.core.crypto import SecretBox
from pawabase_server.db.models import DatabaseConnector

#: A project's binding reference while it uses a connector.
REF_PREFIX = "connector:"


def ref_of(connector_id: str) -> str:
    return f"{REF_PREFIX}{connector_id}"


def connector_id_of(ref: str | None) -> str | None:
    return ref[len(REF_PREFIX) :] if ref and ref.startswith(REF_PREFIX) else None


async def address(box: SecretBox, connector_id: str) -> tuple[str | None, str | None]:
    """``(postgres address, None)`` while the connector is connected, else ``(None, why not)``."""
    connector = await DatabaseConnector.get_or_none(id=connector_id)
    if connector is None or connector.status == "revoked":
        return None, "the project's database connector was removed"
    if connector.status != "online" or not connector.local_port or not connector.local_secret:
        seen = (
            f" (last seen {connector.last_seen_at.isoformat(timespec='seconds')})"
            if connector.last_seen_at
            else ""
        )
        return (
            None,
            f"the project's database connector is offline{seen}: start pawabase-connector next to the database",
        )
    try:
        secret = box.open(connector.local_secret)
    except Exception:  # noqa: BLE001 - another installation's key
        return None, "the connector's session cannot be opened with this installation's key"
    host = connector.local_host or "127.0.0.1"
    # The connector ignores the user and database a client names: it always logs into its own database, as its own role.
    return (
        f"postgres://pawabase:{quote(secret, safe='')}@{host}:{connector.local_port}/pawabase",
        None,
    )
