"""The capabilities flows call (the old ``ApiRuntime``), backed by the instance's services.

Each method keeps the old one's arguments and answers; what touched another part of the monolith now calls its owner over HTTP through
``hustl.platform.clients.Services``: records and SQL to tablo, files to binx, publishing to pingr, mail and secrets to nesto, AI and agents
to mindr, people to kessi. Operations made through the runtime are trusted: flows are the developer's server-side logic. A flow that must
enforce a caller's rights does so explicitly with ``policy.check`` or ``auth.require``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
from gatekit import note

from hustl.flows.engine import observable
from hustl.flows.runtime import BaseRuntime, NotAvailable
from hustl.hooks.outbound import queue_deliveries
from hustl.jobs.flows import RunFlowJob
from hustl.jobs.mail import SendMailJob
from hustl.platform import limits as quotas
from hustl.platform import outbound
from hustl.platform.errors import FlowError

if TYPE_CHECKING:
    from hustl.container import EnvState as EnvironmentState
    from hustl.container import Hustl as Platform

logger = logging.getLogger("pawabase.flow")
READ_ONLY = ("select", "with", "show", "explain", "values", "table")


def is_read_only(sql: str) -> bool:
    """One statement that reads (tablo refuses writes too, since ``write`` is off)."""
    text = sql.strip().rstrip(";").strip()
    return bool(text) and ";" not in text and text.split(None, 1)[0].lower() in READ_ONLY


class ApiRuntime(BaseRuntime):
    """Runtime for one environment and one caller."""

    def __init__(
        self,
        platform: Platform,
        state: EnvironmentState,
        *,
        auth: Mapping[str, Any] | None = None,
        request_id: str | None = None,
        depth: int = 0,
        branch: str | None = None,
    ) -> None:
        self.platform = platform
        self.services = platform.services
        self.env = state.env_name
        self.branch = branch
        self.state = state
        self.auth = dict(auth or {})
        self.request_id = request_id
        self.depth = depth
        self.logs: list[dict[str, Any]] = []

    @property
    def actor(self) -> str | None:
        user = self.auth.get("user_id")
        return str(user) if user else None

    def _key(self, resource: str) -> str:
        return str((self.state.resources.get(resource) or {}).get("primary_key") or "id")

    # ── resources ────────────────────────────────────────────────────────

    async def resource_list(self, resource, *, filters=None, sort=None, limit=50, offset=0):
        return await self.services.records(self.env, resource, filters=filters or {}, sort=sort, limit=limit, offset=offset)

    async def resource_get(self, resource, record_id):
        return await self.services.record(self.env, resource, self._key(resource), record_id)

    # ── AI ───────────────────────────────────────────────────────────────

    async def ai_chat(self, model, body):
        return await self.services.chat(self.env, model, body)

    async def ai_embed(self, model, texts):
        return await self.services.embed(self.env, model, list(texts))

    async def resource_similar(self, resource, *, text=None, vector=None, field=None, metric=None, limit=10, max_distance=None, filters=None):
        if vector is None and not text:
            raise FlowError("search needs text or a vector", code="bad_config")
        rows = await self.services.search(
            self.env, resource, query=None if vector is not None else str(text), vector=vector, field=field, metric=metric,
            limit=max(1, min(int(limit), 200)), max_distance=max_distance, filter=dict(filters or {}) or None,
        )
        return {"data": rows, "count": len(rows)}

    async def _announce(self, resource, change, record):
        definition = self.state.resources.get(resource) or {}
        if record is None or not (definition.get("events", True) or definition.get("realtime")):
            return
        await self.platform.emit_event(
            self.env,
            f"{resource}.{change}",
            {"resource": resource, "change": change, "record": record, "events": bool(definition.get("events", True)), "realtime": bool(definition.get("realtime"))},
            actor=self.actor,
        )

    async def resource_create(self, resource, data):
        record = await self.services.create_record(self.env, resource, dict(data))
        await self._announce(resource, "created", record)
        return record

    async def resource_update(self, resource, record_id, data):
        record = await self.services.update_record(self.env, resource, record_id, dict(data))
        await self._announce(resource, "updated", record)
        return record

    async def resource_increment(self, resource, record_id, amounts):
        """Add to number fields atomically: tablo does the addition in one statement, then tells the rest of the platform."""
        found = await self.services.transaction(
            self.env, [{"op": "increment", "resource": resource, "id": record_id, "data": dict(amounts)}], actor=self.actor
        ) if record_id is not None else [None]
        record = found[0]
        await self._announce(resource, "updated", record)
        return record

    async def resource_delete(self, resource, record_id):
        gone = await self.services.delete_record(self.env, resource, record_id)
        if gone:
            await self._announce(resource, "deleted", {self._key(resource): record_id})
        return gone

    async def db_query(self, sql, params=None):
        if not is_read_only(sql):
            raise FlowError(
                "db.query only runs single read-only statements; use resource blocks or a transaction to write",
                status=400,
                code="write_refused",
            )
        return await self.services.sql(self.env, sql, list(params or []), timeout=self.platform.settings.query_timeout)

    async def db_transaction(self, operations):
        return await self.services.transaction(self.env, [dict(op) for op in operations], actor=self.actor)

    # ── cache ────────────────────────────────────────────────────────────

    async def cache_get(self, key):
        return await self.platform.cache_get(self.state, f"user:{key}")

    async def cache_set(self, key, value, ttl=None, tags=None):
        await self.platform.cache_set(self.state, f"user:{key}", value, ttl=ttl, tags=tags)

    async def cache_delete(self, key):
        return await self.platform.cache_delete(self.state, f"user:{key}")

    async def cache_invalidate(self, tags):
        return await self.platform.cache_invalidate(self.state, list(tags))

    # ── events, jobs, realtime ───────────────────────────────────────────

    async def emit(self, name, payload):
        return await self.platform.emit(self.state, name, payload, actor=self.actor, request_id=self.request_id)

    async def dispatch_flow(self, flow, input, *, delay=0, queue=None):
        if flow not in self.state.flows:
            raise FlowError(f"no flow {flow!r}", code="unknown_flow")
        await quotas.check_count(self.state, "max_queued_jobs")
        return await self.platform.dispatch(
            RunFlowJob, env=self.env, queue=queue, delay=delay, target=flow, flow=flow, input=input, trigger="job",
            auth=self.auth, request_id=self.request_id,
        )

    async def call_flow(self, flow, input):
        """Run a named flow inline, preserving the caller's execution context."""
        if self.depth >= 8:
            raise FlowError("flow calls are nested too deeply", code="too_deep")
        if flow not in self.state.flows:
            raise FlowError(f"no flow {flow!r}", code="unknown_flow")
        from hustl.flows.execution import (
            run_flow,  # cycle: execution builds this runtime
        )

        child = await run_flow(
            self.platform, self.state, flow, input, trigger="flow", auth=self.auth, credential={"is_service": True, "role": "service"},
            request_id=self.request_id, depth=self.depth + 1,
        )
        return child.result()

    # ── agents and knowledge (mindr) ─────────────────────────────────────

    async def agent_run(self, agent, input, *, thread=None, wait=True, as_user=False):
        """Run an agent. A flow is trusted server code, so the agent's tools are too, unless the flow asks to act as its user."""
        run = await self.services.run_agent(self.env, agent, {
            "input": str(input), "thread": thread, "wait": wait, "background": not wait, "source": "flow",
            "as_user": as_user, "auth": self.auth if as_user else None,
        })
        return {
            "run_id": run.get("run_id") or run.get("id"),
            "thread_id": run.get("thread_id"),
            "status": run.get("status"),
            "output": run.get("output"),
            "error": run.get("error"),
            "pending": [item.get("name") if isinstance(item, dict) else item for item in run.get("pending") or []],
            "cost": run.get("cost"),
        }

    async def knowledge_search(self, base, query, *, limit=5):
        return await self.services.search_knowledge(self.env, base, str(query), limit)

    async def knowledge_add(self, base, text, *, title="", source_ref="", owner_id=""):
        document = await self.services.add_knowledge(
            self.env, base, {"text": str(text), "title": title, "source_ref": source_ref, "owner_id": owner_id, "created_by": "flow"}
        )
        return {"document_id": document.get("document_id") or document.get("id"), "status": document.get("status")}

    async def publish(self, channel, event, payload):
        return await self.platform.publish(self.state, channel, event, payload)

    # ── storage (binx) and mail (nesto) ──────────────────────────────────

    async def storage_put(self, bucket, key, content, content_type=""):
        return await self.services.put_object(self.env, bucket, key, content, content_type)

    async def storage_read(self, bucket, key, limit=1_048_576):
        return await self.services.get_object(self.env, bucket, key, limit)

    async def storage_signed_url(self, bucket, key, method="GET", expires_in=300):
        return await self.services.sign_object(self.env, bucket, key, method, expires_in)

    async def storage_delete(self, bucket, key):
        return await self.services.delete_object(self.env, bucket, key)

    async def send_mail(self, to, subject, *, text=None, html=None, template=None, data=None):
        job_id = await self.platform.dispatch(
            SendMailJob, env=self.env, target=",".join(to), to=list(to), subject=subject, text=text, html=html, template=template,
            data=dict(data or {}),
        )
        return {"queued": True, "job_id": job_id}

    # ── outbound ─────────────────────────────────────────────────────────

    async def http_request(self, method, url, *, headers=None, json=None, params=None, timeout=30.0, retries=0):
        try:
            return await outbound.request_with_retries(
                self.platform.outbound, method, url, headers=headers, json_body=json, params=params, timeout=timeout, retries=retries,
                allow_hosts=[h.strip() for h in self.platform.settings.outbound_allow_hosts.split(",") if h.strip()],
            )
        except httpx.TransportError as exc:
            # No answer at all (a timeout, a refused or dropped connection). The block's `failed` way out is for this too,
            # so a flow can say what to do when the other side is not there; status 0 marks it.
            return {"status": 0, "body": {"error": type(exc).__name__, "message": str(exc) or type(exc).__name__}, "headers": {}}

    async def webhook_send(self, event, payload):
        return await queue_deliveries(self.platform, self.state, event_id=f"manual-{int(time.time() * 1000)}", event=event, payload=payload)

    # ── platform ─────────────────────────────────────────────────────────

    async def secret(self, name):
        return await self.state.secret(name)

    async def identity_user(self, user_id):
        return await self.services.user(self.env, user_id)

    async def check_policy(self, ref, context):
        decision = await self.state.engine.check(ref, context)
        return decision.allowed

    async def log(self, level, message, data=None):
        entry = observable(
            data
            if isinstance(data, dict) and data.get("message") == message
            else {"timestamp": datetime.now(UTC).isoformat(), "level": level, "message": message, "data": data, "request_id": self.request_id}
        )
        self.logs.append(entry)
        note("logs", entry, append=True)
        logger.log(
            {"debug": logging.DEBUG, "warning": logging.WARNING, "error": logging.ERROR}.get(str(level).lower(), logging.INFO),
            message,
            extra={"pawabase": entry},
        )

    async def metric(self, name, value=1.0, tags=None):
        """Counted by nesto, which keeps the metrics: sent as a ``metric.incremented`` event."""
        await self.platform.events.emit(self.env, "metric.incremented", {"name": name, "value": value, "tags": dict(tags or {})})


__all__ = ["ApiRuntime", "NotAvailable"]
