"""What runs without anyone waiting for it: functions started by events, by the clock or by another function, and webhooks.

An event is written down together with the work it starts before Redis is told it was read, so stopping the service at any moment loses nothing: work
that was running is done again. A function may therefore see the same event twice, and gets the event's id to notice it by.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import random
import socket
import time
from datetime import datetime
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx
from croniter import croniter
from gatekit.events import consume
from gatekit.outbound import OutboundRefused, post

if TYPE_CHECKING:
    from functions.service import Functions

logger = logging.getLogger("functions")

#: Seconds before each further try. A webhook's receiver may be down for an afternoon; a function that fails five times has a mistake in it.
RETRIES = {"function": (10, 60, 300, 1800), "webhook": (10, 60, 300, 1800, 7200, 21600, 43200)}
WEBHOOKS_AT_ONCE = 10
WEBHOOK_SECONDS = 15
MAX_DEPTH = 5
#: A schedule missed while the service was stopped still runs when it is no later than this.
LATE = 3600
#: Counted elsewhere, and there would be no end of them here.
IGNORED = {"metric.incremented", "audit.recorded"}


def next_time(trigger: dict[str, Any], after: float) -> float:
    if trigger.get("every"):
        return after + trigger["every"]
    return croniter(trigger["cron"], datetime.fromtimestamp(after, ZoneInfo(trigger["timezone"]))).get_next(float)


def signature(secret: str, body: bytes, at: int) -> str:
    """``Pawabase-Signature``: ``t=<seconds>,v1=<HMAC-SHA256 of "t.body">``."""
    return f"t={at},v1={hmac.new(secret.encode(), f'{at}.'.encode() + body, hashlib.sha256).hexdigest()}"


class Worker:
    def __init__(self, f: Functions) -> None:
        self.f = f
        #: Half the places, so work nobody waits for never keeps people waiting.
        self.places = {"function": max(1, f.settings.places() // 2), "webhook": WEBHOOKS_AT_ONCE}
        self.busy: dict[str, set[asyncio.Task[None]]] = {"function": set(), "webhook": set()}
        self.wake = asyncio.Event()
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        if again := await self.f.store.recover():
            logger.info("%s pieces of work were cut short when the service stopped; doing them again", again)
        self.tasks.append(asyncio.create_task(self._loop()))
        if self.f.redis is not None:
            self.tasks.append(asyncio.create_task(consume(self.f.redis, "functions", socket.gethostname(), self.handle, parallel=16)))

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        running = [task for tasks in self.busy.values() for task in tasks]
        if running:
            await asyncio.wait(running, timeout=5)  # what is not done by then is done again at the next start
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    # ── events ──

    async def handle(self, event: dict[str, Any]) -> None:
        """Queue what *event* starts."""
        type_, data = str(event.get("type") or ""), event.get("data")
        if type_ in IGNORED or (isinstance(data, dict) and data.get("resource") and data.get("events") is False):
            return
        triggers, webhooks = await self.f.store.listeners()
        (depth, function), note = self.f.calls.behind(event), None
        event = {**event, "actor": event.get("actor") or (f"function:{function}" if function else None)}
        told = {key: event.get(key) for key in ("id", "type", "time", "actor", "subject", "data")}
        shared = {"event_id": event["id"], "event_type": type_, "body": told, "depth": depth}
        matching = [t for t in triggers if fnmatchcase(type_, t["event"])]
        if matching and depth > MAX_DEPTH:
            note, matching = f"Stopped: functions set each other off {MAX_DEPTH} times in a row.", []
        work = [{"kind": "function", "target": t["function"], "started_by": type_, "trigger_id": t["id"], **shared} for t in matching]
        work += [{"kind": "webhook", "target": w["name"], "started_by": type_, **shared} for w in webhooks if any(fnmatchcase(type_, wanted) for wanted in w["events"])]
        if await self.f.store.took(event, work, note) and work:
            self.wake.set()

    # ── the queue ──

    async def _loop(self) -> None:
        while True:
            try:
                await self.step()
                due = await self.f.store.next_due()
                wait = 30.0 if due is None else min(30.0, max(0.0, due - time.time()))
                if wait == 0.0:  # something is due that there is no place for: a place that comes free says so
                    wait = 30.0 if any(len(self.busy[kind]) >= self.places[kind] for kind in self.places) else 0.05
            except Exception:
                logger.exception("the queue stumbled; going on")
                wait = 1.0
            try:
                await asyncio.wait_for(self.wake.wait(), wait)
            except TimeoutError:
                pass
            self.wake.clear()

    async def step(self) -> None:
        """Queue the schedules whose time has come, then start as much queued work as there is room for."""
        for trigger in await self.f.store.due_schedules():
            late = time.time() - trigger["next_at"]
            job = {"kind": "function", "target": trigger["function"], "started_by": "schedule", "trigger_id": trigger["id"], "body": trigger["data"]}
            await self.f.store.fire(trigger, job if late <= LATE else None, next_time(trigger, time.time()))
        for kind, work in (("function", self._function), ("webhook", self._webhook)):
            for job in await self.f.store.take(kind, self.places[kind] - len(self.busy[kind])):
                task = asyncio.create_task(self._do(job, work))
                self.busy[kind].add(task)
                task.add_done_callback(lambda done, kind=kind: (self.busy[kind].discard(done), self.wake.set()))

    async def drain(self) -> None:
        """Everything that is due now, to the end. For tests."""
        await self.step()
        while any(self.busy.values()):
            await asyncio.gather(*(task for tasks in self.busy.values() for task in tasks))
            await self.step()

    async def _do(self, job: dict[str, Any], work: Any) -> None:
        started = time.perf_counter()
        try:
            status, error, again = await work(job)
        except Exception as exc:
            logger.exception("%s %s failed", job["kind"], job["target"])
            status, error, again = None, f"{type(exc).__name__}: {exc}", True
        ms = (time.perf_counter() - started) * 1000
        waits = RETRIES[job["kind"]]
        if error is None:
            await self.f.store.finish(job["id"], state="done", status=status, error=None, ms=ms)
        elif again and job["attempts"] <= len(waits):
            due = time.time() + waits[job["attempts"] - 1] * random.uniform(1.0, 1.2)
            await self.f.store.finish(job["id"], state="waiting", status=status, error=error, ms=ms, due=due)
        else:
            await self.f.store.finish(job["id"], state="failed", status=status, error=error, ms=ms)

    async def _function(self, job: dict[str, Any]) -> tuple[int | None, str | None, bool]:
        """``(status, error, whether to try again)``."""
        name = job["target"]
        function = await self.f.store.function(name)
        if function is None:
            return None, "The function was deleted.", False
        kind = "event" if job["event_id"] else job["started_by"]
        answer = await self.f.run(
            function, method="POST", headers={"content-type": "application/json"}, body=json.dumps(job["body"]).encode(), depth=job["depth"], patient=True,
            trigger={"kind": kind, "id": job["id"], "attempt": job["attempts"]}, event=job["body"] if job["event_id"] else None,
        )  # fmt: skip
        await self.f.store.record(name, "POST", "/", answer.status, answer.failed, answer.ms, answer.logs, job["started_by"])
        if not answer.failed and answer.status < 400:
            return answer.status, None, False
        said = next((text for level, text in reversed(answer.logs) if level == "error"), None) or answer.body[:500].decode("utf-8", "replace")
        return answer.status, said or f"It answered {answer.status}.", answer.failed or answer.status >= 500

    async def _webhook(self, job: dict[str, Any]) -> tuple[int | None, str | None, bool]:
        webhook = next((w for w in (await self.f.store.listeners())[1] if w["name"] == job["target"]), None)
        if webhook is None:
            return None, "The webhook was turned off or deleted.", False
        event, at = job["body"], int(time.time())
        body = json.dumps({"id": event["id"], "event": event["type"], "data": event["data"], "sent_at": at}, separators=(",", ":")).encode()
        headers = {"content-type": "application/json", "user-agent": "Pawabase", "pawabase-signature": signature(self.f.store.open(webhook["sealed"]), body, at),
                   "pawabase-event": event["type"], "pawabase-delivery": str(job["id"])}  # fmt: skip
        try:
            status, said = await post(self.f.http, webhook["url"], content=body, headers=headers, timeout=WEBHOOK_SECONDS, allow_private=self.f.settings.private_webhooks)
        except OutboundRefused as exc:
            return None, str(exc), False
        except httpx.HTTPError as exc:
            return None, f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__, True
        return status, None if status < 300 else f"It answered {status}. {said[:500]}".strip(), True
