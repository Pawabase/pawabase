"""A database of the project's own, and the connector that reaches it."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tablo.platform.fields import AnyJSONField, ulid_pk


class DatabaseBinding(Model):
    """Where the project's data lives when it is not the instance's own database. One instance is one project, so there is at most one row.

    ``connection_ref`` is ``connector:<id>`` (the owner's database, through their connector) or ``enc:<sealed URL>``, never a password in
    the clear. Environments are kept apart by schema inside that database.
    """

    id = ulid_pk()
    provider = fields.CharField(max_length=16, default="postgres")
    mode = fields.CharField(max_length=16, default="local")
    connection_ref = fields.TextField()
    status = fields.CharField(max_length=16, default="pending")
    last_checked_at = fields.DatetimeField(null=True)
    last_error = fields.CharField(max_length=500, null=True)
    #: Counts credential changes, so a connection pool built from the old one is not reused.
    generation = fields.IntField(default=1)

    class Meta:
        table = "pb_project_databases"


class DatabaseConnector(Model):
    """A program the project's owner runs next to their own database, so Pawabase can use it without ever holding its credentials.

    The connector dials out to Pawabase over a WebSocket (``/connect/v1/tunnel``) and answers as a Postgres server, logging into the real
    database itself with the address only it knows. While it is connected, the process holding its tunnel listens on a local port;
    the project's binding (``connector:<id>``) resolves to that port and a per-connection secret. Only hashes of the enrollment token and
    the connector key are kept; the local secret is sealed with the installation's key.
    """

    id = ulid_pk()
    name = fields.CharField(max_length=80, default="connector")
    #: ``pending`` (made, not enrolled), ``offline`` (enrolled, not connected), ``online``, ``revoked``.
    status = fields.CharField(max_length=16, default="pending", db_index=True)
    enroll_hash = fields.CharField(max_length=64, null=True, db_index=True)
    enroll_expires_at = fields.DatetimeField(null=True)
    key_hash = fields.CharField(max_length=64, null=True)
    #: Where the tunnel is reachable while it is up: the host and port of the listener, the instance holding it, and its sealed secret.
    local_host = fields.CharField(max_length=64, null=True)
    local_port = fields.IntField(null=True)
    local_secret = fields.TextField(null=True)
    instance = fields.CharField(max_length=120, null=True)
    session = fields.CharField(max_length=26, null=True)
    version = fields.CharField(max_length=40, null=True)
    #: What the connector says about itself and the database it reached: os, arch, hostname, server_version, database, user.
    info = AnyJSONField(default=dict)
    last_error = fields.CharField(max_length=500, null=True)
    connected_at = fields.DatetimeField(null=True)
    last_seen_at = fields.DatetimeField(null=True)
    #: The project's binding before it was switched to this connector, restored when the connector is removed.
    previous_ref = fields.TextField(null=True)
    previous_mode = fields.CharField(max_length=16, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "pb_database_connectors"
        ordering = ["-created_at"]
