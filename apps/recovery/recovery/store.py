"""The project's folder in the bucket. WAL-G has the commands for it, so there is no second S3 client here."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from recovery.settings import Settings
from recovery.shell import Failed, run

INDEX = "histories.json"


class Store:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.env = {**settings.tools(), "WALG_S3_PREFIX": f"s3://{settings.bucket}/{settings.prefix}".rstrip("/")}

    def read_index(self) -> list[dict[str, Any]]:
        """What a server that is gone had written down, or nothing."""
        if INDEX not in run("wal-g", "st", "ls", env=self.env):
            return []
        return json.loads(run("wal-g", "st", "cat", INDEX, env=self.env))

    def write_index(self, histories: list[dict[str, Any]]) -> None:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / INDEX
            file.write_text(json.dumps(histories))
            run("wal-g", "st", "put", str(file), INDEX, "--no-compress", "--force", env=self.env)

    def remove(self, history: str) -> None:
        try:
            run("wal-g", "st", "rm", f"{history}/", env=self.env, timeout=1800)
        except Failed as error:
            if "not exist" not in str(error) and "not found" not in str(error):
                raise
