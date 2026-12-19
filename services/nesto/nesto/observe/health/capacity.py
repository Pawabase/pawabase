"""What a deployment is using, for whoever hosts it.

A host that runs many deployments needs to know, per deployment, how much memory the process
holds, how big each environment's database has grown and how many bytes its objects take, to
bill by usage, enforce a plan or decide where the next deployment fits. This reports those, on
demand: nothing here runs in the background.
"""

from __future__ import annotations

import os
import resource
import sys
import time
from pathlib import Path
from typing import Any

from nesto.container import Nesto
from nesto.observe import feeds, registry
from nesto.observe.health.advisor import count_rows

STARTED = time.time()
#: Most files counted per environment's local storage before saying "at least".
FILE_LIMIT = 50_000


def process_memory_bytes() -> int | None:
    """The resident memory of this process: ``VmRSS`` on Linux, the peak elsewhere."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ValueError, OSError):
        return None
    return peak if sys.platform == "darwin" else peak * 1024


def directory_bytes(path: Path, limit: int = FILE_LIMIT) -> tuple[int, bool]:
    """Bytes under *path*, and whether the count stopped at *limit* files."""
    total = files = 0
    for current, _dirs, names in os.walk(path):
        for name in names:
            files += 1
            if files > limit:
                return total, True
            try:
                total += (Path(current) / name).stat().st_size
            except OSError:
                continue
    return total, False


async def environment_usage(n: Nesto, env: str) -> dict[str, Any]:
    """One environment's keys, buckets and tables (from the services that hold them), and its database's size (tablo)."""
    if n.data is not None:
        sized = await n.data.sql(env, "SELECT pg_database_size(current_database())", [], write=False)
    else:
        sized = await feeds.ask(n, "tablo", "/internal/v1/sql", env=env, method="POST", json={"env": env, "sql": "SELECT pg_database_size(current_database())", "params": [], "write": False})
    rows = sized.get("rows") or [[None]]
    size = rows[0][0] if isinstance(rows[0], list) else next(iter(rows[0].values()), None)
    stored = await feeds.ask(n, "binx", "/internal/v1/storage/usage", env=env, missing={"driver": None, "bytes": None, "truncated": False})
    return {
        "name": env,
        "api_keys": await count_rows(n, "kessi", f"/platform/v1/envs/{env}/keys", env),
        "buckets": await count_rows(n, "binx", f"/platform/v1/envs/{env}/buckets", env),
        "resources": await count_rows(n, "tablo", f"/platform/v1/envs/{env}/resources", env),
        "database": {"dialect": "postgres", "bytes": size},
        "storage": {
            "driver": stored.get("driver"),
            "bytes": stored.get("bytes"),
            "truncated": bool(stored.get("truncated")),
        },
    }


async def report(n: Nesto) -> dict[str, Any]:
    """The deployment's footprint: the process, then each environment."""
    environments = []
    for env in await registry.environments(n):
        try:
            environments.append(await environment_usage(n, env))
        except Exception as exc:  # one environment's database being down must not hide the others
            environments.append({"name": env, "error": f"{type(exc).__name__}: {exc}"})
    return {
        "process": {
            "memory_bytes": process_memory_bytes(),
            "uptime_seconds": int(time.time() - STARTED),
            "pid": os.getpid(),
        },
        "limits": {
            "max_environments": None,
            "max_upload_bytes": None,
        },
        "environments": environments,
    }
