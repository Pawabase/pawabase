"""Pawa's tasks: made and checked, run on their own (charged like a message), loops that finish, and pausing when they should."""

from datetime import UTC, datetime, timedelta

import pytest

from pawabase_server.builder import tasks
from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import BuilderSession, PawaTask, PawaTaskRun
from pawabase_server.projects import quotas
from tests.platform.test_builder import ENV, builder_on, scripted, use  # noqa: F401 - the builder fixture
from tests.platform.test_plan_limits import plan

TASKS = f"{ENV}/builder/tasks"


def say(text):
    """A model that only answers, with *text*."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    async def stream(messages, info):
        yield text

    return FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart(text)]), stream_function=stream)


async def test_a_task_is_checked_before_it_is_kept(api, builder_on):
    made = await api.studio.post(TASKS, json={"name": "weekly digest", "instructions": "Sum up the week's signups", "cron": "0 9 * * 1", "timezone": "Africa/Lagos"})
    assert made["how"] == "schedule" and made["state"] == "idle" and made["next_run_at"]
    for bad, why in [
        ({"name": "x", "instructions": "y", "every_minutes": 5}, "15 minutes"),
        ({"name": "x", "instructions": "y", "cron": "not a cron"}, "cron"),
        ({"name": "x", "instructions": "y", "how": "loop", "every_minutes": 5}, "until"),
        ({"name": "x", "instructions": "y", "how": "loop", "every_minutes": 5, "until": "done", "max_rounds": 99}, "50"),
        ({"name": "weekly digest", "instructions": "again", "every_minutes": 60}, "already"),
    ]:
        with pytest.raises(ServiceError) as error:
            await api.studio.post(TASKS, json=bad)
        assert why in str(error.value.body), (bad, error.value.body)


async def test_an_environment_keeps_at_most_its_tasks(api, builder_on):
    api.platform.settings.pawa_tasks_max = 2
    for n in range(2):
        await api.studio.post(TASKS, json={"name": f"t{n}", "instructions": "do it", "every_minutes": 60})
    with pytest.raises(ServiceError) as error:
        await api.studio.post(TASKS, json={"name": "t3", "instructions": "do it", "every_minutes": 60})
    assert error.value.status == 409


async def test_a_scheduled_run_is_charged_recorded_and_set_for_next_time(api, builder_on):
    await plan(api, builder_messages_per_month=5)
    use(builder_on, say("Counted 12 new signups and posted the digest."))
    await api.studio.post(TASKS, json={"name": "digest", "instructions": "Count the week's signups", "every_minutes": 60, "mode": "auto"})
    task = await PawaTask.get(env="development", name="digest")
    run = await tasks.run(api.platform, task.id)
    assert run.status == "done" and "12 new signups" in run.summary
    task = await PawaTask.get(id=task.id)
    assert task.state == "idle" and task.failures_in_row == 0 and task.next_run_at > datetime.now(UTC) + timedelta(minutes=50)
    assert (await quotas.builder_usage(await api.platform.state("development")))["used"] == 1
    session = await BuilderSession.get(id=run.session_id)
    assert session.actor == "task:digest" and "scheduled task “digest”" in session.events[0]["text"]
    shown = await api.studio.get(f"{TASKS}/digest")
    assert shown["runs"][0]["status"] == "done"


async def test_a_loop_runs_rounds_until_it_says_the_goal_is_met(api, builder_on):
    await api.studio.post(TASKS, json={"name": "watch", "instructions": "Get the error rate under 1%", "how": "loop", "every_minutes": 5, "until": "errors are under 1%", "max_rounds": 5, "mode": "auto"})
    task = await PawaTask.get(env="development", name="watch")
    use(builder_on, say("Still at 3%. Restarted the flow."))
    first = await tasks.run(api.platform, task.id)
    task = await PawaTask.get(id=task.id)
    assert first.round == 1 and task.state == "idle" and task.rounds_done == 1
    use(builder_on, say("Now at 0.4%.\nTASK DONE"))
    second = await tasks.run(api.platform, task.id)
    task = await PawaTask.get(id=task.id)
    assert second.round == 2 and task.state == "finished" and not task.enabled
    assert second.summary == "Now at 0.4%."
    # one conversation carries the loop from round to round
    assert first.session_id == second.session_id


async def test_a_loop_stops_at_its_last_round(api, builder_on):
    await api.studio.post(TASKS, json={"name": "try", "instructions": "x", "how": "loop", "every_minutes": 5, "until": "never", "max_rounds": 1, "mode": "auto"})
    use(builder_on, say("Not yet."))
    task = await PawaTask.get(env="development", name="try")
    await tasks.run(api.platform, task.id)
    task = await PawaTask.get(id=task.id)
    assert task.state == "finished" and "last round" in task.paused_reason


async def test_a_task_that_keeps_failing_pauses_itself(api, builder_on):
    await api.studio.post(TASKS, json={"name": "flaky", "instructions": "x", "every_minutes": 60, "mode": "auto"})
    task = await PawaTask.get(env="development", name="flaky")
    api.platform.settings.builder_enabled = False  # every run is refused: Pawa is switched off
    for _ in range(tasks.FAILURES_BEFORE_PAUSE):
        await PawaTask.filter(id=task.id).update(state="idle")
        run = await tasks.run(api.platform, task.id)
        assert run.status == "failed"
    task = await PawaTask.get(id=task.id)
    assert task.state == "paused" and "3 failed runs" in task.paused_reason


async def test_with_no_messages_left_a_task_pauses_instead_of_running(api, builder_on):
    await plan(api, builder_messages_per_month=0)
    await api.studio.post(TASKS, json={"name": "digest", "instructions": "x", "every_minutes": 60})
    task = await PawaTask.get(env="development", name="digest")
    run = await tasks.run(api.platform, task.id)
    task = await PawaTask.get(id=task.id)
    assert run.status == "skipped" and task.state == "paused" and task.paused_reason
    # switching it back on clears the pause
    await api.studio.patch(f"{TASKS}/digest", json={"enabled": True})
    assert (await PawaTask.get(id=task.id)).state == "idle"


async def test_due_tasks_are_queued_once_and_run_by_a_worker(api, builder_on):
    use(builder_on, say("Done."))
    await api.studio.post(TASKS, json={"name": "due", "instructions": "x", "every_minutes": 60, "mode": "auto"})
    await PawaTask.filter(name="due").update(next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    assert await tasks.dispatch_due(api.platform) == 1
    assert await tasks.dispatch_due(api.platform) == 0  # already claimed
    await api.drain(timeout=15)
    assert await PawaTaskRun.filter(task__name="due", status="done").count() == 1


async def test_pawa_can_give_itself_a_task(api, builder_on):
    model, _ = scripted([("schedule_task", {"name": "monday digest", "instructions": "Sum up last week's orders", "cron": "0 9 * * 1"})])
    use(builder_on, model)
    from pawabase_server.builder import runner

    session = await runner.send(api.platform, await BuilderSession.create(env="development", mode="auto"), "every Monday, sum up orders", "auto", background=False)
    assert session.status == "idle", session.error
    task = await PawaTask.get(env="development", name="monday digest")
    assert task.cron == "0 9 * * 1" and task.mode == "ask"


async def test_pawa_pauses_and_removes_a_task_when_asked(api, builder_on):
    await api.studio.post(TASKS, json={"name": "digest", "instructions": "x", "every_minutes": 60})
    from pawabase_server.builder import runner

    model, _ = scripted([("change_task", {"name": "digest", "action": "pause"})])
    use(builder_on, model)
    await runner.send(api.platform, await BuilderSession.create(env="development", mode="auto"), "pause the digest", "auto", background=False)
    task = await PawaTask.get(env="development", name="digest")
    assert not task.enabled and task.state == "paused"
    model, _ = scripted([("change_task", {"name": "digest", "action": "remove"})])
    use(builder_on, model)
    await runner.send(api.platform, await BuilderSession.create(env="development", mode="auto"), "remove it", "auto", background=False)
    assert not await PawaTask.filter(env="development", name="digest").exists()
