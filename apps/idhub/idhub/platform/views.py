"""What the other services may read from idhub's data, published as views in ``meta``.

A service's gate needs three facts from identity: the public halves of the signing keys, what an API key allows, and the instance's access
settings. They read them straight from the database instead of calling idhub. Only these columns are shown: ``signing_keys`` also holds
the private key, which no other role may see, and the views run with idhub's own rights, so a reader gets the columns and nothing around them.
"""

from __future__ import annotations

from gatekit.database import SQLITE, engine_of
from tortoise import connections

VIEWS = (
    # the public halves only: a token is checked with these, never made
    "CREATE OR REPLACE VIEW meta.signing_keys AS SELECT kid, public_jwk, active, retired_at FROM idhub.signing_keys",
    # an API key is stored as a hash; this is everything a gate asks about one
    "CREATE OR REPLACE VIEW meta.api_keys AS SELECT id, key_hash, role, scopes, allowed_ips, allowed_routes, expires_at, revoked_at FROM idhub.api_keys",
    # the instance-wide access rules a key answer carries
    "CREATE OR REPLACE VIEW meta.access_settings AS SELECT settings -> 'cors_origins' AS cors_origins, settings -> 'ip_allowlist' AS ip_allowlist, "
    "settings -> 'maintenance' AS maintenance FROM idhub.settings ORDER BY id LIMIT 1",
)


async def publish() -> None:
    """Make the views (safe to repeat). Run after the tables exist. On SQLite a view cannot look into another file, so a gate reads idhub's own
    file instead, naming these same columns (:mod:`gatekit.sqlite.directory`)."""
    connection = connections.get("default")
    if engine_of(connection) == SQLITE:
        return
    for statement in VIEWS:
        await connection.execute_script(statement)
