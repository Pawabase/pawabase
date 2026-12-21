"""StorageApi's settings, from ``STORAGE_API_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from typing import Any

from sillo.config import Config

from storage_api.store.lease import lease_for


class Settings(Config):
    database_url: str = "postgres://storage_api:storage_api@127.0.0.1:24583/pawabase"
    generate_schemas: bool = False
    redis_url: str = ""
    idhub_url: str = "http://idhub:38471"
    service_key: str = ""
    #: Signs links and seals share tokens. At least 16 characters.
    secret: str = "change-me-in-production"
    #: The address file URLs start with.
    public_url: str = "http://localhost"
    project_ref: str = "local"

    # ── the object store (outside the instance) ──
    #: ``s3``, or ``memory`` for tests. Files are never kept on the instance's disk.
    backend: str = "s3"
    #: Empty is AWS.
    s3_endpoint: str = ""
    #: Where browsers reach the store, for presigned URLs.
    s3_public_endpoint: str = ""
    s3_region: str = "us-east-1"
    s3_bucket: str = "pawabase"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    #: Where to ask Cloud for a temporary key, and the token that proves which project is asking. When set, no key is held here.
    s3_lease_url: str = ""
    s3_lease_token: str = ""
    #: Every key starts with this, so one store can hold many instances. Then comes the bucket.
    s3_prefix: str = ""
    #: Address the bucket in the URL path (MinIO, Ceph).
    s3_path_style: bool = True
    #: A PEM certificate to trust for this store alone.
    s3_ca_cert: str = ""

    #: The largest single upload.
    max_upload_bytes: int = 50 * 1024 * 1024
    debug: bool = False

    class Env:
        env_prefix = "STORAGE_API_"

    def default_storage(self) -> dict[str, Any]:
        """The instance's object store, as a storage configuration."""
        if self.backend != "s3":
            return {"driver": self.backend}
        return {
            "driver": "s3",
            "endpoint": self.s3_endpoint,
            "public_endpoint": self.s3_public_endpoint,
            "bucket": self.s3_bucket,
            "region": self.s3_region,
            "access_key": self.s3_access_key,
            "secret_key": self.s3_secret_key,
            "prefix": self.s3_prefix,
            "path_style": self.s3_path_style,
            "ca_cert": self.s3_ca_cert,
            **({"lease": lease_for(self.s3_lease_url, self.s3_lease_token)} if self.s3_lease_url else {}),
        }
