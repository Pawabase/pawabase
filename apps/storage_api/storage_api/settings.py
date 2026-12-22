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
    #: ``s3``, ``local`` (files on this instance's disk) or ``memory`` (tests). Empty picks: ``s3`` when an endpoint, a role or a key is given,
    #: otherwise ``local``, so a self-hosted instance works before anyone sets up a store.
    backend: str = ""
    #: Where the ``local`` backend keeps files; mount a volume here.
    local_path: str = "/data/files"
    #: Empty is AWS.
    s3_endpoint: str = ""
    #: Where browsers reach the store, for presigned URLs.
    s3_public_endpoint: str = ""
    s3_region: str = "us-east-1"
    s3_bucket: str = "pawabase"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    #: The project's identity token and the AWS role it may take. When both are set, no S3 key is held here: AWS swaps the token for a temporary key.
    s3_role_arn: str = ""
    s3_web_identity_token: str = ""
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

    def resolved_backend(self) -> str:
        if self.backend:
            return self.backend
        return "s3" if (self.s3_endpoint or self.s3_role_arn or self.s3_access_key) else "local"

    def default_storage(self) -> dict[str, Any]:
        """The instance's object store, as a storage configuration."""
        if self.resolved_backend() == "local":
            return {"driver": "local", "path": self.local_path, "prefix": self.s3_prefix}
        if self.backend and self.backend != "s3":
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
            **({"lease": lease_for(self.s3_region, self.s3_role_arn, self.s3_web_identity_token, self.s3_prefix.strip("/"))} if self.s3_role_arn and self.s3_web_identity_token else {}),
        }
