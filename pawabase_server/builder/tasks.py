"""Pawa's tasks: instructions Pawa carries out on its own, on a schedule or as a watched loop.

A scheduled task runs at its time (a cron line, or every so many minutes) and starts a fresh conversation each time. A loop runs
round after round in one conversation, every so many minutes, until Pawa says its goal is met (it ends its reply with
``TASK DONE``) or the most rounds allowed have run.

Every run is a conversation like one a person has, so it can use everything Pawa can (rows, SQL, flows, the project's apps) and
it is watched the same way: each run is recorded with how it ended and a line on what it did, and the conversation keeps the
rest. A run counts as one Pawa message against the project's allowance; with none left the task pauses until there are. In
``ask`` mode a change to the project's definitions waits for a person's yes in the run's conversation (a loop pauses until then).
A task that fails three times in a row pauses itself.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sillo.work.scheduler import CronTrigger

from pawabase_server.builder import runner
from pawabase_server.db.models import BuilderSession, PawaTask, PawaTaskRun
from pawabase_server.projects import quotas

logger = logging.getLogger("pawabase.builder.tasks")

#: The shortest gap between a scheduled task's runs, and between a loop's rounds.
MIN_SCHEDULE_MINUTES = 15
MIN_LOOP_MINUTES = 5
#: The most rounds a loop may run.
MAX_ROUNDS = 50
#: Failed runs in a row after which a task pauses itself.
FAILURES_BEFORE_PAUSE = 3
#: A run still marked queued or running after this long was lost (the worker stopped): it is counted as failed.
LOST_AFTER = timedelta(minutes=30)
DONE_MARK = "TASK DONE"


class TaskError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def now() -> datetime:
    return datetime.now(UTC)


def check(body: dict[str, Any]) -> dict[str, Any]:
    """A task's settings, cleaned and checked. Raises :class:`TaskError` (422) with what to fix."""
    name = str(body.get("name") or "").strip()
    instructions = str(body.get("instructions") or "").strip()
    how = body.get("how") or "schedule"
    if not name or len(name) > 80:
        raise TaskError(422, "Give the task a name of up to 80 characters.")
    if not instructions:
        raise TaskError(422, "Say what the task should do.")
    if how not in ("schedule", "loop"):
        raise TaskError(422, "how is schedule or loop.")
    mode = body.get("mode") or "ask"
    if mode not in ("ask", "auto"):
        raise TaskError(422, "mode is ask or auto.")
    cron = (body.get("cron") or "").strip() or None
    every = body.get("every_minutes")
    every = int(every) if every not in (None, "") else None
    out: dict[str, Any] = {"name": name, "instructions": instructions, "how": how, "mode": mode, "cron": None,
                           "timezone": (body.get("timezone") or "").strip() or None, "every_minutes": None, "until": None,
                           "max_rounds": 10, "enabled": bool(body.get("enabled", True))}
    if how == "schedule":
        if bool(cron) == bool(every):
            raise TaskError(422, "A scheduled task needs exactly one of cron or every_minutes.")
        if cron:
            try:
                CronTrigger(cron, timezone=out["timezone"])
            except Exception as error:  # noqa: BLE001 - the cron library's own message says what is wrong
                raise TaskError(422, f"cron: {error}") from error
            out["cron"] = cron
        else:
            if every < MIN_SCHEDULE_MINUTES:
                raise TaskError(422, f"A scheduled task runs at most every {MIN_SCHEDULE_MINUTES} minutes.")
            out["every_minutes"] = every
    else:
        until = str(body.get("until") or "").strip()
        if not until:
            raise TaskError(422, "Say when the loop is finished (until).")
        if not every or every < MIN_LOOP_MINUTES:
            raise TaskError(422, f"A loop's rounds are at least {MIN_LOOP_MINUTES} minutes apart.")
        rounds = int(body.get("max_rounds") or 10)
        if not 1 <= rounds <= MAX_ROUNDS:
            raise TaskError(422, f"A loop runs between 1 and {MAX_ROUNDS} rounds.")
        out.update(every_minutes=every, until=until, max_rounds=rounds)
    return out


def next_time(task: PawaTask, after: datetime | None = None) -> datetime:
    after = after or now()
    if task.cron:
        return datetime.fromtimestamp(CronTrigger(task.cron, timezone=task.timezone).next_fire(after.timestamp()), UTC)
    return after + timedelta(minutes=task.every_minutes or MIN_SCHEDULE_MINUTES)


async def create(platform: Any, env: str, body: dict[str, Any], actor: str = "") -> PawaTask:
    data = check(body)
    if await PawaTask.filter(env=env).count() >= platform.settings.pawa_tasks_max:
        raise TaskError(409, f"This environment already has {platform.settings.pawa_tasks_max} tasks, the most it may keep. Remove one first.")
    if await PawaTask.filter(env=env, name=data["name"]).exists():
        raise TaskError(409, f"There is already a task named {data['name']!r}.")
    task = PawaTask(env=env, actor=actor, **data)
    # A loop starts at once; a schedule at its first time.
    task.next_run_at = now() if task.how == "loop" else next_time(task)
    await task.save()
    return task


async def update(task: PawaTask, body: dict[str, Any]) -> PawaTask:
    data = check({**view(task), **body})
    for key, value in data.items():
        setattr(task, key, value)
    if task.enabled and task.state in ("paused", "finished"):
        # Switched back on: start again from now, and forget the failures that paused it.
        task.state, task.paused_reason, task.failures_in_row = "idle", "", 0
        if task.how == "loop" and body.get("restart"):
            task.rounds_done = 0
    if not task.enabled and task.state == "idle":
        task.state, task.paused_reason = "paused", "Switched off."
    task.next_run_at = now() if task.how == "loop" else next_time(task)
    await task.save()
    return task


def view(task: PawaTask) -> dict[str, Any]:
    return {
        "id": task.id, "name": task.name, "instructions": task.instructions, "how": task.how, "cron": task.cron,
        "timezone": task.timezone, "every_minutes": task.every_minutes, "until": task.until, "max_rounds": task.max_rounds,
        "rounds_done": task.rounds_done, "mode": task.mode, "enabled": task.enabled, "state": task.state,
        "paused_reason": task.paused_reason, "next_run_at": task.next_run_at, "last_run_at": task.last_run_at,
        "failures_in_row": task.failures_in_row, "actor": task.actor, "created_at": task.created_at,
    }


def view_run(run: PawaTaskRun) -> dict[str, Any]:
    return {"id": run.id, "round": run.round, "status": run.status, "summary": run.summary, "error": run.error,
            "session_id": run.session_id, "started_at": run.started_at, "finished_at": run.finished_at}


# ── running ───────────────────────────────────────────────────────────────


async def dispatch_due(platform: Any) -> int:
    """Queue every task whose time has come. Claiming flips the task to ``queued`` first, so a task is never queued twice."""
    from pawabase_server.automation.jobs.agents import RunPawaTaskJob

    lost = now() - LOST_AFTER
    for stuck in await PawaTask.filter(state__in=("queued", "running"), updated_at__lt=lost):
        await _settle(stuck, failed=True, reason="The run was lost (the worker stopped).")
    queued = 0
    for task in await PawaTask.filter(enabled=True, state="idle", next_run_at__lte=now()):
        if not await PawaTask.filter(id=task.id, state="idle").update(state="queued"):
            continue
        await platform.dispatch(RunPawaTaskJob, env=task.env, target=task.name, source="pawa", task=task.id)
        queued += 1
    return queued


def prompt(task: PawaTask, round_number: int) -> str:
    if task.how == "loop":
        return (
            f"This is round {round_number} of at most {task.max_rounds} of the task “{task.name}”, which runs on its own: "
            f"no one is watching right now.\n\nThe goal:\n{task.instructions}\n\nIt is finished when: {task.until}\n\n"
            "Check where things stand, do the next step, then reply with a short summary of what you found and did. "
            f"If the goal is met, end your reply with a line that says exactly: {DONE_MARK}"
        )
    return (
        f"This is the scheduled task “{task.name}”, which runs on its own: no one is watching right now.\n\n"
        f"Do this:\n{task.instructions}\n\nWhen it is done, reply with a short summary of what you did."
    )


def _reply(session: BuilderSession) -> str:
    for event in reversed(session.events or []):
        if event.get("type") == "assistant":
            return str(event.get("text") or "")
    return ""


async def _settle(task: PawaTask, *, failed: bool, reason: str = "", finished: bool = False, waiting: bool = False) -> None:
    task.last_run_at = now()
    if failed:
        task.failures_in_row += 1
        if task.failures_in_row >= FAILURES_BEFORE_PAUSE:
            task.state, task.paused_reason = "paused", f"Paused after {task.failures_in_row} failed runs in a row. {reason}".strip()
        else:
            task.state = "idle"
    else:
        task.failures_in_row = 0
        task.state = "idle"
    if finished:
        task.state, task.enabled = "finished", False
    if waiting and task.how == "loop":
        task.state, task.paused_reason = "paused", "Waiting for your yes in its conversation. Switch it back on after."
    if task.state == "idle":
        task.next_run_at = next_time(task)
    await task.save()


async def run(platform: Any, task_id: str) -> PawaTaskRun | None:
    """One run of a task (from its job): charge it, hand it to Pawa, and record how it went."""
    task = await PawaTask.get_or_none(id=task_id)
    if task is None or not task.enabled:
        return None
    task.state = "running"
    await task.save(update_fields=["state", "updated_at"])
    round_number = task.rounds_done + 1 if task.how == "loop" else 1
    record = await PawaTaskRun.create(task=task, env=task.env, round=round_number, started_at=now())
    state = await platform.state(task.env)
    try:
        counted = await quotas.use_builder_message(state)
    except (quotas.BuilderNotIncluded, quotas.QuotaExceeded) as error:
        record.status, record.error, record.finished_at = "skipped", error.message, now()
        await record.save()
        task.state, task.paused_reason, task.last_run_at = "paused", f"{error.message} It starts again once it is switched back on.", now()
        await task.save()
        return record
    # A loop carries its conversation from round to round; a scheduled task starts a fresh one each time.
    session = None
    if task.how == "loop":
        previous = await PawaTaskRun.filter(task=task, session_id__not_isnull=True).order_by("-id").first()
        if previous:
            session = await BuilderSession.get_or_none(id=previous.session_id)
            if session and session.status != "idle":
                session = None
    if session is None:
        session = await BuilderSession.create(env=task.env, mode=task.mode, actor=f"task:{task.name}", title=f"Task: {task.name}")
    session.charged = counted
    await session.save(update_fields=["charged", "updated_at"])
    record.session_id = session.id
    await record.save(update_fields=["session_id", "updated_at"])
    try:
        session = await runner.send(platform, session, prompt(task, round_number), task.mode, background=False)
    except runner.BuilderError as error:
        await quotas.return_builder_message(state, counted)
        record.status, record.error, record.finished_at = "failed", error.message, now()
        await record.save()
        await _settle(task, failed=True, reason=error.message)
        return record
    reply = _reply(session)
    record.summary = reply.replace(DONE_MARK, "").strip()[:2000]
    record.finished_at = now()
    if session.status == "failed":
        record.status, record.error = "failed", (session.error or "The run failed.")[:2000]
        await record.save()
        await _settle(task, failed=True, reason=record.error)
        return record
    waiting = session.status == "waiting"
    record.status = "waiting" if waiting else "done"
    await record.save()
    finished = False
    if task.how == "loop":
        task.rounds_done = round_number
        finished = DONE_MARK in reply or round_number >= task.max_rounds
        if finished and DONE_MARK not in reply:
            task.paused_reason = f"Stopped after its last round ({task.max_rounds}) without saying the goal was met."
    await _settle(task, failed=False, finished=finished, waiting=waiting)
    return record
