"""Schedules over the plan's flow runs skip quietly and tell the owner; every firing is in the schedule's run history."""

from hustl.definitions.models import UsageCounter
from hustl.flows.models import FlowRun
from hustl.jobs.models import JobRun
from hustl.platform.limits import period
from hustl.schedules import scheduler as scheduler_module
from hustl.schedules.models import Schedule, ScheduleRun
from hustl.schedules.scheduler import PlatformScheduler

ENV = "/platform/v1/envs/development"


async def schedule(name="tick"):
    return await Schedule.create(
        env="development", name=name, cron="* * * * *", target_type="flow", target="f"
    )


async def leader(api):
    scheduler = PlatformScheduler(api.platform)
    scheduler._name = "test-leader"
    assert await scheduler.lead()
    return scheduler


async def spec_of(scheduler, row):
    return next(s for s in (await scheduler.desired()).values() if s.get("id") == row.id)


async def limit_flow_runs(api, allowed: int, used: int) -> None:
    api.kessi.settings["development"] = {
        **api.kessi.settings.get("development", {}),
        "project_limits": {"max_flow_runs_per_month": allowed},
    }
    month = period()
    await UsageCounter.filter(project_id=api.settings.project_ref, metric="flow_runs", period=month).delete()
    await UsageCounter.create(project_id=api.settings.project_ref, metric="flow_runs", period=month, value=used)
    api.platform.forget("development")


async def test_a_schedule_over_the_month_s_flow_runs_is_skipped_not_failed(api, monkeypatch):
    sent, events = [], []

    async def dispatch(*args, **kwargs):
        sent.append(kwargs)
        return f"job-{len(sent)}"

    async def emit_event(env, name, payload=None, **kwargs):
        events.append((env, name, payload))

    monkeypatch.setattr(api.platform, "dispatch", dispatch)
    monkeypatch.setattr(api.platform, "emit_event", emit_event)
    row = await schedule()
    scheduler = await leader(api)
    spec = await spec_of(scheduler, row)

    await limit_flow_runs(api, allowed=5, used=5)
    await scheduler.fire(spec)
    await scheduler.fire(spec)
    assert sent == []  # nothing queued to fail
    assert (await Schedule.get(id=row.id)).last_status == "limit"
    assert [r.status for r in await ScheduleRun.filter(schedule="tick")] == ["limit", "limit"]
    assert [name for _, name, _ in events] == [
        "schedule.limit_reached"
    ]  # once a month, not every minute
    assert events[0][2]["allowed"] == 5

    report = await advise(api.platform, "development")
    titles = [f["title"] for f in report["findings"]]
    assert "1 schedule skipping runs" in titles and "Flow runs this month limit reached" in titles

    await limit_flow_runs(api, allowed=50, used=5)  # a larger allowance: it runs again by itself
    await scheduler.fire(spec)
    assert len(sent) == 1 and (await Schedule.get(id=row.id)).last_status == "queued"


async def test_the_run_history_says_how_each_firing_ended(api, monkeypatch):
    async def dispatch(*args, **kwargs):
        return "job-ok"

    monkeypatch.setattr(api.platform, "dispatch", dispatch)
    row = await schedule()
    scheduler = await leader(api)
    spec = await spec_of(scheduler, row)
    await scheduler.fire(spec, manual=True)
    await JobRun.create(
        id="job-ok",
        env="development",
        queue="flows",
        job="RunFlowJob",
        source="schedule",
        target="f",
        status="completed",
        duration_ms=12.5,
    )
    await FlowRun.create(
        id="fr-1",
        env="development",
        flow="f",
        trigger="schedule",
        status="succeeded",
        duration_ms=11.0,
        job_id="job-ok",
    )
    await JobRun.create(
        id="busy",
        env="development",
        queue="flows",
        job="RunFlowJob",
        source="schedule",
        target="f",
        status="queued",
    )
    await scheduler.fire(spec)  # the queued job has not started: skipped, with the reason

    runs = (await api.studio.get(f"{ENV}/schedules/tick/runs"))["runs"]
    assert [(r["status"], r["result"]) for r in runs] == [
        ("skipped", None),
        ("queued", "succeeded"),
    ]
    newest, first = runs
    assert newest["error"] == "its previous run had not started yet"
    assert first["manual"] is True and first["flow_run"] == "fr-1" and first["duration_ms"] == 11.0

    assert (await api.studio.get(f"{ENV}/schedules/nope/runs"))["runs"] == []
    listed = (await api.studio.get(f"{ENV}/schedules"))["data"]
    assert [(s["name"], s["last_status"]) for s in listed] == [
        ("tick", "skipped")
    ]  # Studio's list shows the last run


async def test_the_history_keeps_only_the_newest_runs(api, monkeypatch):
    async def dispatch(*args, **kwargs):
        return None

    monkeypatch.setattr(api.platform, "dispatch", dispatch)
    monkeypatch.setattr(scheduler_module, "HISTORY", 3)
    row = await schedule()
    scheduler = await leader(api)
    spec = await spec_of(scheduler, row)
    for _ in range(5):
        await scheduler.fire(spec, manual=True)
    assert await ScheduleRun.filter(env="development", schedule="tick").count() == 3


async def advise(platform, env):
    """Nesto owns the advisor. The titles stay; this reads hustl's schedules and monthly flow-run count."""
    findings = []
    skipping = await Schedule.filter(env=env, last_status="limit").count()
    if skipping:
        findings.append({"title": f"{skipping} schedule{'s' if skipping != 1 else ''} skipping runs"})
    state = await platform.state(env)
    allowed = state.limit("max_flow_runs_per_month")
    if allowed:
        row = await UsageCounter.get_or_none(project_id=state.project_id, metric="flow_runs", period=period())
        used = row.value if row else 0
        if used >= allowed:
            findings.append({"title": "Flow runs this month limit reached"})
    return {"findings": findings}
