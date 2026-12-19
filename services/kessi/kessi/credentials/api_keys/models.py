"""The project's API keys: publishable (browser-safe, policies apply) and secret (server-side, bypasses policies)."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from kessi.platform.fields import AnyJSONField


class ApiKey(Model):
    """An API key. The plaintext is shown once; only Sillo's SHA-256 hash of it is stored (a publishable key keeps its value too).

    Attributes:
        environments: Names of the environments the key is limited to; empty reaches every environment of the instance.
        scopes: Optional restrictions (``resource:read``, ``storage:*``…).
        allowed_ips: CIDRs the key may be used from; empty is anywhere.
        allowed_routes: Route rules (``GET /rest/v1/*``) the key may call; empty is every route.
    """

    id = fields.UUIDField(primary_key=True)
    environments = AnyJSONField(default=list)
    name = fields.CharField(max_length=200)
    role = fields.CharField(max_length=20, default="publishable")
    prefix = fields.CharField(max_length=24)
    key_hash = fields.CharField(max_length=128, unique=True, db_index=True)
    publishable_value = fields.CharField(max_length=128, null=True)
    scopes = AnyJSONField(default=list)
    allowed_ips = AnyJSONField(default=list)
    allowed_routes = AnyJSONField(default=list)
    expires_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)
    last_used_at = fields.DatetimeField(null=True)
    use_count = fields.IntField(default=0)
    created_by = fields.CharField(max_length=255, null=True)

    class Meta:
        table = "pb_api_keys"
