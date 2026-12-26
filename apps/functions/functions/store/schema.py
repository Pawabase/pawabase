"""The tables, and how a file made by an earlier version is brought up to date."""

from __future__ import annotations

import sqlite3

TABLES = """
CREATE TABLE IF NOT EXISTS functions (
    name TEXT PRIMARY KEY, source TEXT NOT NULL, code TEXT NOT NULL, access TEXT NOT NULL DEFAULT 'key',
    version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, deployed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
    function TEXT NOT NULL, version INTEGER NOT NULL, source TEXT NOT NULL, code TEXT NOT NULL, packages TEXT NOT NULL,
    lock TEXT NOT NULL, at TEXT NOT NULL, back_to INTEGER, PRIMARY KEY (function, version)
);
CREATE TABLE IF NOT EXISTS vals (name TEXT PRIMARY KEY, sealed TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, function TEXT NOT NULL, at TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
    status INTEGER NOT NULL, failed INTEGER NOT NULL, ms REAL NOT NULL, logs TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_function ON runs (function, id);

CREATE TABLE IF NOT EXISTS triggers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, function TEXT NOT NULL, kind TEXT NOT NULL, event TEXT, cron TEXT, every INTEGER,
    timezone TEXT NOT NULL DEFAULT 'UTC', data TEXT NOT NULL DEFAULT '{}', enabled INTEGER NOT NULL DEFAULT 1,
    next_at REAL, last_at REAL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, source TEXT NOT NULL, actor TEXT, subject TEXT,
    at TEXT NOT NULL, data TEXT NOT NULL, started INTEGER NOT NULL DEFAULT 0, note TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target TEXT NOT NULL, started_by TEXT NOT NULL, trigger_id INTEGER,
    event_id TEXT, event_type TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, depth INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'waiting', attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, created_at TEXT NOT NULL,
    finished_at TEXT, status INTEGER, error TEXT, ms REAL
);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs (due) WHERE state = 'waiting';
CREATE INDEX IF NOT EXISTS jobs_by_target ON jobs (kind, target, id);
CREATE INDEX IF NOT EXISTS jobs_by_event ON jobs (event_id);
CREATE INDEX IF NOT EXISTS jobs_by_trigger ON jobs (trigger_id) WHERE state IN ('waiting', 'running');
CREATE TABLE IF NOT EXISTS tries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, at TEXT NOT NULL, status INTEGER, error TEXT, answer TEXT NOT NULL,
    ms REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS tries_by_job ON tries (job_id);

CREATE TABLE IF NOT EXISTS webhooks (
    name TEXT PRIMARY KEY, url TEXT NOT NULL, events TEXT NOT NULL, sealed TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incoming (
    name TEXT PRIMARY KEY, kind TEXT NOT NULL, sealed TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}', function TEXT,
    enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS received (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, key TEXT, type TEXT NOT NULL, at TEXT NOT NULL, headers TEXT NOT NULL,
    body BLOB NOT NULL, refused TEXT, repeats INTEGER NOT NULL DEFAULT 0, UNIQUE (source, key)
);
CREATE INDEX IF NOT EXISTS received_by_source ON received (source, id);
"""

#: Columns that came after a table was first made.
ADDED_COLUMNS = {
    "functions": {
        "packages": "TEXT NOT NULL DEFAULT '{}'",
        "lock": "TEXT NOT NULL DEFAULT '{}'",
        "roles": "TEXT NOT NULL DEFAULT '[]'",
        "admin": "INTEGER NOT NULL DEFAULT 0",
        "sql": "INTEGER NOT NULL DEFAULT 0",
    },
    "runs": {"started_by": "TEXT NOT NULL DEFAULT 'call'", "job_id": "INTEGER"},
    "webhooks": {
        "headers": "TEXT NOT NULL DEFAULT ''",
        "old_sealed": "TEXT",
        "old_until": "REAL",
        "failing_since": "REAL",
        "failures": "INTEGER NOT NULL DEFAULT 0",
        "off_reason": "TEXT",
    },
    "jobs": {"received_id": "INTEGER", "again_of": "INTEGER", "by_hand": "INTEGER NOT NULL DEFAULT 0"},
}

#: On the columns above, so made after them.
LATER_INDEXES = """
CREATE INDEX IF NOT EXISTS jobs_by_received ON jobs (received_id) WHERE received_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_again ON jobs (again_of) WHERE again_of IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_of_trigger ON jobs (trigger_id, id) WHERE trigger_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS runs_by_job ON runs (job_id) WHERE job_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs (kind, target, due) WHERE state = 'waiting';
"""

#: What is deployed now is the latest of a function's versions. Takes a ``WHERE`` for one function.
KEEP_CURRENT = """
INSERT OR IGNORE INTO versions (function, version, source, code, packages, lock, at)
SELECT name, version, source, code, packages, lock, deployed_at FROM functions
"""


def columns_of(db: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def prepare(db: sqlite3.Connection) -> None:
    db.executescript(TABLES)
    for table, columns in ADDED_COLUMNS.items():
        there = columns_of(db, table)
        for column, kind in columns.items():
            if column not in there:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    db.executescript(LATER_INDEXES)
    db.execute(KEEP_CURRENT)
