"""Durable delivery: events through the job queue, retries scheduled in the queue, webhooks on a long schedule."""

import asyncio
import time

import pytest

from flowrun.container import ROUTED
from flowrun.events.envelope import PlatformEvent
from flowrun.events.models import EventLog
from flowrun.events.processor import EventProcessor, EventRoutingFailed
from flowrun.hooks import outbound as webhooks
from flowrun.hooks.models import WebhookDelivery, WebhookEndpoint
from flowrun.jobs.base import ATTEMPT_KEY, RECORD_KEY, PawabaseJob
from flowrun.jobs.models import JobRun
from flowrun.jobs.queue import JobQueue
from flowrun.jobs.webhooks import RETRY_SCHEDULE, DeliverWebhookJob

ENV = "/flows/v1/manage"


class Flaky(PawabaseJob):
    """Fails until it has been attempted ``succeed_on`` times."""

    queue = "default"
    tries = 3
    backoff = 30

    async def perform(self):
        if self.attempt < self.params["succeed_on"]:
            raise RuntimeError(f"attempt {self.attempt} failed")
        return {"ok": self.attempt}


def capture_dispatch(api, monkeypatch):
    sent = []

    async def dispatch(job, *, queue=None, delay=0, target="", source="api", **kwargs):
        sent.append({"job": job, "delay": delay, **kwargs})
        return f"queued-{len(sent)}"

    monkeypatch.setattr(api.platform, "dispatch", dispatch)
    return sent


async def run(api, job_class, record_id, **params):
    job = job_class(platform=api.platform, **params)
    job._job_id = record_id
    await job.fire()
    return job


async def test_a_failed_attempt_is_rescheduled_in_the_queue_not_slept_on(api, monkeypatch):
    await JobRun.create(
        id="rec-1", queue="default", job="Flaky", status="queued"
    )
    sent = capture_dispatch(api, monkeypatch)
    started = time.monotonic()
    await run(api, Flaky, "rec-1", succeed_on=3)
    assert time.monotonic() - started < 1  # no 30-second sleep inside the worker
    assert len(sent) == 1
    retry = sent[0]
    assert retry["job"] is Flaky and retry[ATTEMPT_KEY] == 2 and retry[RECORD_KEY] == "rec-1"
    assert 24 <= retry["delay"] <= 36  # 30 s backoff with ±20% jitter
    record = await JobRun.get(id="rec-1")
    assert record.status == "retrying" and "attempt 1 failed" in record.error
    assert record.available_at is not None

    # The second attempt carries the record id: it reports to the same row, and fails into a third.
    job = Flaky(
        platform=api.platform, **{k: v for k, v in retry.items() if k not in ("job", "delay")}
    )
    job._job_id = "queue-id-2"
    await job.fire()
    assert sent[-1][ATTEMPT_KEY] == 3 and 48 <= sent[-1]["delay"] <= 72
    assert (await JobRun.get(id="rec-1")).attempts == 2
    assert not await JobRun.filter(id="queue-id-2").exists()

    # The third succeeds.
    job = Flaky(
        platform=api.platform, **{k: v for k, v in sent[-1].items() if k not in ("job", "delay")}
    )
    job._job_id = "queue-id-3"
    await job.fire()
    record = await JobRun.get(id="rec-1")
    assert record.status == "completed" and record.attempts == 3


async def test_the_last_attempt_settles_as_a_failed_job(api, monkeypatch):
    await JobRun.create(
        id="rec-2", queue="default", job="Flaky", status="queued"
    )
    sent = capture_dispatch(api, monkeypatch)
    await run(api, Flaky, "rec-2", succeed_on=99, **{ATTEMPT_KEY: 3, RECORD_KEY: "rec-2"})
    assert sent == []
    assert (await JobRun.get(id="rec-2")).status == "failed"


async def test_an_interrupted_event_resumes_without_serving_a_consumer_twice(api, monkeypatch):
    await api.studio.post(
        f"{ENV}/subscriptions",
        json={"name": "first", "event": "order.*", "target_type": "flow", "target": "a"},
    )
    await api.studio.post(
        f"{ENV}/subscriptions",
        json={"name": "second", "event": "order.*", "target_type": "flow", "target": "b"},
    )
    calls = []
    real = api.platform.dispatch
    broken = {"b": True}

    async def dispatch(job, **kwargs):
        calls.append(kwargs.get("target"))
        if kwargs.get("target") == "b" and broken["b"]:
            raise ConnectionError("queue unavailable")
        return await real(job, **kwargs)

    monkeypatch.setattr(api.platform, "dispatch", dispatch)
    event = PlatformEvent(name="order.paid", payload={"id": 1})
    processor = EventProcessor(api.platform)
    with pytest.raises(EventRoutingFailed):
        await processor.handle(event, strict=True)
    log = await EventLog.get(event_id=event.id)
    assert log.routed_at is None
    assert [c["status"] for c in log.consumers] == ["queued", "failed"]

    broken["b"] = False
    calls.clear()
    await processor.handle(event, strict=True)
    assert calls == ["b"]  # the first flow was served by the first attempt
    log = await EventLog.get(event_id=event.id)
    assert log.routed_at is not None and [c["status"] for c in log.consumers] == [
        "queued",
        "queued",
    ]

    calls.clear()
    # A duplicate delivery of a routed event does nothing.
    await processor.handle(event, strict=True)
    assert calls == []


async def test_events_are_published_as_durable_jobs(api):
    await api.studio.post(
        f"{ENV}/subscriptions",
        json={"name": "watch", "event": "thing.*", "target_type": "flow", "target": "a"},
    )
    state = await api.platform.state()
    event_id = await api.platform.emit(state, "thing.happened", {"n": 1})
    record = (
        await JobRun.filter(job="ProcessEventJob")
        .order_by("-created_at")
        .first()
    )
    assert record is not None and record.queue == "events" and record.target == "thing.happened"
    await api.drain()
    log = await EventLog.get(event_id=event_id)
    assert log.routed_at is not None


async def test_an_event_nobody_consumes_is_recorded_without_a_job(api):
    state = await api.platform.state()
    before = await JobRun.filter(job="ProcessEventJob").count()
    event_id = await api.platform.emit(state, "nobody.listens", {"n": 1})
    await api.platform.flush_unconsumed()
    assert await JobRun.filter(job="ProcessEventJob").count() == before
    log = await EventLog.get(event_id=event_id)
    assert log.routed_at is not None and log.consumers == []
    # Counters kept for the metrics service are not recorded at all.
    metric_id = await api.platform.emit(state, "metric.incremented", {"name": "x", "value": 1})
    await api.platform.flush_unconsumed()
    assert await EventLog.get_or_none(event_id=metric_id) is None


async def make_endpoint(api, attempts):
    await api.studio.post(
        f"{ENV}/webhooks",
        json={
            "name": "receiver",
            "url": "http://127.0.0.1:9/hook",
            "events": ["order.*"],
            "max_attempts": attempts,
        },
    )
    await api.drain()


async def test_webhook_retries_follow_the_endpoint_and_a_long_schedule(api, monkeypatch):
    await make_endpoint(api, attempts=7)
    sent = capture_dispatch(api, monkeypatch)
    state = await api.platform.state()
    assert (
        await webhooks.queue_deliveries(
            api.platform, state, event_id="ev1", event="order.paid", payload={"id": 1}
        )
        == 1
    )
    # A retried event does not create a second delivery for the same endpoint.
    assert (
        await webhooks.queue_deliveries(
            api.platform, state, event_id="ev1", event="order.paid", payload={"id": 1}
        )
        == 0
    )
    queued = sent[0]
    assert queued["max_attempts"] == 7
    delivery = await WebhookDelivery.get(id=queued["delivery_id"])

    job = DeliverWebhookJob(platform=api.platform, delivery_id=delivery.id, max_attempts=7)
    job._job_id = "w-1"
    await job.fire()  # nothing listens on port 9: the attempt fails
    retry = sent[-1]
    assert retry[ATTEMPT_KEY] == 2 and 8 <= retry["delay"] <= 12
    delivery = await WebhookDelivery.get(id=delivery.id)
    assert (
        delivery.status == "retrying"
        and delivery.next_attempt_at is not None
        and delivery.attempts == 1
    )

    for n, base in enumerate(RETRY_SCHEDULE, start=1):
        assert 0.8 * base <= DeliverWebhookJob(delivery_id="x").retry_delay(n) <= 1.2 * base
    final = DeliverWebhookJob(
        platform=api.platform,
        delivery_id=delivery.id,
        max_attempts=7,
        **{ATTEMPT_KEY: 7, RECORD_KEY: "w-1"},
    )
    final._job_id = "w-7"
    await final.fire()
    delivery = await WebhookDelivery.get(id=delivery.id)
    assert delivery.status == "failed" and delivery.next_attempt_at is None


async def test_failed_deliveries_can_be_redelivered_in_bulk(api):
    await make_endpoint(api, attempts=1)
    endpoint = await WebhookEndpoint.get(name="receiver")
    for n in range(3):
        await WebhookDelivery.create(
            endpoint=endpoint, event_id=f"e{n}", event="order.paid", payload={}, status="failed"
        )
    await WebhookDelivery.create(
        endpoint=endpoint, event_id="ok", event="order.paid", payload={}, status="delivered"
    )
    dry = await api.studio.post(f"{ENV}/webhook-deliveries/redeliver", json={"dry_run": True})
    assert dry == {"matched": 3, "queued": 0, "dry_run": True}
    done = await api.studio.post(
        f"{ENV}/webhook-deliveries/redeliver", json={"endpoint": "receiver"}
    )
    assert done["matched"] == 3 and done["queued"] == 3 and len(done["deliveries"]) == 3


async def test_a_job_held_by_a_worker_that_died_is_taken_again(api):
    """The events queue's crash recovery: a job popped and never acknowledged returns after its visibility timeout."""
    inline = api.app.state.get("inline_worker")
    if inline is not None:
        inline.stop()
        if inline.task is not None:
            await inline.task
    queue = JobQueue()
    await queue.push("events", job="x", params={"job": "x"})
    first = await queue.claim("events", worker="dead", visibility=0.2)
    assert first is not None
    assert await queue.claim("events", worker="other") is None  # held by the (dead) worker
    time.sleep(0.3)
    again = await queue.claim("events", worker="other")
    assert again is not None and again.id == first.id
    await queue.ack(again.id)
    time.sleep(0.3)
    assert await queue.claim("events", worker="other") is None


async def test_an_event_taken_in_twice_at_the_same_moment_is_queued_once(api, monkeypatch):
    from_emitter = PlatformEvent(name="order.placed", payload={"id": "o1"}).to_dict()
    monkeypatch.setattr("flowrun.container.has_consumers", lambda *_: True)
    pushed = []
    push = JobQueue.push

    async def counting(self, *args, **kwargs):
        pushed.append(await push(self, *args, **kwargs))
        return pushed[-1]

    monkeypatch.setattr(JobQueue, "push", counting)
    await asyncio.gather(*(api.platform.intake(from_emitter) for _ in range(5)))
    assert len(pushed) == 1
    assert await JobRun.filter(target="order.placed").count() == 1


async def test_an_emitted_event_is_routed_before_it_is_published_and_the_stream_brings_it_back_only_if_that_failed(api, monkeypatch):
    platform, taken = api.platform, []

    async def intake(event):
        assert event not in platform.events.memory
        taken.append(event["id"])
        if event["type"] == "refused":
            raise RuntimeError("the database is away")

    monkeypatch.setattr(platform, "intake", intake)
    good, bad = await platform.emit_event("order.placed", {"id": "o1"}, request_id="r1"), await platform.emit_event("refused", {})
    published = {event["id"]: event for event in platform.events.memory}
    assert taken == [good, bad]
    assert published[good][ROUTED] is True and published[good]["request_id"] == "r1"
    assert ROUTED not in published[bad]
