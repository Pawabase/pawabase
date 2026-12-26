"""What webhooks remember. In the same file as functions, because both queue their work in ``jobs``."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from functions.webhooks.verify import contents

if TYPE_CHECKING:
    from functions.store import Store

#: A new secret is used beside the old one for a day, so the receiver can change over without missing a message.
OVERLAP = 24 * 3600
#: An address nobody answered at for this long, over at least so many tries, is turned off.
DEAD, DEAD_TRIES = 3 * 24 * 3600, 10
KEEP_RECEIVED, KEEP_BYTES, KEEP_REFUSED = 5000, 100 * 1024 * 1024, 200
OPEN = "state IN ('waiting', 'running')"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def yesterday() -> str:
    return (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="milliseconds")


class Webhooks:
    def __init__(self, store: Store) -> None:
        self.store = store
        #: When each address last had a refused message written down: a flood of them is one line a second.
        self._refused: dict[str, float] = {}

    # ── sent ──

    async def all(self) -> list[dict[str, Any]]:
        rows = await self.store.sql(
            "SELECT w.*, count(j.id) AS sent, coalesce(sum(j.state = 'failed'), 0) AS failed, coalesce(sum(j.state = 'waiting' AND j.attempts > 0), 0) AS retrying, "
            "(SELECT max(created_at) FROM jobs WHERE kind = 'webhook' AND target = w.name) AS last_at "
            "FROM webhooks w LEFT JOIN jobs j ON j.kind = 'webhook' AND j.target = w.name AND j.created_at > ? GROUP BY w.name ORDER BY w.name", yesterday(),
        )  # fmt: skip
        return [{**row, "events": json.loads(row["events"]), "enabled": bool(row["enabled"])} for row in rows]

    async def one(self, name: str) -> dict[str, Any] | None:
        rows = await self.store.sql("SELECT * FROM webhooks WHERE name = ?", name)
        return {**rows[0], "events": json.loads(rows[0]["events"]), "enabled": bool(rows[0]["enabled"])} if rows else None

    def headers(self, webhook: dict[str, Any]) -> dict[str, str]:
        return json.loads(self.store.open(webhook["headers"])) if webhook["headers"] else {}

    def secrets(self, webhook: dict[str, Any]) -> list[str]:
        """What a message is signed with: the secret, and the one before it while that still counts."""
        old = [webhook["old_sealed"]] if webhook["old_sealed"] and (webhook["old_until"] or 0) > time.time() else []
        return [self.store.open(sealed) for sealed in (webhook["sealed"], *old)]

    async def add(self, name: str, url: str, events: list[str], secret: str, headers: dict[str, str], enabled: bool) -> bool:
        """False when the name is taken."""
        made = await self.store.sql(
            "INSERT INTO webhooks (name, url, events, sealed, headers, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING name",
            name, url, json.dumps(events), self.store.seal(secret), self.store.seal(json.dumps(headers)) if headers else "", int(enabled), now(),
        )  # fmt: skip
        self.store.changed()
        return bool(made)

    async def change(self, name: str, changes: dict[str, Any]) -> None:
        made = {**changes}
        if "events" in made:
            made["events"] = json.dumps(made["events"])
        if "headers" in made:
            made["headers"] = self.store.seal(json.dumps(made["headers"])) if made["headers"] else ""
        if made.get("enabled") or "url" in made:  # another chance
            made |= {"failing_since": None, "failures": 0, "off_reason": None}
        if made:
            await self.store.sql(f"UPDATE webhooks SET {', '.join(f'{column} = ?' for column in made)} WHERE name = ?", *made.values(), name)
        self.store.changed()

    async def new_secret(self, name: str, secret: str, *, overlap: bool) -> float | None:
        """Until when the old one is used as well."""
        until = time.time() + OVERLAP if overlap else None
        await self.store.sql("UPDATE webhooks SET old_sealed = CASE WHEN ? THEN sealed END, old_until = ?, sealed = ? WHERE name = ?", overlap, until, self.store.seal(secret), name)
        self.store.changed()
        return until

    async def delete(self, name: str) -> None:
        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM webhooks WHERE name = ?", (name,))
            db.execute("DELETE FROM tries WHERE job_id IN (SELECT id FROM jobs WHERE kind = 'webhook' AND target = ?)", (name,))
            db.execute("DELETE FROM jobs WHERE kind = 'webhook' AND target = ?", (name,))

        await self.store.together(work)
        self.store.changed()

    async def tried(self, job: dict[str, Any], *, status: int | None, error: str | None, said: str, ms: float, gone: bool) -> bool:
        """Write down one try. True when the webhook was turned off because of it."""
        name, at = job["target"], time.time()

        def work(db: sqlite3.Connection) -> bool:
            db.execute("INSERT INTO tries (job_id, at, status, error, answer, ms) VALUES (?, ?, ?, ?, ?, ?)", (job["id"], now(), status, error, said[:4000], round(ms, 1)))
            if error is None:
                db.execute("UPDATE webhooks SET failing_since = NULL, failures = 0 WHERE name = ? AND failures > 0", (name,))
                return False
            row = db.execute("UPDATE webhooks SET failing_since = coalesce(failing_since, ?), failures = failures + 1 WHERE name = ? RETURNING failing_since, failures", (at, name)).fetchone()
            dead = row is not None and row["failures"] >= DEAD_TRIES and at - row["failing_since"] >= DEAD
            if dead or gone:
                reason = "The address answered that it wants no more messages (410)." if gone else "Nothing it was sent in three days arrived."
                db.execute("UPDATE webhooks SET enabled = 0, off_reason = ? WHERE name = ?", (reason, name))
            return dead or gone

        off = await self.store.together(work)
        if off:
            self.store.changed()
        return off

    # ── received ──

    async def sources(self) -> list[dict[str, Any]]:
        rows = await self.store.sql(
            "SELECT i.*, count(r.id) AS received, coalesce(sum(r.refused IS NOT NULL), 0) AS refused, (SELECT max(at) FROM received WHERE source = i.name) AS last_at "
            "FROM incoming i LEFT JOIN received r ON r.source = i.name AND r.at > ? GROUP BY i.name ORDER BY i.name", yesterday(),
        )  # fmt: skip
        return [self._source(row) for row in rows]

    @staticmethod
    def _source(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "options": json.loads(row["options"]), "enabled": bool(row["enabled"])}

    async def source(self, name: str) -> dict[str, Any] | None:
        rows = await self.store.sql("SELECT * FROM incoming WHERE name = ?", name)
        return self._source(rows[0]) if rows else None

    async def save_source(self, name: str, kind: str, secret: str | None, options: dict[str, Any], function: str | None, enabled: bool) -> None:
        """*secret* ``None`` keeps the one it has."""
        await self.store.sql(
            "INSERT INTO incoming (name, kind, sealed, options, function, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET kind = excluded.kind, "
            "sealed = CASE WHEN ? THEN incoming.sealed ELSE excluded.sealed END, options = excluded.options, function = excluded.function, enabled = excluded.enabled",
            name, kind, self.store.seal(secret or ""), json.dumps(options), function, int(enabled), now(), secret is None,
        )  # fmt: skip

    async def delete_source(self, name: str) -> None:
        def work(db: sqlite3.Connection) -> None:
            db.execute(f"DELETE FROM jobs WHERE {OPEN} AND received_id IN (SELECT id FROM received WHERE source = ?)", (name,))
            db.execute("DELETE FROM received WHERE source = ?", (name,))
            db.execute("DELETE FROM incoming WHERE name = ?", (name,))

        await self.store.together(work)

    async def take(self, source: dict[str, Any], *, key: str | None, type_: str, headers: dict[str, str], body: bytes) -> int | None:
        """Write a message down together with the run it starts. ``None`` when it was here before."""
        def work(db: sqlite3.Connection) -> int | None:
            made = db.execute("INSERT INTO received (source, key, type, at, headers, body) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING id",
                              (source["name"], key, type_[:200], now(), json.dumps(headers), body)).fetchone()  # fmt: skip
            if made is None:
                db.execute("UPDATE received SET repeats = repeats + 1 WHERE source = ? AND key = ?", (source["name"], key))
                return None
            if source["function"]:
                self._start(db, source["name"], source["function"], made["id"])
            if made["id"] % 100 == 0:
                self._prune(db)
            return made["id"]

        return await self.store.together(work)

    def _start(self, db: sqlite3.Connection, source: str, function: str, id_: int, data: Any = None, *, again: bool = False) -> int:
        """*data* is what it says instead of what came in."""
        before = db.execute("SELECT max(id) AS id FROM jobs WHERE received_id = ?", (id_,)).fetchone()["id"] if again else None
        return self.store._queue(db, {"kind": "function", "target": function, "started_by": f"webhook:{source}", "body": data, "received_id": id_, "again_of": before, "by_hand": again})

    @staticmethod
    def _prune(db: sqlite3.Connection) -> None:
        """The latest messages stay, up to a number and a size; one whose function has not run yet always does."""
        db.execute(f"DELETE FROM received WHERE id NOT IN (SELECT received_id FROM jobs WHERE received_id IS NOT NULL AND {OPEN}) AND id IN (SELECT id FROM "
                   "(SELECT id, row_number() OVER newest AS n, sum(length(body)) OVER newest AS size FROM received WINDOW newest AS (ORDER BY id DESC)) WHERE n > ? OR size > ?)",
                   (KEEP_RECEIVED, KEEP_BYTES))  # fmt: skip

    async def refuse(self, name: str, reason: str) -> None:
        if time.time() - self._refused.get(name, 0) < 1:
            return
        self._refused[name] = time.time()

        def work(db: sqlite3.Connection) -> None:
            db.execute("INSERT INTO received (source, type, at, headers, body, refused) VALUES (?, '', ?, '{}', '', ?)", (name, now(), reason))
            db.execute("DELETE FROM received WHERE refused IS NOT NULL AND source = ? AND id <= (SELECT id FROM received WHERE refused IS NOT NULL AND source = ? "
                       "ORDER BY id DESC LIMIT 1 OFFSET ?)", (name, name, KEEP_REFUSED))  # fmt: skip

        await self.store.together(work)

    #: A message with how its function did: the latest run of it.
    READ = ("SELECT r.id, r.source, r.key, r.type, r.at, r.repeats, r.refused, length(r.body) AS size, j.id AS job_id, j.target AS function, j.state, j.attempts, j.status, j.error, j.ms {more} "
            "FROM received r LEFT JOIN jobs j ON j.id = (SELECT max(id) FROM jobs WHERE received_id = r.id)")  # fmt: skip

    async def received(self, *, limit: int, source: str | None, result: str | None, before: int | None) -> list[dict[str, Any]]:
        where, args = ["1"], []
        for column, value in (("r.source = ?", source), ("r.id < ?", before)):
            if value is not None:
                where.append(column)
                args.append(value)
        only = {"refused": "r.refused IS NOT NULL", "failed": "j.state = 'failed'", "done": "j.state = 'done'", "waiting": "j.state IN ('waiting', 'running')", "kept": "r.refused IS NULL AND j.id IS NULL"}
        if result:
            where.append(only.get(result, "0"))
        return await self.store.sql(f"{self.READ.format(more='')} WHERE {' AND '.join(where)} ORDER BY r.id DESC LIMIT ?", *args, limit)

    async def message(self, id_: int) -> dict[str, Any] | None:
        """One message whole: ``raw`` as it came, and ``data`` read from it."""
        rows = await self.store.sql(f"{self.READ.format(more=', r.headers, r.body')} WHERE r.id = ?", id_)
        if not rows:
            return None
        row = rows[0]
        raw, headers = bytes(row.pop("body")) if not isinstance(row["body"], str) else row.pop("body").encode(), json.loads(row["headers"])
        return {**row, "headers": headers, "raw": raw, "data": contents(raw, headers) if raw else None}

    async def run_again(self, id_: int, source: str, function: str, data: Any = None) -> int:
        return await self.store.together(lambda db: self._start(db, source, function, id_, data, again=True))

    async def replay(self, ids: list[int] | None, source: str | None, since: str) -> int:
        """Run functions with messages again: with *ids*, or with every one since then whose last run failed."""
        which = f"r.id IN ({', '.join('?' * len(ids))}) AND (j.state IS NULL OR j.state NOT IN ('waiting', 'running'))" if ids else "j.state = 'failed' AND r.at >= ?"

        def work(db: sqlite3.Connection) -> int:
            rows = db.execute("SELECT r.id, i.name, i.function FROM received r JOIN incoming i ON i.name = r.source AND i.function IS NOT NULL "
                              "LEFT JOIN jobs j ON j.id = (SELECT max(id) FROM jobs WHERE received_id = r.id) "
                              f"WHERE r.refused IS NULL AND (? IS NULL OR r.source = ?) AND {which} ORDER BY r.id LIMIT 500", (source, source, *(ids or [since]))).fetchall()  # fmt: skip
            for row in rows:
                self._start(db, row["name"], row["function"], row["id"], again=True)
            return len(rows)

        return await self.store.together(work)

    async def timeline(self, source: str | None, since: str, step: int) -> list[dict[str, Any]]:
        return await self.store.sql(
            "SELECT CAST(strftime('%s', r.at) AS INTEGER) / ? * ? AS t, count(*) AS total, sum(r.refused IS NOT NULL OR coalesce(j.state, '') = 'failed') AS failed "
            "FROM received r LEFT JOIN jobs j ON j.id = (SELECT max(id) FROM jobs WHERE received_id = r.id) WHERE r.at >= ? AND (? IS NULL OR r.source = ?) GROUP BY 1 ORDER BY 1",
            step, step, since, source, source,
        )  # fmt: skip
