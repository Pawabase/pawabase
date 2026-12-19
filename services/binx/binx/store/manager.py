"""Storage for every environment, on Sillo's storage package.

Objects go to the instance's S3-compatible store (or memory, for tests), each
environment and bucket under its own key prefix. Each bucket gets one Sillo driver, built once. A request gets a Sillo
:class:`~sillo.storage.Bucket` wrapping that driver with a Pawabase policy
bound to the caller's credential, so sniffing, size limits, key normalisation
and signed grants all stay Sillo's.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from gatekit import note
from sillo.exceptions import HTTPException
from sillo.storage import Bucket, MemoryDriver
from sillo.storage.base import Action, StorageEvent
from sillo.storage.errors import PolicyRefused
from sillo.storage.paths import normalise
from sillo.storage.signing import SignedGrant, Signer

from binx.buckets.policy import PolicyStorage
from binx.buckets.state import ENVIRONMENT_STORAGE, EnvironmentState
from binx.delivery.transform import Variants
from binx.platform import envvars
from binx.store.s3 import S3Driver
from binx.usage import quotas

if TYPE_CHECKING:
    from binx.container import Binx

logger = logging.getLogger("binx.storage")


class MimePatterns(tuple):
    """A bucket's ``accepts`` list that understands wildcards.

    Studio and the API store MIME *patterns* (``image/*``), but Sillo's
    ``Bucket`` checks ``resolved in accepts`` by equality, so ``image/png``
    never matched ``image/*`` and every wildcard bucket refused every upload.
    Sillo only uses ``in`` and iteration on this value, so overriding
    ``__contains__`` is enough. ``*`` and ``*/*`` accept anything; parameters
    such as ``; charset=utf-8`` and letter case are ignored.
    """

    __slots__ = ()

    def __new__(cls, patterns=()):
        return super().__new__(cls, (str(p).strip().lower() for p in patterns if str(p).strip()))

    def __contains__(self, content_type: object) -> bool:
        if not isinstance(content_type, str):
            return False
        wanted = content_type.split(";", 1)[0].strip().lower()
        major = wanted.split("/", 1)[0]
        for pattern in tuple.__iter__(self):
            if pattern in ("*", "*/*") or pattern == wanted:
                return True
            if pattern.endswith("/*") and pattern[:-2] == major:
                return True
        return False


EVENT_NAMES = {
    Action.WRITE: "file.uploaded",
    Action.DELETE: "file.deleted",
}


class StorageManager:
    """Builds and caches storage drivers per environment bucket."""

    def __init__(self, binx: Binx) -> None:
        self.binx = binx
        self.settings = binx.settings
        self._drivers: dict[tuple[str, str, str], Any] = {}
        self._signers: dict[tuple[str, str], Signer] = {}
        self._warned: set[str] = set()
        #: Rendered image variants, bounded and per process; the read policy is checked before every lookup.
        self.variants = Variants()

    def config(self, state: EnvironmentState) -> dict[str, Any]:
        """Where the environment's files go.

        The instance's store (``BINX_S3_*``) is the base. An older install's ``infra.storage`` replaces it, deprecated. Whatever
        ``<ENV>_STORAGE_*`` variables the deployment sets for this environment are laid over the result, so
        ``PRODUCTION_STORAGE_BUCKET`` alone moves one bucket and keeps the rest.
        """
        config = dict(state.infra.get("storage") or {})
        if config.get("endpoint") or config.get("driver") in ("s3", "memory"):
            if state.env_name not in self._warned:
                self._warned.add(state.env_name)
                prefix = envvars.prefix_for(state.env_name)
                logger.warning("environment %r: infra.storage is deprecated; set %s_STORAGE_* variables instead", state.env_name, prefix)
            config["driver"] = config.get("driver") or "s3"
        else:  # none, or one that named a local directory, which no longer holds files
            config = self.settings.default_storage()

        overlay: dict[str, Any] = {}
        for variable, field in ENVIRONMENT_STORAGE.items():
            value = envvars.get(state.env_name, variable)
            if value is not None:
                overlay[field] = value
        if "path_style" in overlay:
            overlay["path_style"] = envvars.boolean(state.env_name, "STORAGE_PATH_STYLE", True)
        config.update(overlay)
        if "driver" not in overlay and overlay.get("endpoint"):
            config["driver"] = "s3"
        return {key: state.secret_values.get(value, value) if isinstance(value, str) else value for key, value in config.items()}

    def upload_limit(self, state: EnvironmentState) -> int:
        """The largest upload the environment takes: its own ``MAX_UPLOAD_BYTES``, else the instance's, within the plan."""
        return quotas.upload_cap(state.project_limits, self.environment_limit(state.env_name))

    def environment_limit(self, env: str) -> int:
        """The same without the plan: what the deployment allows."""
        return envvars.integer(env, "MAX_UPLOAD_BYTES", self.settings.max_upload_bytes)

    def public_base(self, state: EnvironmentState) -> str:
        """The gateway address object URLs are built on: ``<ENV>_PUBLIC_URL`` when the environment has its own hostname, else the platform's."""
        own = envvars.get(state.env_name, "PUBLIC_URL")
        return str(own or self.settings.public_url).rstrip("/")

    def object_url(self, state: EnvironmentState, bucket: str, key: str) -> str:
        """The stable URL of an object on the application gateway. It does not depend on the storage provider."""
        path = "/".join(
            (quote(state.env_name, safe=""), quote(bucket, safe=""), quote(key, safe="/"))
        )
        return f"{self.public_base(state)}/storage/v1/files/{path}"

    def public_url(self, state: EnvironmentState, bucket: str, key: str) -> str:
        """The same object under ``/object/public``, the form the instance's services store (kessi recognises its pictures by it)."""
        path = "/".join((quote(state.env_name, safe=""), quote(bucket, safe=""), quote(key, safe="/")))
        return f"{self.public_base(state)}/storage/v1/object/public/{path}"

    def share_url(self, state: EnvironmentState, token: str) -> str:
        return f"{self.public_base(state)}/storage/v1/share/{quote(token, safe='')}"

    def signer(self, state: EnvironmentState, bucket: str) -> Signer:
        key = (state.env_name, bucket)
        signer = self._signers.get(key)
        if signer is None:
            secret = f"{self.settings.secret}:storage:{state.env_name}"
            signer = self._signers[key] = Signer(secret, f"{state.env_name}/{bucket}")
        return signer

    def signed_url(
        self,
        state: EnvironmentState,
        bucket: str,
        key: str,
        *,
        method: str = "GET",
        expires_in: int = 300,
        content_type: str = "",
        max_bytes: int = 0,
        credential: dict[str, Any] | None = None,
    ) -> str:
        """Mint a Pawabase URL so every signed transfer still passes through policy, sniffing and limits.

        In particular, never return a driver's native S3 presigned URL here: a direct PUT would let S3 accept bytes Pawabase has not
        inspected, and S3 presigned URLs cannot enforce an upload-size limit.
        """
        held = self.bucket(state, bucket, credential=credential)
        key = normalise(key)
        verb = method.upper()
        action = Action.READ if verb == "GET" else Action.WRITE
        if not held.policy.signable(action):
            raise PolicyRefused(action.value, key)
        grant = SignedGrant(
            key,
            verb,
            time.time() + max(1, min(int(expires_in), 7 * 24 * 3600)),
            content_type=content_type,
            max_bytes=max_bytes or held.max_bytes,
        )
        token = self.signer(state, bucket).sign(grant)
        base = self.settings.public_url.rstrip("/")
        path = "/".join(
            (
                quote(state.env_name, safe=""),
                quote(bucket, safe=""),
                quote(key, safe="/"),
            )
        )
        return f"{base}/storage/v1/signed/{path}?token={quote(token, safe='')}"

    @staticmethod
    def _s3(config: dict[str, Any], *path: str) -> S3Driver:
        """A driver whose keys all start with the store's prefix and then *path*: ``<prefix>/<environment>/<bucket>/``."""
        return S3Driver(
            bucket=str(config.get("bucket") or ""),
            endpoint=str(config.get("endpoint") or ""),
            region=str(config.get("region") or "us-east-1"),
            access_key=str(config.get("access_key") or ""),
            secret_key=str(config.get("secret_key") or ""),
            prefix="/".join(part for part in (str(config.get("prefix") or "").strip("/"), *path) if part),
            path_style=bool(config.get("path_style", True)),
            public_endpoint=str(config.get("public_endpoint") or ""),
            ca_cert=str(config.get("ca_cert") or ""),
        )

    def environment_drivers(self, state: EnvironmentState) -> list[Any]:
        """Drivers that together see every object of an environment, whatever its buckets are now."""
        config = self.config(state)
        if config["driver"] == "s3":
            return [self._s3(config, state.env_name)]
        return [driver for key, driver in self._drivers.items() if key[0] == state.env_name]

    def driver(self, state: EnvironmentState, bucket: str) -> Any:
        config = self.config(state)
        fingerprint = repr(sorted(config.items()))
        key = (state.env_name, bucket, fingerprint)
        driver = self._drivers.get(key)
        if driver is not None:
            return driver
        kind = config["driver"]
        if kind == "memory":
            driver = MemoryDriver()
        elif kind == "s3":
            driver = self._s3(config, state.env_name, bucket)
        else:
            raise ValueError(f"unknown storage driver {kind!r}: files are kept in an S3-compatible store")
        driver.listen(self._listener(state.env_name))
        self._drivers[key] = driver
        return driver

    async def prepare_default(self) -> str:
        """Ready the platform default storage at startup.

        For an S3-compatible default, create the remote bucket when missing. A
        service that is down or refuses the
        credentials is reported, not raised: the API still starts, and uploads
        fail with that same reason until it is fixed.

        Returns:
            A one-line description of the default storage, for the startup log.
        """
        config = self.settings.default_storage()
        if config["driver"] != "s3":
            return f"storage: {config['driver']} (default)"
        driver = self._s3(config)
        where = f"{config['endpoint'] or 'aws'}/{config['bucket']}"
        try:
            created = await driver.ensure_bucket()
        except Exception as error:
            return f"storage: s3 {where} NOT READY ({error})"
        finally:
            await driver.close()
        return f"storage: s3 {where} ({'bucket created' if created else 'ready'})"

    def _listener(self, env: str):
        async def listener(event: StorageEvent) -> None:
            note("storage", f"{event.action.value}:{event.bucket}/{event.key}", append=True)
            name = EVENT_NAMES.get(event.action)
            if name and event.outcome == "ok":
                await self.binx.events.emit(
                    env,
                    name,
                    {
                        "bucket": event.bucket,
                        "key": event.key,
                        "size": event.size,
                        "driver": event.driver,
                    },
                    subject=f"{event.bucket}/{event.key}",
                )

        return listener

    def bucket(
        self,
        state: EnvironmentState,
        name: str,
        *,
        credential: dict[str, Any] | None = None,
        overwrite: bool = False,
    ) -> Bucket:
        """A Sillo bucket for this request, with its policy bound to *credential*.

        With *overwrite*, a write is answered by the bucket's update policy (replacing an object that exists) instead of its
        upload policy.
        """
        model = state.buckets.get(name)
        if model is None:
            raise HTTPException(status_code=404, detail=f"no bucket {name!r}")
        policy = PolicyStorage(
            state.engine,
            read="public" if model.public else (model.read_policy or "authenticated"),
            write=(
                (model.update_policy or model.write_policy or "authenticated")
                if overwrite
                else (model.write_policy or "authenticated")
            ),
            list=model.list_policy,
            update=model.update_policy,
            delete=model.delete_policy,
            credential=credential,
            env=state.env_name,
            signed_reads=model.signed_downloads,
            signed_writes=model.signed_uploads,
        )
        max_bytes = quotas.upload_cap(state.project_limits, int(model.max_bytes)) if model.max_bytes else self.upload_limit(state)
        # Sillo buckets name themselves in storage events; keep the Pawabase name.
        return quotas.MeteredBucket(
            name,
            self.driver(state, name),
            policy=policy,
            max_bytes=max_bytes,
            accepts=MimePatterns(model.accepts or ()),
            binx=self.binx,
            limits=state.project_limits,
        )

    async def close(self) -> None:
        for driver in self._drivers.values():
            try:
                await driver.close()
            except Exception:
                pass
        self._drivers.clear()
