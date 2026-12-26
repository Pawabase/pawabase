"""``/internal/v1``: a look at how things are for control (the overview, alarms and advice), and a copy for a backup."""

from __future__ import annotations

import json
from datetime import datetime

from sillo import HttpContext, Router

from functions.common.clock import hours_ago, written
from functions.container import managing
from functions.internal.summary import summary as summary_of
from functions.store import backup


def moment(text: str | None) -> str:
    """An ISO time as the store writes them; an hour ago when there is none."""
    return written(datetime.fromisoformat(text)) if text else hours_ago(1)


def register(r: Router) -> None:
    async def summary(ctx: HttpContext):
        f, query = managing(ctx), ctx.query_params
        since = query.get("since")
        return await summary_of(f, moment(since), moment(query.get("start") or since), max(60, int(query.get("step") or 3600)))

    async def copy(ctx: HttpContext):
        """What a backup of the project keeps of this service (functions/copy.py)."""
        f = managing(ctx)
        if ctx.method == "GET":
            return await backup.save(f.db)
        await backup.load(f.db, json.loads(await ctx.body))
        f.forget()
        f.worker.wake()
        return {"ok": True}

    r.route("/summary", methods=["GET"], handler=summary, exclude_from_schema=True)
    r.route("/copy", methods=["GET", "PUT"], handler=copy, exclude_from_schema=True)
