"""What the service remembers, in one SQLite file: functions, what starts them, values, webhooks, events, queued work and the latest runs."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sillo.helpers.crypto import decrypt, derive_key, encrypt

SCHEMA = """
CREATE TABLE IF NOT EXISTS functions (name TEXT PRIMARY KEY, source TEXT NOT NULL, code TEXT NOT NULL, access TEXT NOT NULL DEFAULT 'key',
    version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, deployed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS versions (function TEXT NOT NULL, version INTEGER NOT NULL, source TEXT NOT NULL, code TEXT NOT NULL, packages TEXT NOT NULL, lock TEXT NOT NULL,
    at TEXT NOT NULL, back_to INTEGER, PRIMARY KEY (function, version));
CREATE TABLE IF NOT EXISTS vals (name TEXT PRIMARY KEY, sealed TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, function TEXT NOT NULL, at TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
    status INTEGER NOT NULL, failed INTEGER NOT NULL, ms REAL NOT NULL, logs TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runs_by_function ON runs (function, id);
CREATE TABLE IF NOT EXISTS triggers (id INTEGER PRIMARY KEY AUTOINCREMENT, function TEXT NOT NULL, kind TEXT NOT NULL, event TEXT, cron TEXT, every INTEGER,
    timezone TEXT NOT NULL DEFAULT 'UTC', data TEXT NOT NULL DEFAULT '{}', enabled INTEGER NOT NULL DEFAULT 1, next_at REAL, last_at REAL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS webhooks (name TEXT PRIMARY KEY, url TEXT NOT NULL, events TEXT NOT NULL, sealed TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, source TEXT NOT NULL, actor TEXT, subject TEXT,
    at TEXT NOT NULL, data TEXT NOT NULL, started INTEGER NOT NULL DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target TEXT NOT NULL, started_by TEXT NOT NULL, trigger_id INTEGER, event_id TEXT,
    event_type TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, depth INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'waiting', attempts INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL, created_at TEXT NOT NULL, finished_at TEXT, status INTEGER, error TEXT, ms REAL);
CREATE TABLE IF NOT EXISTS tries (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, at TEXT NOT NULL, status INTEGER, error TEXT, answer TEXT NOT NULL, ms REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tries_by_job ON tries (job_id);
CREATE TABLE IF NOT EXISTS incoming (name TEXT PRIMARY KEY, kind TEXT NOT NULL, sealed TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}', function TEXT, enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS received (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, key TEXT, type TEXT NOT NULL, at TEXT NOT NULL, headers TEXT NOT NULL, body BLOB NOT NULL,
    refused TEXT, repeats INTEGER NOT NULL DEFAULT 0, UNIQUE (source, key));
CREATE INDEX IF NOT EXISTS received_by_source ON received (source, id);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs (due) WHERE state = 'waiting';
CREATE INDEX IF NOT EXISTS jobs_by_target ON jobs (kind, target, id);
CREATE INDEX IF NOT EXISTS jobs_by_event ON jobs (event_id);
CREATE INDEX IF NOT EXISTS jobs_by_trigger ON jobs (trigger_id) WHERE state IN ('waiting', 'running');
"""
#: Columns that came after a table was first made.
ADDED = {
    "functions": {"packages": "TEXT NOT NULL DEFAULT '{}'", "lock": "TEXT NOT NULL DEFAULT '{}'", "roles": "TEXT NOT NULL DEFAULT '[]'",
                  "admin": "INTEGER NOT NULL DEFAULT 0", "sql": "INTEGER NOT NULL DEFAULT 0"},
    "runs": {"started_by": "TEXT NOT NULL DEFAULT 'call'", "job_id": "INTEGER"},
    "webhooks": {"headers": "TEXT NOT NULL DEFAULT ''", "old_sealed": "TEXT", "old_until": "REAL", "failing_since": "REAL", "failures": "INTEGER NOT NULL DEFAULT 0", "off_reason": "TEXT"},
    "jobs": {"received_id": "INTEGER", "again_of": "INTEGER", "by_hand": "INTEGER NOT NULL DEFAULT 0"},
}  # fmt: skip
#: On the columns above, so made after them.
INDEXES = """
CREATE INDEX IF NOT EXISTS jobs_by_received ON jobs (received_id) WHERE received_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_again ON jobs (again_of) WHERE again_of IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_of_trigger ON jobs (trigger_id, id) WHERE trigger_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS runs_by_job ON runs (job_id) WHERE job_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs (kind, target, due) WHERE state = 'waiting';
"""
#: What a function in the database holds as JSON, and what as yes or no.
WRITTEN, YES_NO = ("packages", "lock", "roles"), ("admin", "sql")
DATA_KEPT = 16_000
#: How many deploys of a function can be gone back to.
VERSIONS_KEPT = 30
#: What is deployed now is the latest of a function's versions.
KEEP_CURRENT = "INSERT OR IGNORE INTO versions (function, version, source, code, packages, lock, at) SELECT name, version, source, code, packages, lock, deployed_at FROM functions"
COPIED = ("functions", "vals", "triggers", "webhooks", "incoming")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, folder: str, secret: str, *, keep_runs: int, keep_events: int = 5000) -> None:
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(Path(folder) / "functions.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA cache_size=-4000")
        self.db.executescript(SCHEMA)
        for table, columns in ADDED.items():
            there = {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}
            for column, kind in columns.items():
                if column not in there:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.db.executescript(INDEXES)
        self.db.execute(KEEP_CURRENT)
        self.lock = threading.Lock()
        self.key = base64.urlsafe_b64encode(derive_key(secret, salt=b"pawabase:functions:v1", iterations=200_000)[0])
        self.keep_runs, self.keep_events = keep_runs, keep_events
        #: Read on every call or event, so kept in memory; only this process writes them.
        self._values: dict[str, str] | None = None
        self._deployed: dict[str, dict[str, Any]] = {}
        self._listeners: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None

    def _run(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, args).fetchall()]

    async def sql(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._run, sql, args)

    def _together(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                made = work(self.db)
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")
            return made

    async def together(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Run *work* in one transaction."""
        return await asyncio.to_thread(self._together, work)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def seal(self, value: str) -> str:
        return encrypt(value, self.key)

    def open(self, sealed: str) -> str:
        return decrypt(sealed, self.key)

    # ── a copy, for a backup of the project ──

    async def copy(self) -> dict[str, list[dict[str, Any]]]:
        """Everything a person made. Values and secrets stay sealed; history is left out."""
        return {table: await self.sql(f"SELECT * FROM {table}") for table in COPIED}

    async def put_back(self, copy: dict[str, list[dict[str, Any]]]) -> None:
        """Replace what is here with *copy*. What it holds that this version does not know is dropped."""
        def write(db: sqlite3.Connection) -> None:
            for table in COPIED:
                known = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                db.execute(f"DELETE FROM {table}")
                for row in copy.get(table, []):
                    row = {name: value for name, value in row.items() if name in known}
                    db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
            db.execute("DELETE FROM jobs WHERE state IN ('waiting', 'running')")  # work of what was here before
            db.execute("DELETE FROM versions")
            db.execute(KEEP_CURRENT)

        await self.together(write)
        self._values, self._listeners = None, None
        self._deployed.clear()

    # ── functions ──

    async def functions(self) -> list[dict[str, Any]]:
        since = (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="milliseconds")
        rows = await self.sql(
            "SELECT f.name, f.access, f.roles, f.version, f.created_at, f.deployed_at, count(r.id) AS calls, coalesce(sum(r.failed), 0) AS failures, avg(r.ms) AS ms, "
            "(SELECT max(at) FROM runs WHERE function = f.name) AS last_run, (SELECT count(*) FROM triggers t WHERE t.function = f.name AND t.kind = 'event') AS events, "
            "(SELECT count(*) FROM triggers t WHERE t.function = f.name AND t.kind = 'schedule') AS schedules, "
            "(SELECT count(*) FROM incoming i WHERE i.function = f.name) AS webhooks "
            "FROM functions f LEFT JOIN runs r ON r.function = f.name AND r.at > ? GROUP BY f.name ORDER BY f.name", since,
        )  # fmt: skip
        return [{**row, "roles": json.loads(row["roles"])} for row in rows]

    async def any(self) -> bool:
        return bool(await self.sql("SELECT 1 FROM functions LIMIT 1"))

    async def function(self, name: str) -> dict[str, Any] | None:
        """One function as it is deployed. Kept in memory until it changes."""
        if name not in self._deployed:
            rows = await self.sql("SELECT * FROM functions WHERE name = ?", name)
            if not rows:
                return None
            row = rows[0]
            self._deployed[name] = {**row, **{key: json.loads(row[key]) for key in WRITTEN}, **{key: bool(row[key]) for key in YES_NO}}
        return self._deployed[name]

    async def create(self, name: str, source: str, code: str, packages: dict[str, str], lock: dict[str, str], access: str) -> bool:
        """False when the name is taken."""
        def work(db: sqlite3.Connection) -> bool:
            made = db.execute(
                "INSERT INTO functions (name, source, code, packages, lock, access, created_at, deployed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING name",
                (name, source, code, json.dumps(packages), json.dumps(lock), access, now(), now()),
            ).fetchall()
            db.execute(f"{KEEP_CURRENT} WHERE name = ?", (name,))
            return bool(made)

        return await self.together(work)

    async def deploy(self, name: str, source: str, code: str, packages: dict[str, str], lock: dict[str, str], back_to: int | None = None) -> None:
        """Put new code in place as the next version. *back_to* is the version it was taken from, when it is an earlier one."""
        def work(db: sqlite3.Connection) -> None:
            db.execute("UPDATE functions SET source = ?, code = ?, packages = ?, lock = ?, version = version + 1, deployed_at = ? WHERE name = ?",
                       (source, code, json.dumps(packages), json.dumps(lock), now(), name))  # fmt: skip
            db.execute(f"{KEEP_CURRENT} WHERE name = ?", (name,))
            db.execute("UPDATE versions SET back_to = ? WHERE function = ? AND version = (SELECT version FROM functions WHERE name = ?)", (back_to, name, name))
            db.execute("DELETE FROM versions WHERE function = ? AND version <= (SELECT version FROM functions WHERE name = ?) - ?", (name, name, VERSIONS_KEPT))

        await self.together(work)
        self._deployed.pop(name, None)

    async def versions(self, name: str) -> list[dict[str, Any]]:
        """Its latest deploys, newest first, without their code."""
        rows = await self.sql("SELECT version, at, back_to, packages, length(source) AS size FROM versions WHERE function = ? ORDER BY version DESC", name)
        return [{**row, "packages": json.loads(row["packages"])} for row in rows]

    async def version(self, name: str, version: int) -> dict[str, Any] | None:
        rows = await self.sql("SELECT * FROM versions WHERE function = ? AND version = ?", name, version)
        return {**rows[0], "packages": json.loads(rows[0]["packages"]), "lock": json.loads(rows[0]["lock"])} if rows else None

    async def allow(self, name: str, changes: dict[str, Any]) -> None:
        """Who may call it (``access``, ``roles``) and what it may do (``admin``, ``sql``)."""
        for column in ("access", "roles", "admin", "sql"):
            if column in changes:
                value = changes[column]
                await self.sql(f"UPDATE functions SET {column} = ? WHERE name = ?", json.dumps(value) if column == "roles" else value, name)
        self._deployed.pop(name, None)

    async def delete(self, name: str) -> None:
        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM functions WHERE name = ?", (name,))
            db.execute("DELETE FROM versions WHERE function = ?", (name,))
            db.execute("DELETE FROM runs WHERE function = ?", (name,))
            db.execute("DELETE FROM triggers WHERE function = ?", (name,))
            db.execute("DELETE FROM jobs WHERE kind = 'function' AND target = ?", (name,))

        await self.together(work)
        self._deployed.pop(name, None)
        self._listeners = None

    # ── values ──

    async def values(self) -> dict[str, str]:
        if self._values is None:
            self._values = {row["name"]: self.open(row["sealed"]) for row in await self.sql("SELECT name, sealed FROM vals")}
        return self._values

    async def value_names(self) -> list[dict[str, Any]]:
        return await self.sql("SELECT name, updated_at FROM vals ORDER BY name")

    async def set_value(self, name: str, value: str) -> None:
        await self.sql("INSERT INTO vals VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET sealed = excluded.sealed, updated_at = excluded.updated_at",
                       name, self.seal(value), now())  # fmt: skip
        self._values = None

    async def delete_value(self, name: str) -> None:
        await self.sql("DELETE FROM vals WHERE name = ?", name)
        self._values = None

    # ── what starts functions ──

    async def triggers(self, function: str | None = None) -> list[dict[str, Any]]:
        rows = await self.sql("SELECT * FROM triggers WHERE ? IS NULL OR function = ? ORDER BY id", function, function)
        return [{**row, "enabled": bool(row["enabled"]), "data": json.loads(row["data"])} for row in rows]

    async def save_trigger(self, row: dict[str, Any], id_: int | None = None) -> int:
        row = {**row, "data": json.dumps(row.get("data") or {}), "enabled": int(row["enabled"])}
        columns = ("function", "kind", "event", "cron", "every", "timezone", "data", "enabled", "next_at")
        values = [row.get(column) for column in columns]
        if id_ is None:
            made = await self.sql(f"INSERT INTO triggers ({', '.join(columns)}, created_at) VALUES ({', '.join('?' * len(columns))}, ?) RETURNING id", *values, now())
            id_ = made[0]["id"]
        else:
            await self.sql(f"UPDATE triggers SET {', '.join(f'{column} = ?' for column in columns)} WHERE id = ?", *values, id_)
        self._listeners = None
        return id_

    def changed(self) -> None:
        """What events start is read again at the next one."""
        self._listeners = None

    async def delete_trigger(self, id_: int) -> None:
        await self.sql("DELETE FROM triggers WHERE id = ?", id_)
        self._listeners = None

    async def listeners(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The event triggers and webhooks that are on."""
        if self._listeners is None:
            webhooks = await self.sql("SELECT name, events FROM webhooks WHERE enabled = 1")
            self._listeners = ([t for t in await self.triggers() if t["enabled"] and t["kind"] == "event"], [{**w, "events": json.loads(w["events"])} for w in webhooks])
        return self._listeners

    # ── events and queued work ──

    async def took(self, event: dict[str, Any], work: list[dict[str, Any]], note: str | None) -> bool:
        """Write down *event* and the *work* it starts, together. False when it was here before."""

        def write(db: sqlite3.Connection) -> bool:
            data = json.dumps(event.get("data"), default=str)
            made = db.execute(
                "INSERT INTO events (id, type, source, actor, subject, at, data, started, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING n",
                (event["id"], event["type"], str(event.get("source") or ""), event.get("actor"), event.get("subject"), event.get("time") or now(),
                 data if len(data) <= DATA_KEPT else json.dumps({"cut": data[:DATA_KEPT]}), len(work), note),
            ).fetchone()  # fmt: skip
            if made is None:
                return False
            for job in work:
                self._queue(db, job)
                if job.get("trigger_id"):
                    db.execute("UPDATE triggers SET last_at = ? WHERE id = ?", (time.time(), job["trigger_id"]))
            if made["n"] % 200 == 0:
                db.execute("DELETE FROM events WHERE n <= ?", (made["n"] - self.keep_events,))
            return True

        return await self.together(write)

    def _queue(self, db: sqlite3.Connection, job: dict[str, Any]) -> int:
        made = db.execute(
            "INSERT INTO jobs (kind, target, started_by, trigger_id, event_id, event_type, body, depth, due, received_id, again_of, by_hand, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (job["kind"], job["target"], job["started_by"], job.get("trigger_id"), job.get("event_id"), job.get("event_type") or "", json.dumps(job["body"], default=str),
             job.get("depth", 0), job.get("due") or time.time(), job.get("received_id"), job.get("again_of"), int(job.get("by_hand", False)), now()),
        ).fetchone()  # fmt: skip
        if made["id"] % 200 == 0:
            db.execute("DELETE FROM jobs WHERE id <= ? AND state NOT IN ('waiting', 'running')", (made["id"] - self.keep_events,))
            db.execute("DELETE FROM tries WHERE job_id NOT IN (SELECT id FROM jobs)")
        return made["id"]

    async def queue(self, job: dict[str, Any]) -> int:
        return await self.together(lambda db: self._queue(db, job))

    async def fire(self, trigger: dict[str, Any], job: dict[str, Any] | None, next_at: float | None) -> bool:
        """A schedule's time has come: queue *job* and write down when it is next. False when it is skipped, because it is too late (no *job*) or its last run is
        still going; that is written down as well."""

        def write(db: sqlite3.Connection) -> bool:
            busy = db.execute("SELECT 1 FROM jobs WHERE trigger_id = ? AND state IN ('waiting', 'running') LIMIT 1", (trigger["id"],)).fetchone()
            queued = job is not None and not busy
            db.execute("UPDATE triggers SET next_at = ?, last_at = CASE WHEN ? THEN ? ELSE last_at END WHERE id = ?", (next_at, queued, time.time(), trigger["id"]))
            if queued:
                self._queue(db, job)
            else:
                why = "Its last run was still going." if busy else "Functions was not running when it was due."
                id_ = self._queue(db, {"kind": "function", "target": trigger["function"], "started_by": "schedule", "trigger_id": trigger["id"], "body": trigger["data"]})
                db.execute("UPDATE jobs SET state = 'skipped', error = ?, finished_at = ? WHERE id = ?", (why, now(), id_))
            return queued

        return await self.together(write)

    async def due_schedules(self) -> list[dict[str, Any]]:
        rows = await self.sql("SELECT * FROM triggers WHERE kind = 'schedule' AND enabled = 1 AND next_at <= ?", time.time())
        return [{**row, "data": json.loads(row["data"])} for row in rows]

    async def next_due(self) -> float | None:
        """When there is something to do next: queued work, or a schedule."""
        rows = await self.sql("SELECT min(at) AS at FROM (SELECT min(due) AS at FROM jobs WHERE state = 'waiting' UNION ALL SELECT min(next_at) FROM triggers WHERE kind = 'schedule' AND enabled = 1)")
        return rows[0]["at"]

    async def take(self, kind: str, count: int, each: int = 1000) -> list[dict[str, Any]]:
        """Up to *count* pieces of queued work that are due, now marked as running. No more than *each* run for one target, so one that is slow keeps no other waiting."""
        if count < 1:
            return []
        rows = await self.sql(
            "UPDATE jobs SET state = 'running', attempts = attempts + 1 WHERE id IN (SELECT id FROM (SELECT id, due, row_number() OVER (PARTITION BY target ORDER BY due) "
            "+ (SELECT count(*) FROM jobs r WHERE r.kind = j.kind AND r.target = j.target AND r.state = 'running') AS n FROM jobs j WHERE state = 'waiting' AND kind = ? AND due <= ?) "
            "WHERE n <= ? ORDER BY due LIMIT ?) RETURNING *",
            kind, time.time(), each, count,
        )  # fmt: skip
        return [{**row, "body": json.loads(row["body"])} for row in rows]

    async def finish(self, id_: int, *, state: str, status: int | None, error: str | None, ms: float, due: float | None = None) -> None:
        await self.sql("UPDATE jobs SET state = ?, status = ?, error = ?, ms = ?, finished_at = ?, due = coalesce(?, due) WHERE id = ?",
                       state, status, (error or "")[:2000] or None, round(ms, 1), None if state == "waiting" else now(), due, id_)  # fmt: skip

    async def recover(self) -> int:
        """Work that was running when the service stopped is done again."""
        return len(await self.sql("UPDATE jobs SET state = 'waiting', due = ? WHERE state = 'running' RETURNING id", time.time()))

    async def jobs(self, *, limit: int, before: int | None = None, **only: Any) -> list[dict[str, Any]]:
        asked = {column: value for column, value in {**only, "id <": before}.items() if value is not None}
        where = " AND ".join(f"{column} ?" if column.endswith("<") else f"{column} = ?" for column in asked) or "1"
        rows = await self.sql(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ?", *asked.values(), limit)
        return [{**row, "body": json.loads(row["body"])} for row in rows]

    async def waiting(self, kind: str | None = None) -> int:
        return (await self.sql("SELECT count(*) AS n FROM jobs WHERE state = 'waiting' AND (? IS NULL OR kind = ?)", kind, kind))[0]["n"]

    async def events(self, *, like: str | None, started: bool | None, limit: int) -> list[dict[str, Any]]:
        where, args = ["1"], []
        if like:
            where.append("type GLOB ?")
            args.append(like)
        if started is not None:
            where.append("started > 0" if started else "started = 0")
        rows = await self.sql(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY n DESC LIMIT ?", *args, limit)
        return [{**row, "data": json.loads(row["data"])} for row in rows]

    async def event(self, id_: str) -> dict[str, Any] | None:
        rows = await self.sql("SELECT * FROM events WHERE id = ?", id_)
        return {**rows[0], "data": json.loads(rows[0]["data"])} if rows else None

    # ── runs ──

    async def record(self, function: str, method: str, path: str, status: int, failed: bool, ms: float, logs: list[list[str]], started_by: str = "call",
                     job_id: int | None = None) -> None:
        made = await self.sql(
            "INSERT INTO runs (function, at, method, path, status, failed, ms, logs, started_by, job_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            function, now(), method, path[:500], status, int(failed), round(ms, 1), json.dumps(logs), started_by, job_id,
        )  # fmt: skip
        if made[0]["id"] % 100 == 0:
            await self.sql("DELETE FROM runs WHERE id <= ?", made[0]["id"] - self.keep_runs)

    async def runs(self, function: str, *, failed: bool | None, limit: int) -> list[dict[str, Any]]:
        only = "" if failed is None else f" AND failed = {int(failed)}"
        rows = await self.sql(f"SELECT * FROM runs WHERE function = ?{only} ORDER BY id DESC LIMIT ?", function, limit)
        return [{**row, "failed": bool(row["failed"]), "logs": json.loads(row["logs"])} for row in rows]

    async def over_time(self, function: str, since: str, step: int) -> dict[str, Any]:
        """Its runs from *since* on, per *step* seconds, and how long they took: half were faster than ``middle``, 95 in 100 faster than ``slow``."""
        bars = await self.sql("SELECT CAST(strftime('%s', at) AS INTEGER) / ? * ? AS t, count(*) AS total, sum(failed) AS failed FROM runs WHERE function = ? AND at >= ? "
                              "GROUP BY 1 ORDER BY 1", step, step, function, since)  # fmt: skip
        count = sum(bar["total"] for bar in bars)
        at = "SELECT ms FROM runs WHERE function = ? AND at >= ? ORDER BY ms LIMIT 1 OFFSET ?"
        middle, slow = [(await self.sql(at, function, since, int(count * part)))[0]["ms"] if count else None for part in (0.5, 0.95)]
        return {"step": step, "data": bars, "middle": middle, "slow": slow}

    # ── what the rest of the project asks: how the work is going ──

    async def summary(self, since: str, start: str, step: int) -> dict[str, Any]:
        """Runs and queued work from *since* on, the runs also per *step* seconds; the busiest functions and latest failures from *start* on."""
        buckets = await self.sql(
            "SELECT CAST(strftime('%s', at) AS INTEGER) / ? * ? AS t, count(*) AS runs, sum(failed) AS failed FROM runs WHERE at >= ? GROUP BY 1 ORDER BY 1", step, step, since
        )
        jobs = {row["kind"]: row for row in await self.sql(
            "SELECT kind, count(*) AS finished, sum(state = 'failed') AS failed FROM jobs WHERE state IN ('done', 'failed') AND created_at >= ? GROUP BY kind", since
        )}  # fmt: skip
        none = {"finished": 0, "failed": 0}
        return {
            "runs": {"total": sum(row["runs"] for row in buckets), "failed": sum(row["failed"] for row in buckets), "buckets": buckets},
            "top": await self.sql("SELECT function AS name, count(*) AS count FROM runs WHERE at >= ? GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 6", start),
            "failures": await self.sql("SELECT id, function, status, at FROM runs WHERE failed = 1 AND at >= ? ORDER BY id DESC LIMIT 5", start),
            "work": {**{key: jobs.get("function", none)[key] for key in none}, "waiting": await self.waiting()},
            "deliveries": {key: jobs.get("webhook", none)[key] for key in none},
            "webhooks": await self.sql("SELECT target AS name, count(*) AS total, sum(state = 'failed') AS failed FROM jobs "
                                       "WHERE kind = 'webhook' AND state IN ('done', 'failed') AND created_at >= ? GROUP BY 1", since),
            "failing_schedules": [row["function"] for row in await self.sql(
                "SELECT DISTINCT t.function FROM triggers t WHERE t.kind = 'schedule' AND t.enabled = 1 AND "
                "(SELECT state FROM jobs WHERE trigger_id = t.id AND state IN ('done', 'failed') ORDER BY id DESC LIMIT 1) = 'failed' ORDER BY 1")],
            "counts": (await self.sql("SELECT (SELECT count(*) FROM functions) AS functions, (SELECT count(*) FROM webhooks) AS webhooks, (SELECT count(*) FROM incoming) AS incoming, "
                                      "(SELECT count(*) FROM triggers WHERE kind = 'schedule') AS schedules, (SELECT count(*) FROM triggers WHERE kind = 'event') AS events"))[0],
        }  # fmt: skip
