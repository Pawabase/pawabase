"""The addresses other services send to, and the messages that came."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from functions.common.clock import hours_ago, now
from functions.jobs.models import MAX_REPLAYED
from functions.jobs.store import OPEN, Jobs
from functions.store.database import Database, Row, per_step, read
from functions.webhooks.incoming.verify import contents

#: How many messages stay, how much they may weigh together, and how many refused ones stay for each address.
KEEP_RECEIVED, KEEP_BYTES, KEEP_REFUSED = 5000, 100 * 1024 * 1024, 200

#: A message with the latest run of its function.
WITH_RUN = "FROM received r LEFT JOIN jobs j ON j.id = (SELECT max(id) FROM jobs WHERE received_id = r.id)"
COLUMNS = """
r.id, r.source, r.key, r.type, r.at, r.repeats, r.refused, length(r.body) AS size,
j.id AS job_id, j.target AS function, j.state, j.attempts, j.status, j.error, j.ms
"""
RESULTS = {
    "refused": "r.refused IS NOT NULL",
    "failed": "j.state = 'failed'",
    "done": "j.state = 'done'",
    "waiting": "j.state IN ('waiting', 'running')",
    "kept": "r.refused IS NULL AND j.id IS NULL",
}


class Incoming:
    def __init__(self, db: Database, jobs: Jobs) -> None:
        self.db, self.jobs = db, jobs
        #: When each address last had a refused message written down: a flood of them is one line a second.
        self._refused: dict[str, float] = {}

    # ── addresses ──

    async def sources(self) -> list[Row]:
        """Every address with its last day."""
        rows = await self.db.sql(
            """
            SELECT i.*, count(r.id) AS received, coalesce(sum(r.refused IS NOT NULL), 0) AS refused,
                (SELECT max(at) FROM received WHERE source = i.name) AS last_at
            FROM incoming i LEFT JOIN received r ON r.source = i.name AND r.at > ?
            GROUP BY i.name ORDER BY i.name
            """,
            hours_ago(24),
        )
        return [read(row, written=["options"], flags=["enabled"]) for row in rows]

    async def source(self, name: str) -> Row | None:
        rows = await self.db.sql("SELECT * FROM incoming WHERE name = ?", name)
        return read(rows[0], written=["options"], flags=["enabled"]) if rows else None

    def secret(self, source: Row) -> str:
        return self.db.open(source["sealed"])

    async def save_source(
        self, name: str, *, kind: str, secret: str | None, options: dict[str, Any], function: str | None, enabled: bool
    ) -> None:
        """*secret* ``None`` keeps the one it has."""
        await self.db.sql(
            """
            INSERT INTO incoming (name, kind, sealed, options, function, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (name) DO UPDATE SET kind = excluded.kind, options = excluded.options, function = excluded.function,
                enabled = excluded.enabled, sealed = CASE WHEN ? THEN incoming.sealed ELSE excluded.sealed END
            """,
            *(name, kind, self.db.seal(secret or ""), json.dumps(options), function, int(enabled), now(), secret is None),
        )

    async def delete_source(self, name: str) -> None:
        """The address and what it received. Runs that ended stay in the history."""

        def work(db: sqlite3.Connection) -> None:
            db.execute(f"DELETE FROM jobs WHERE {OPEN} AND received_id IN (SELECT id FROM received WHERE source = ?)", (name,))
            db.execute("DELETE FROM received WHERE source = ?", (name,))
            db.execute("DELETE FROM incoming WHERE name = ?", (name,))

        await self.db.together(work)

    # ── taking messages ──

    async def take(self, source: Row, *, key: str | None, type_: str, headers: dict[str, str], body: bytes) -> int | None:
        """Write a message down together with the run it starts. ``None`` when it was here before."""
        name = source["name"]

        def work(db: sqlite3.Connection) -> int | None:
            made = db.execute(
                """
                INSERT INTO received (source, key, type, at, headers, body) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING RETURNING id
                """,
                (name, key, type_[:200], now(), json.dumps(headers), body),
            ).fetchone()
            if made is None:
                db.execute("UPDATE received SET repeats = repeats + 1 WHERE source = ? AND key = ?", (name, key))
                return None
            if source["function"]:
                self._start(db, name, source["function"], made["id"])
            if made["id"] % 100 == 0:
                self.prune(db)
            return made["id"]

        return await self.db.together(work)

    async def refuse(self, name: str, reason: str) -> None:
        """Write down that a message was not accepted, but nothing it said."""
        if time.time() - self._refused.get(name, 0) < 1:
            return
        self._refused[name] = time.time()

        def work(db: sqlite3.Connection) -> None:
            db.execute(
                "INSERT INTO received (source, type, at, headers, body, refused) VALUES (?, '', ?, '{}', '', ?)", (name, now(), reason)
            )
            db.execute(
                """
                DELETE FROM received WHERE refused IS NOT NULL AND source = ? AND id <= (
                    SELECT id FROM received WHERE refused IS NOT NULL AND source = ? ORDER BY id DESC LIMIT 1 OFFSET ?
                )
                """,
                (name, name, KEEP_REFUSED),
            )

        await self.db.together(work)

    @staticmethod
    def prune(db: sqlite3.Connection) -> None:
        """The latest messages stay, up to a number and a size; one whose function has not run yet always does."""
        db.execute(
            f"""
            DELETE FROM received WHERE id NOT IN (SELECT received_id FROM jobs WHERE received_id IS NOT NULL AND {OPEN}) AND id IN (
                SELECT id FROM (
                    SELECT id, row_number() OVER newest AS n, sum(length(body)) OVER newest AS size
                    FROM received WINDOW newest AS (ORDER BY id DESC)
                ) WHERE n > ? OR size > ?
            )
            """,
            (KEEP_RECEIVED, KEEP_BYTES),
        )

    # ── reading them ──

    async def received(self, *, limit: int, source: str | None, result: str | None, before: int | None) -> list[Row]:
        """The latest messages and how their function did, without what they said."""
        asked = {condition: value for condition, value in (("r.source = ?", source), ("r.id < ?", before)) if value is not None}
        where = [*asked, *([RESULTS.get(result, "0")] if result else [])] or ["1"]
        return await self.db.sql(
            f"SELECT {COLUMNS} {WITH_RUN} WHERE {' AND '.join(where)} ORDER BY r.id DESC LIMIT ?", *asked.values(), limit
        )

    async def message(self, id_: int) -> Row | None:
        """One message whole: ``raw`` as it came, and ``data`` read from it."""
        rows = await self.db.sql(f"SELECT {COLUMNS}, r.headers, r.body {WITH_RUN} WHERE r.id = ?", id_)
        if not rows:
            return None
        row = read(rows[0], written=["headers"])
        body = row.pop("body")
        raw = body.encode() if isinstance(body, str) else bytes(body)
        return {**row, "raw": raw, "data": contents(raw, row["headers"]) if raw else None}

    async def timeline(self, source: str | None, since: str, step: int) -> list[Row]:
        return await self.db.sql(
            f"""
            SELECT {per_step("r.at")} AS t, count(*) AS total,
                sum(r.refused IS NOT NULL OR coalesce(j.state, '') = 'failed') AS failed
            {WITH_RUN} WHERE r.at >= ? AND (? IS NULL OR r.source = ?) GROUP BY 1 ORDER BY 1
            """,
            *(step, step, since, source, source),
        )

    # ── running their function again ──

    async def run_again(self, id_: int, source: Row, data: Any = None) -> int:
        """Run the function with a message once more, or with *data* in its place."""
        return await self.db.together(lambda db: self._start(db, source["name"], source["function"], id_, data, again=True))

    async def replay(self, ids: list[int] | None, source: str | None, since: str) -> int:
        """Run functions with messages again: with *ids*, or with every one from *since* on whose last run failed."""
        if ids:
            which, args = f"r.id IN ({', '.join('?' * len(ids))}) AND (j.state IS NULL OR j.state NOT IN ('waiting', 'running'))", ids
        else:
            which, args = "j.state = 'failed' AND r.at >= ?", [since]

        def work(db: sqlite3.Connection) -> int:
            rows = db.execute(
                f"""
                SELECT r.id, i.name, i.function {WITH_RUN} JOIN incoming i ON i.name = r.source AND i.function IS NOT NULL
                WHERE r.refused IS NULL AND (? IS NULL OR r.source = ?) AND {which} ORDER BY r.id LIMIT {MAX_REPLAYED}
                """,
                (source, source, *args),
            ).fetchall()
            for row in rows:
                self._start(db, row["name"], row["function"], row["id"], again=True)
            return len(rows)

        return await self.db.together(work)

    def _start(self, db: sqlite3.Connection, source: str, function: str, id_: int, data: Any = None, *, again: bool = False) -> int:
        """Queue *function* with a message. *data* is what it says instead of what came in."""
        before = db.execute("SELECT max(id) AS id FROM jobs WHERE received_id = ?", (id_,)).fetchone()["id"] if again else None
        job = {"kind": "function", "target": function, "started_by": f"webhook:{source}", "body": data}
        return self.jobs.add(db, {**job, "received_id": id_, "again_of": before, "by_hand": again})
