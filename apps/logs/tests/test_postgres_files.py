"""Postgres's log is a file for each hour of the day: each line is read once, from every file, in the order they were written."""

from __future__ import annotations

import asyncio
import json
import os

from logs.collect import ingest, postgres
from logs.settings import Settings


class Pool:
    """Only the place reached, which is all ``step`` asks the database for."""

    at = None

    async def fetchrow(self, _sql, _name):
        return self.at

    async def execute(self, _sql, _name, inode, off):
        self.at = {"inode": inode, "off": off}


def write(path, *messages, at: int, mode: str = "a") -> None:
    with open(path, mode) as f:
        f.writelines(json.dumps({"timestamp": "2026-12-25 10:00:00.000 UTC", "message": m}) + "\n" for m in messages)
    os.utime(path, (at, at))


def test_each_hours_file_is_read_once_and_in_order(tmp_path, monkeypatch):
    seen: list[str] = []

    async def keep(_pool, _hub, _source, events):
        seen.extend(e["message"] for e in events)

    async def nothing(*_):
        return 0

    monkeypatch.setattr(ingest, "logs", keep)
    monkeypatch.setattr(ingest, "metrics", nothing)
    pool, settings = Pool(), Settings(postgres_log=str(tmp_path / "postgres*.json"))

    def read() -> list[str]:
        async def go():
            for _ in range(20):
                if not await postgres.step(pool, None, settings):
                    return
            raise AssertionError("it never stops asking for more")

        seen.clear()
        asyncio.run(go())
        return list(seen)

    ten, eleven = tmp_path / "postgres-10.json", tmp_path / "postgres-11.json"
    write(ten, "a", at=100)
    assert read() == ["a"] and read() == []
    write(ten, "b", at=200)
    with open(ten, "a") as f:
        f.write('{"cut off')  # Postgres stopped in the middle of a line
    os.utime(ten, (200, 200))
    write(eleven, "c", at=300)
    assert read() == ["b", "c"] and read() == []
    write(ten, "d", at=400, mode="w")  # the next day: emptied, then written again
    assert read() == ["d"] and read() == []
