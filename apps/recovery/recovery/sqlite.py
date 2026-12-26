"""The SQLite files: Litestream reads each one's changes as they are written and sends them off once a minute."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import time
from pathlib import Path

from recovery.history import iso
from recovery.settings import Settings
from recovery.shell import Failed, run


class Sqlite:
    def __init__(self, settings: Settings, history: str) -> None:
        self.settings, self.history = settings, history
        self.env = settings.tools()
        self.folder = settings.state / "litestream" / history
        self.config, self.socket = self.folder / "config.json", self.folder / "socket"
        self.process: subprocess.Popen[bytes] | None = None
        self.following: list[Path] = []

    def _written(self, files: list[Path]) -> None:
        """JSON is YAML, which is what Litestream reads. ``levels``: how finely changes are kept, the first for as long as the history lasts."""
        s = self.settings
        replica = {"type": "s3", "bucket": s.bucket, "region": s.region, "sync-interval": "60s", **({"endpoint": s.endpoint, "force-path-style": True} if s.endpoint else {})}
        self.folder.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps({
            "logging": {"level": "warn"}, "socket": {"enabled": True, "path": str(self.socket), "permissions": 0o600},
            "levels": [{"interval": "1m"}, {"interval": "10m"}, {"interval": "1h"}], "l0-retention": "1h", "l0-retention-check-interval": "10m",
            "snapshot": {"interval": "24h", "retention": f"{(s.days + 2) * 24}h"},
            "dbs": [{"path": str(f), "meta-path": str(self.folder / f.stem), "replica": {**replica, "path": f"{s.prefix}{self.history}/files/{f.stem}"}} for f in files],
        }))

    def follow(self, files: list[Path]) -> None:
        """Start, or start again when a service has made a file of its own since."""
        alive = self.process is not None and self.process.poll() is None
        if files == self.following and (alive or not files):
            return
        self.stop()
        self.following = files
        if not files:
            return
        self._written(files)
        self.socket.unlink(missing_ok=True)
        self.process = subprocess.Popen(["litestream", "replicate", "-config", str(self.config)], env=self.env)
        until = time.monotonic() + 30
        while not self.socket.exists():
            if self.process.poll() is not None or time.monotonic() > until:
                raise Failed("Litestream did not start")
            time.sleep(0.2)

    def keep(self) -> None:
        """Send everything written so far, of every file."""
        for file in self.following:
            run("litestream", "sync", "-wait", "-timeout", "120", "-socket", str(self.socket), str(file), env=self.env, timeout=150)

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(30)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process, self.following = None, []

    def rebuild(self, moment: dt.datetime, names: list[str], to: Path) -> None:
        """Each file as it was at *moment*, in the folder *to*. The project is not touched."""
        to.mkdir(mode=0o700, parents=True, exist_ok=True)
        files = [Path("/past") / f"{name}.db" for name in names]
        if not files:
            return
        self._written(files)
        for file in files:
            out = to / file.name
            for old in (out, *to.glob(f"{file.name}-*")):
                old.unlink(missing_ok=True)
            run("litestream", "restore", "-config", str(self.config), "-timestamp", iso(moment), "-integrity-check", "quick", "-o", str(out), str(file), env=self.env, timeout=None)
