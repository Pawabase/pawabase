"""Postgres: every change is received as it is written (``pg_receivewal``, over a replication slot) and sent off once a minute; a full copy is made once
a day. Going back means: the last full copy before the moment, and the changes from there up to it.

Nothing in the project's own Postgres has to be restarted or configured at start: one line in ``pg_hba.conf`` lets this container in.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
import time
from pathlib import Path

from recovery.history import iso, parse
from recovery.settings import Settings
from recovery.shell import Failed, run

SLOT = "pawabase_recovery"
#: What the project's disk may hold for us while the store cannot be reached. Beyond it Postgres lets go, and a new history begins.
KEEP = "2GB"


class Lost(Exception):
    """Changes are missing: this history cannot go on."""


class Postgres:
    def __init__(self, settings: Settings, history: str) -> None:
        self.settings, self.history = settings, history
        self.spool = settings.state / "spool"
        self.receiver: subprocess.Popen[str] | None = None
        self.env = {**settings.tools(), "WALG_S3_PREFIX": f"s3://{settings.bucket}/{settings.prefix}{history}/pg", "PGHOST": settings.db_host,
                    "PGPORT": str(settings.db_port), "PGUSER": "postgres", "PGDATABASE": "pawabase", "PGPASSWORD": settings.db_password}
        self.sent = ""  # the last segment that is in the store
        self.first = ""  # the first one this history gets

    # ── keeping ──────────────────────────────────────────────────────────

    def sql(self, statement: str) -> str:
        return run("psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", statement, env=self.env, timeout=60).strip()

    def open(self, *, new: bool) -> None:
        self._let_in()
        if new:
            shutil.rmtree(self.spool, ignore_errors=True)
            self.drop_slot()
        self.spool.mkdir(parents=True, exist_ok=True)
        run("pg_receivewal", "--create-slot", "--if-not-exists", "--slot", SLOT, env=self.env)
        self.first = self.sql(f"SELECT pg_walfile_name(restart_lsn) FROM pg_replication_slots WHERE slot_name = '{SLOT}'")
        self._receive()

    def _let_in(self) -> None:
        hba, line = self.settings.pgdata / "pg_hba.conf", "host replication postgres samenet scram-sha-256"
        if line not in hba.read_text():
            with hba.open("a") as handle:
                handle.write(f"\n# recovery: point in time\n{line}\n")
        self.sql(f"ALTER SYSTEM SET max_slot_wal_keep_size = '{KEEP}'")
        self.sql("SELECT pg_reload_conf()")

    def _receive(self) -> None:
        self.receiver = subprocess.Popen(["pg_receivewal", "-D", str(self.spool), "--slot", SLOT, "--no-loop"], env=self.env, stderr=subprocess.PIPE, text=True)

    def _receiving(self) -> None:
        if self.receiver and self.receiver.poll() is None:
            return
        state = self.sql(f"SELECT coalesce(wal_status, 'lost') FROM pg_replication_slots WHERE slot_name = '{SLOT}'")
        if state in ("", "lost"):
            raise Lost("Postgres no longer has the changes that were not sent")
        self._receive()

    def _send(self) -> None:
        """Every finished segment, oldest first. A file stays here until the store has it."""
        for file in sorted(self.spool.iterdir()):
            if file.suffix == ".partial":
                continue
            run("wal-g", "wal-push", str(file), env=self.env, timeout=300)
            if len(file.name) == 24:
                self.sent = max(self.sent, file.name)
            file.unlink()

    def keep(self) -> dt.datetime:
        """Send everything written so far. Returns the moment that is now safe, rounded up: going back to it must miss nothing that was sent."""
        self._receiving()
        moment = parse(self.sql("SELECT to_char((clock_timestamp() + interval '1 second') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"))
        last = self.sql("SELECT pg_walfile_name(pg_switch_wal())")
        until = time.monotonic() + 45
        while True:
            self._send()
            if last <= self.sent or last < self.first:
                return moment
            if time.monotonic() > until:
                raise Failed("Postgres did not hand over its last changes in time")
            self._receiving()
            time.sleep(0.5)

    def full_copy(self) -> None:
        run("wal-g", "backup-push", str(self.settings.pgdata), env=self.env, timeout=None)

    def forget_before(self, moment: dt.datetime) -> None:
        """Drop what only serves to go back further than *moment*: it always keeps the full copy before it."""
        if any(parse(b["finish_time"]) <= moment for b in self.copies()):
            run("wal-g", "delete", "before", "FIND_FULL", iso(moment), "--confirm", env=self.env, timeout=1800)

    def copies(self) -> list[dict]:
        try:
            found = json.loads(run("wal-g", "backup-list", "--detail", "--json", env=self.env) or "[]")
        except Failed as error:
            if "No backups" in str(error):
                return []
            raise
        return sorted(found or [], key=lambda b: parse(b["finish_time"]))

    def stop(self) -> None:
        if self.receiver and self.receiver.poll() is None:
            self.receiver.terminate()
            try:
                self.receiver.wait(10)
            except subprocess.TimeoutExpired:
                self.receiver.kill()
        self.receiver = None

    def drop_slot(self) -> None:
        """Without this Postgres would keep its changes for a reader that is gone."""
        self.sql(f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '{SLOT}'")

    # ── going back ───────────────────────────────────────────────────────

    def rebuild(self, moment: dt.datetime, to: Path) -> None:
        """The database as it was at *moment*, in the folder *to*, ready to start. The project is not touched."""
        copy = next((b for b in reversed(self.copies()) if parse(b["finish_time"]) <= moment), None)
        if copy is None:
            raise Failed("There is no full copy from before that moment")
        shutil.rmtree(to, ignore_errors=True)
        to.mkdir(mode=0o700, parents=True)
        run("wal-g", "backup-fetch", str(to), copy["backup_name"], env=self.env, timeout=None)
        (to / "recovery.signal").touch()
        run("chown", "-R", "postgres:postgres", str(to), env=self.env, timeout=600)
        if not self._replay(to, f"{moment:%Y-%m-%d %H:%M:%S}+00"):  # nothing was written after that moment, so Postgres never saw it pass: everything there is, then
            (to / "recovery.signal").touch()
            shutil.chown(to / "recovery.signal", "postgres", "postgres")
            if not self._replay(to, None):
                raise Failed("The changes up to that moment could not be read")

    def _replay(self, folder: Path, moment: str | None) -> bool:
        place = Path("/tmp/replay")
        shutil.rmtree(place, ignore_errors=True)
        place.mkdir()
        shutil.chown(place, "postgres", "postgres")
        given = {"port": "5999", "listen_addresses": "", "unix_socket_directories": str(place), "hot_standby": "off", "shared_buffers": "64MB",
                 "logging_collector": "off", "log_destination": "stderr", "max_wal_size": "512MB",
                 "restore_command": 'wal-g wal-fetch "%f" "%p"', "recovery_target_action": "promote"}
        if moment:
            given["recovery_target_time"] = moment
        options = [part for name, value in given.items() for part in ("-c", f"{name}={value}")]
        log = place / "log"
        with log.open("w") as out:
            server = subprocess.Popen(["gosu", "postgres", "postgres", "-D", str(folder), *options], env=self.env, stdout=out, stderr=out)
        ready = {**self.env, "PGHOST": str(place), "PGPORT": "5999"}
        while subprocess.run(["pg_isready", "-q"], env=ready).returncode:
            if server.poll() is not None:
                said = log.read_text()
                if moment and "before configured recovery target was reached" in said:
                    return False
                raise Failed(f"The past could not be rebuilt: {said[-600:]}")
            time.sleep(0.5)
        run("psql", "-XqAt", "-c", "CHECKPOINT", env=ready, timeout=None)
        server.send_signal(subprocess.signal.SIGINT)  # a fast stop
        server.wait(120)
        return True
