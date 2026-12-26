"""The one process of this container. Once a minute it sends what changed; in between it does what ``docker/vm/recovery.sh`` asks."""

from __future__ import annotations

import datetime as dt
import json
import logging
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from recovery.history import Book, History, iso, now, parse
from recovery.postgres import Lost, Postgres
from recovery.settings import Settings
from recovery.shell import Failed
from recovery.sqlite import Sqlite
from recovery.store import Store
from recovery.swap import Place

log = logging.getLogger("recovery")
DAY = dt.timedelta(days=1)
INDEX_EVERY = 600


class Agent:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.state.mkdir(parents=True, exist_ok=True)
        settings.write_token()
        self.store, self.book = Store(settings), Book(settings.state)
        self.postgres: Postgres | None = None
        self.sqlite: Sqlite | None = None
        self.paused = (settings.state / "paused").exists()
        self.problem: str | None = None
        self.copying: threading.Thread | None = None
        self.index_at = self.cleaned_at = 0.0

    # ── the history being written ────────────────────────────────────────

    def start(self) -> None:
        """Go on with the history of last time, or begin one."""
        history = self.book.open
        if not self.book.all:  # a new server, or a new volume: what the last one wrote down is still in the store
            self.book.all = [History(**h) for h in self.store.read_index()]
        new = history is None or history.engine != self.settings.engine
        if new:
            history = self.book.begin(self.settings.engine)
            self.index_at = 0
        if self.settings.engine == "postgres":
            postgres = Postgres(self.settings, history.id)
            postgres.open(new=new)
            self.postgres = postgres
        self.sqlite = Sqlite(self.settings, history.id)

    def halt(self) -> None:
        for part in (self.postgres, self.sqlite):
            if part:
                part.stop()
        self.postgres = self.sqlite = None

    def tick(self) -> None:
        if self.sqlite is None:
            self.start()
        history = self.book.open
        assert history and self.sqlite
        self.sqlite.follow(self.settings.sqlite_files())
        self.sqlite.keep()
        for file in self.sqlite.following:
            history.files.setdefault(file.stem, iso(now() + dt.timedelta(seconds=1)))
        moment = now() + dt.timedelta(seconds=1)  # rounded up: going back to it must miss nothing that was sent
        if self.postgres:
            moment = self.postgres.keep()
            self._copy_when_due(history)
            if history.copied and not history.since:
                if moment <= parse(history.copied):
                    return
                history.since = history.copied
        elif not history.since and self.sqlite.following:
            history.since = iso(moment)
        if history.since:
            history.until = iso(max(moment, parse(history.since)))
        self.book.save()

    def _copy_when_due(self, history: History) -> None:
        if self.copying and self.copying.is_alive():
            return
        if history.copied and now() - parse(history.copied) < DAY:
            return
        postgres = self.postgres

        def work() -> None:
            try:
                postgres.full_copy()
                history.copied = iso(now() + dt.timedelta(seconds=1))
                log.info("full copy made")
            except Exception as error:  # noqa: BLE001 - said in the status, tried again at the next tick
                log.error("full copy: %s", error)
                self.problem = str(error)

        self.copying = threading.Thread(target=work, daemon=True)
        self.copying.start()

    def housekeeping(self) -> None:
        if time.time() - self.index_at > INDEX_EVERY:
            self.store.write_index(self.book.dump())
            self.index_at = time.time()
        if time.time() - self.cleaned_at > 6 * 3600:
            for history in self.book.outdated(self.settings.days):
                self.store.remove(history.id)
                shutil.rmtree(self.settings.state / "litestream" / history.id, ignore_errors=True)
                self.book.all.remove(history)
            self.book.save()
            if self.postgres and not (self.copying and self.copying.is_alive()):
                self.postgres.forget_before(now() - dt.timedelta(days=self.settings.days))
            self.cleaned_at = time.time()

    # ── going back ───────────────────────────────────────────────────────

    def places(self) -> list[Place]:
        s = self.settings
        found = [Place(s.functions_folder(), lambda name: name.startswith("functions.db"))]
        if s.engine == "postgres":
            return [Place(s.pgdata, lambda name: True), *found]
        return [Place(s.data / "sqlite", lambda name: not name.startswith("logs.db")), *found]

    def ask_rebuild(self, at: str) -> dict[str, Any]:
        """Make the past, beside the project, which goes on meanwhile."""
        moment, s = parse(at), self.settings
        history = self.book.at(moment, s.engine)
        if history is None:
            raise Failed("The project can't go back to that moment")
        if self.copying:
            self.copying.join()
        for place in self.places():
            place.tidy()
        names = [name for name, first in history.files.items() if parse(first) <= moment]
        self._room(names)
        main, functions = self.places()
        reader = Sqlite(s, history.id)  # with a configuration of its own: the one that keeps the project may be running
        reader.folder = s.state / "litestream" / "reading"
        reader.config = reader.folder / "config.json"
        if "functions" in names:
            reader.rebuild(moment, ["functions"], functions.new)
            self._drop_waiting(functions.new / "functions.db")
        if s.engine == "postgres":
            Postgres(s, history.id).rebuild(moment, main.new)
        else:
            reader.rebuild(moment, [n for n in names if n != "functions"], main.new)
        return {"from": history.id}

    def _room(self, names: list[str]) -> None:
        s = self.settings
        folder = s.pgdata if s.engine == "postgres" else s.data / "sqlite"
        size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
        free = shutil.disk_usage(folder).free
        if free < size * 1.3 + (512 << 20):
            raise Failed(f"The disk is too full: this needs {int(size * 1.3 / (1 << 20)) + 512} MB free and there are {free >> 20}")

    @staticmethod
    def _drop_waiting(file: Path) -> None:
        """Functions that were waiting to run at that moment did run since: not a second time."""
        with sqlite3.connect(file) as db:
            db.execute("DELETE FROM jobs WHERE state IN ('waiting', 'running')")
        db.close()
        owner = (file.parent.parent / "functions.db").stat()
        for path in file.parent.glob("functions.db*"):
            shutil.chown(path, owner.st_uid, owner.st_gid)

    def ask_end(self) -> dict[str, Any]:
        """Send the very last changes and end the history: the moment to go back to when the restore was a mistake."""
        if not self.paused:
            if self.copying:
                self.copying.join()
            self.tick()
            if self.postgres:
                self.postgres.stop()
                self.postgres.drop_slot()
            self.halt()
            self.book.end()
            self.store.write_index(self.book.dump())
            self.pause(True)
        last = self.book.all[-1] if self.book.all else None
        return {"until": last.until if last else None}

    def ask_forget(self) -> dict[str, Any]:
        """The files are about to be replaced by something else (a backup is put back): this history ends as it is."""
        self.halt()
        self.book.end()
        self.pause(True)
        return {}

    def ask_swap(self) -> dict[str, Any]:
        for place in self.places():
            if place.new.exists():
                place.swap()
        if self.settings.engine == "sqlite":  # Redis keeps things about what was just undone. On Postgres it is a container of its own
            shutil.rmtree(self.settings.data / "redis", ignore_errors=True)
            (self.settings.data / "redis").mkdir()
        return {}

    def ask_undo(self) -> dict[str, Any]:
        for place in self.places():
            place.undo()
        return {}

    def ask_tidy(self) -> dict[str, Any]:
        for place in self.places():
            place.tidy()
        return {}

    def ask_begin(self) -> dict[str, Any]:
        self.pause(False)
        return {}

    def pause(self, paused: bool) -> None:
        self.paused, flag = paused, self.settings.state / "paused"
        flag.touch() if paused else flag.unlink(missing_ok=True)

    # ── the loop ─────────────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        return {"on": True, "engine": self.settings.engine, "days": self.settings.days, "problem": self.problem, "at": iso(now()),
                "ranges": self.book.ranges(self.settings.days, self.settings.engine)}

    def write_status(self) -> None:
        file = self.settings.state / "status.json"
        file.with_suffix(".new").write_text(json.dumps(self.status()))
        file.with_suffix(".new").replace(file)

    def answer(self) -> None:
        asked = self.settings.state / "ask.json"
        if not asked.exists():
            return
        question = json.loads(asked.read_text())
        asked.unlink()
        try:
            reply = {"ok": True, **getattr(self, f"ask_{question.pop('do')}")(**question)}
        except Exception as error:  # noqa: BLE001 - whoever asked is told
            log.error("%s", error)
            reply = {"ok": False, "error": str(error)}
        self.write_status()
        file = self.settings.state / "answer.json"
        file.with_suffix(".new").write_text(json.dumps(reply))
        file.with_suffix(".new").replace(file)

    def once(self) -> None:
        """One round. Trouble is written down and tried again a minute later; only missing changes begin a new history."""
        try:
            self.tick()
            self.problem = None
            self.housekeeping()
        except Lost as error:
            log.error("%s: a new history begins", error)
            self.halt()
            self.book.end()
            self.problem = str(error)
        except Exception as error:  # noqa: BLE001
            log.error("%s", error)
            self.problem = str(error)[:300]
            self.halt()
        self.write_status()

    def run(self, stop: threading.Event) -> None:
        due = 0.0
        while not stop.wait(0.3):
            self.answer()
            if not self.paused and time.monotonic() >= due:
                due = time.monotonic() + self.settings.tick
                self.once()
        self.halt()


def ask(settings: Settings, do: str, **more: Any) -> dict[str, Any]:
    """From another process in the container: have the agent do something, and wait for it."""
    answer, asked = settings.state / "answer.json", settings.state / "ask.json"
    answer.unlink(missing_ok=True)
    asked.with_suffix(".new").write_text(json.dumps({"do": do, **more}))
    asked.with_suffix(".new").replace(asked)
    while not answer.exists():
        time.sleep(0.2)
    return json.loads(answer.read_text())
