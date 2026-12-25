"""What each run leaves behind, its history and its count against the month, written for many runs at a time.

On its own, a run added one to a counter every other run was also waiting to change, and saved its history before its caller got an answer.
Here both are held for a moment (``run_record_delay``) and written together: one insert and one addition for all the runs of that moment.
A process that is killed loses the history of that moment; one that is stopped writes it first.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import TYPE_CHECKING, Any

from flowrun.flows.models import FlowRun
from flowrun.platform import limits

if TYPE_CHECKING:
    from flowrun.container import Flowrun

logger = logging.getLogger("pawabase.execution")
#: Runs held at most: past this the run that adds one waits for the write, so a busy moment cannot fill the memory.
MOST = 200


class RunLedger:
    def __init__(self, platform: Flowrun, delay: float) -> None:
        self.platform = platform
        self.delay = delay
        self._runs: list[dict[str, Any]] = []
        self._counts: Counter[tuple[str, str, str]] = Counter()
        self._task: asyncio.Task[None] | None = None

    async def count(self, state: Any, limit: str) -> None:
        """Count one against a monthly *limit*; refuse once the allowance is used up."""
        key = (state.project_id, limits.MONTHLY[limit], limits.period())
        await limits.refuse_if_used_up(state, limit, waiting=self._counts[key])
        self._counts[key] += 1
        await self._written()

    async def record(self, **run: Any) -> None:
        self._runs.append(run)
        await self._written()

    async def _written(self) -> None:
        if not self.delay or len(self._runs) >= MOST:
            await self.flush()
        elif self._task is None or self._task.done():
            self._task = asyncio.create_task(self._soon())

    async def _soon(self) -> None:
        # until nothing is left: what is added while a write is under way would otherwise wait for the next run
        while self._runs or self._counts:
            await asyncio.sleep(self.delay)
            await self.flush()

    async def flush(self) -> None:
        runs, self._runs = self._runs, []
        counts, self._counts = self._counts, Counter()
        if runs:
            try:
                await self.platform.in_db(lambda: FlowRun.bulk_create([FlowRun(**run) for run in runs]))
            except Exception:  # noqa: BLE001 - one row the database refuses must not cost the others
                await self._one_by_one(runs)
        for key, amount in counts.items():
            if not amount:
                continue
            try:
                await self.platform.in_db(lambda key=key, amount=amount: limits.add(*key, amount))
            except Exception as exc:  # noqa: BLE001 - the database is away: count them next time
                logger.warning("%d flow runs were not counted yet: %s", amount, exc)
                self._counts[key] += amount

    async def _one_by_one(self, runs: list[dict[str, Any]]) -> None:
        for run in runs:
            try:
                await self.platform.in_db(lambda run=run: FlowRun.create(**run))
            except Exception as exc:  # noqa: BLE001
                logger.warning("the history of run %s was not saved: %s", run["id"], exc)
