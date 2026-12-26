"""What this container is told, from ``RECOVERY_*`` environment variables (docker/vm/recovery.sh writes them)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    engine: str  # postgres | sqlite
    days: int  # how far back the project can go
    bucket: str
    prefix: str  # the project's own folder in the bucket: "" or "name/"
    region: str
    endpoint: str = ""  # a store that is not AWS
    role_arn: str = ""  # with a token: AWS swaps it for a temporary key to the project's folder, and the tools renew that key themselves
    token: str = ""
    sts: str = ""  # where the token is swapped, when that is not AWS (tests)
    access_key: str = ""  # or a key of your own, when you run Pawabase yourself
    secret_key: str = ""
    db_host: str = "db"
    db_port: int = 24583
    db_password: str = field(default="", repr=False)
    state: Path = Path("/state")
    pgdata: Path = Path("/var/lib/postgresql/data")  # the same path as in the database's container: WAL-G compares them
    data: Path = Path("/data")  # the all-in-one container's volume
    functions: Path = Path("/functions")  # the Functions service's volume
    tick: float = 60  # seconds between two moments that are kept

    @classmethod
    def read(cls) -> Settings:
        env = os.environ
        prefix = env.get("RECOVERY_PREFIX", "").strip("/")
        return cls(
            engine=env.get("RECOVERY_ENGINE", "postgres"), days=int(env.get("RECOVERY_DAYS") or 7), bucket=env.get("RECOVERY_BUCKET", ""),
            prefix=f"{prefix}/" if prefix else "", region=env.get("RECOVERY_REGION") or "us-east-1", endpoint=env.get("RECOVERY_ENDPOINT", ""),
            role_arn=env.get("RECOVERY_ROLE_ARN", ""), token=env.get("RECOVERY_TOKEN", ""), sts=env.get("RECOVERY_STS_ENDPOINT", ""),
            access_key=env.get("RECOVERY_ACCESS_KEY", ""),
            secret_key=env.get("RECOVERY_SECRET_KEY", ""), db_host=env.get("RECOVERY_DB_HOST") or "db", db_port=int(env.get("RECOVERY_DB_PORT") or 24583),
            db_password=env.get("POSTGRES_PASSWORD", ""), tick=float(env.get("RECOVERY_TICK") or 60),
        )

    def sqlite_files(self) -> list[Path]:
        """The project's SQLite files. Request logs are left out: they change all the time and nobody wants them undone."""
        found = [p for p in sorted((self.data / "sqlite").glob("*.db")) if p.name != "logs.db"] if self.engine == "sqlite" else []
        functions = self.functions_folder() / "functions.db"
        return [*found, *([functions] if functions.exists() else [])]

    def functions_folder(self) -> Path:
        return self.data / "functions" if self.engine == "sqlite" else self.functions

    def tools(self) -> dict[str, str]:
        """The environment WAL-G and Litestream run in: how they sign in, and settings that keep them small on a small server."""
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "AWS_REGION": self.region, "GOMEMLIMIT": "160MiB",
               "WALG_COMPRESSION_METHOD": "zstd", "WALG_UPLOAD_CONCURRENCY": "2", "WALG_UPLOAD_DISK_CONCURRENCY": "1", "WALG_DOWNLOAD_CONCURRENCY": "2",
               "WALG_S3_MAX_PART_SIZE": str(8 << 20), "WALG_UPLOAD_QUEUE": "1", "WALG_LOG_LEVEL": "ERROR"}
        if self.endpoint:
            env |= {"AWS_ENDPOINT": self.endpoint, "AWS_S3_FORCE_PATH_STYLE": "true"}
        if self.role_arn:
            env |= {"AWS_ROLE_ARN": self.role_arn, "AWS_ROLE_SESSION_NAME": "recovery", "AWS_WEB_IDENTITY_TOKEN_FILE": str(self.token_file())}
            if self.sts:
                env["AWS_ENDPOINT_URL_STS"] = self.sts
        elif self.access_key:
            env |= {"AWS_ACCESS_KEY_ID": self.access_key, "AWS_SECRET_ACCESS_KEY": self.secret_key}
        return env

    def token_file(self) -> Path:
        return self.state / "token"

    def write_token(self) -> None:
        """Readable by postgres too: it fetches its own WAL while the past is rebuilt."""
        if self.token:
            self.token_file().write_text(self.token)
            self.token_file().chmod(0o644)
