"""The capabilities flows call, backed by Sillo.

:class:`ApiRuntime` is the API's implementation of
:class:`pawabase_server.flows.Runtime`. Each method lands on a platform service:
Resource stores for data, ``sillo.cache`` for caching, ``sillo.events`` for
events, ``sillo.work`` for jobs, the realtime hub for realtime, ``sillo.storage`` for
files, ``sillo.mail`` for email, and the environment's secrets.

Operations made through the runtime are trusted: flows are the
developer's server-side logic. A flow that must enforce a caller's rights does
so explicitly with ``policy.check`` or ``auth.require``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sillo.storage import chunks, collect

from pawabase_server.data.console import fetch_read_only
from pawabase_server.data.inspect import is_read_only
from pawabase_server.data.isolation import developer_source
from pawabase_server.data.resources import after_write
from pawabase_server.data.store import Filter
from pawabase_server.environments.state import EnvironmentState
from pawabase_server.flows import BaseRuntime, FlowError, NotAvailable
from pawabase_server.flows.engine import observable
from pawabase_server.platform import Platform
from pawabase_server.projects import quotas

logger = logging.getLogger("pawabase.flow")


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
        self.branch = branch
        self.state = state
        self.auth = dict(auth or {})
        self.request_id = request_id
        self.depth = depth
        self.logs: list[dict[str, Any]] = []

    # ── resources ────────────────────────────────────────────────────────

    async def resource_list(self, resource, *, filters=None, sort=None, limit=50, offset=0):
        from pawabase_server.data.store import parse_sort

        store = await self.state.store(resource)
        parsed = [Filter(column, "eq", value) for column, value in (filters or {}).items()]
        rows, total = await store.list(
            filters=parsed, sort=parse_sort(sort, store.spec), limit=limit, offset=offset
        )
        return {"data": rows, "total": total, "limit": limit, "offset": offset}

    async def resource_get(self, resource, record_id):
        return await (await self.state.store(resource)).get(record_id)

    # ── AI ───────────────────────────────────────────────────────────────

    async def ai_chat(self, model, body):
        from pawabase_server.ai.gateway import GatewayError
        from pawabase_server.ai.providers import ProviderError

        try:
            return await self.platform.ai.chat(
                self.state.env_name,
                model,
                body,
                actor=str(self.auth.get("user_id") or "flow"),
                source="flow",
            )
        except (GatewayError, ProviderError) as error:
            raise FlowError(error.message, code="ai_error", status=error.status) from error

    async def ai_embed(self, model, texts):
        from pawabase_server.ai.gateway import GatewayError
        from pawabase_server.ai.providers import ProviderError

        try:
            vectors, usage = await self.platform.ai.embed(
                self.state.env_name,
                model,
                list(texts),
                actor=str(self.auth.get("user_id") or "flow"),
                source="flow",
            )
        except (GatewayError, ProviderError) as error:
            raise FlowError(error.message, code="ai_error", status=error.status) from error
        return {"vectors": vectors, "usage": usage}

    async def resource_similar(
        self,
        resource,
        *,
        text=None,
        vector=None,
        field=None,
        metric=None,
        limit=10,
        max_distance=None,
        filters=None,
    ):
        from pawabase_server.ai import embedding
        from pawabase_server.data.sql import SqlError
        from pawabase_server.data.vectors import check_field

        store = await self.state.store(resource)
        try:
            column = check_field(store.spec, field)
            if vector is None:
                config = column.get("embed")
                if not config:
                    raise FlowError(
                        f"{column['name']} has no embed model; send a vector", code="bad_config"
                    )
                if not text:
                    raise FlowError("search needs text or a vector", code="bad_config")
                (vector,) = (await self.ai_embed(config["model"], [str(text)]))["vectors"]
            parsed = [Filter(c, "eq", v) for c, v in (filters or {}).items()]
            rows, _ = await store.list(
                filters=parsed,
                limit=max(1, min(int(limit), 200)),
                count=False,
                near={
                    "field": column["name"],
                    "vector": vector,
                    "metric": metric,
                    "max_distance": max_distance,
                },
            )
        except SqlError as error:
            raise FlowError(str(error), code="bad_config") from error
        embedding.strip(rows, store.spec)
        return {"data": rows, "count": len(rows)}

    async def resource_create(self, resource, data):
        from pawabase_server.data.resources import after_write

        await quotas.check_database(self.state)
        store = await self.state.store(resource)
        record = await store.create(dict(data))
        await after_write(
            self.platform,
            self.state,
            resource,
            "created",
            record,
            actor=self.auth.get("user_id"),
            request_id=self.request_id,
        )
        return record

    async def resource_update(self, resource, record_id, data):
        from pawabase_server.data.resources import after_write

        store = await self.state.store(resource)
        record = await store.update(record_id, dict(data))
        if record is not None:
            await after_write(
                self.platform,
                self.state,
                resource,
                "updated",
                record,
                actor=self.auth.get("user_id"),
                request_id=self.request_id,
            )
        return record

    async def resource_increment(self, resource, record_id, amounts):
        """Add to number fields atomically (``store.increment``), then tell the rest of the platform, as an update does."""
        store = await self.state.store(resource)
        record = await store.increment(record_id, dict(amounts))
        if record is not None:
            await after_write(
                self.platform,
                self.state,
                resource,
                "updated",
                record,
                actor=self.auth.get("user_id"),
                request_id=self.request_id,
            )
        return record

    async def resource_delete(self, resource, record_id):
        from pawabase_server.data.resources import after_write

        store = await self.state.store(resource)
        existing = await store.get(record_id)
        deleted = await store.delete(record_id)
        if deleted and existing is not None:
            await after_write(
                self.platform,
                self.state,
                resource,
                "deleted",
                existing,
                actor=self.auth.get("user_id"),
                request_id=self.request_id,
            )
        return deleted

    async def db_query(self, sql, params=None):
        if not is_read_only(sql):
            raise FlowError(
                "db.query only runs single read-only statements; use resource blocks or a transaction to write",
                status=400,
                code="write_refused",
            )
        source = await developer_source(self.platform, self.state)
        return await asyncio.wait_for(
            self._read_query(source, sql, params), timeout=self.platform.settings.query_timeout
        )

    async def _read_query(self, source, sql, params):
        return await fetch_read_only(source, sql, list(params or []))

    async def db(self):
        """A SQL session on the environment's database (see :class:`pawabase_server.data.session.DbSession`)."""
        from pawabase_server.data.session import DbSession

        return DbSession(await developer_source(self.platform, self.state), self.state.specs)

    def transaction(self):
        """``async with runtime.transaction() as db``: one atomic unit of SQL."""
        from pawabase_server.data.session import Transaction

        return Transaction(self.state, self.platform)

    async def db_transaction(self, operations):
        from pawabase_server.data.resources import after_write

        if any(operation.get("op") == "create" for operation in operations):
            await quotas.check_database(self.state)
        source = await self.state.source()
        results = []
        effects = []
        async with source.transaction() as client:
            for operation in operations:
                op = operation.get("op")
                store = await self.state.store(operation["resource"])
                if op == "create":
                    record = await store.create(operation.get("data") or {}, client=client)
                    effects.append((operation["resource"], "created", record))
                elif op == "update":
                    record = await store.update(
                        operation["id"], operation.get("data") or {}, client=client
                    )
                    if record is None:
                        raise FlowError(
                            f"{operation['resource']} {operation['id']} not found",
                            status=404,
                            code="not_found",
                        )
                    effects.append((operation["resource"], "updated", record))
                elif op == "delete":
                    record = await store.delete(operation["id"], client=client)
                else:
                    raise FlowError(f"unknown transaction operation {op!r}", code="bad_config")
                results.append(record)
        for resource, change, record in effects:  # only once committed
            await after_write(
                self.platform,
                self.state,
                resource,
                change,
                record,
                actor=self.auth.get("user_id"),
                request_id=self.request_id,
            )
        return results

    # ── cache ────────────────────────────────────────────────────────────

    async def cache_get(self, key):
        return await self.platform.cache_get(self.state, f"user:{key}")

    async def cache_set(self, key, value, ttl=None, tags=None):
        await self.platform.cache_set(self.state, f"user:{key}", value, ttl=ttl, tags=tags)

    async def cache_delete(self, key):
        return await self.platform.cache.delete(self.platform.cache_key(self.state, f"user:{key}"))

    async def cache_invalidate(self, tags):
        return await self.platform.cache_invalidate(self.state, list(tags))

    # ── events, jobs, realtime ───────────────────────────────────────────

    async def emit(self, name, payload):
        return await self.platform.emit(
            self.state, name, payload, actor=self.auth.get("user_id"), request_id=self.request_id
        )

    async def dispatch_flow(self, flow, input, *, delay=0, queue=None):
        from pawabase_server.automation.jobs.flows import RunFlowJob

        if flow not in self.state.flows:
            raise FlowError(f"no flow {flow!r}", code="unknown_flow")
        await quotas.check_count(self.state, "max_queued_jobs")
        return await self.platform.dispatch(
            RunFlowJob,
            env=self.state.env_name,
            queue=queue,
            delay=delay,
            target=flow,
            flow=flow,
            input=input,
            trigger="job",
            auth=self.auth,
            request_id=self.request_id,
        )

    async def call_flow(self, flow, input):
        """Run a named flow inline, preserving the caller's execution context."""
        if self.depth >= 8:
            raise FlowError("flow calls are nested too deeply", code="too_deep")
        if flow not in self.state.flows:
            raise FlowError(f"no flow {flow!r}", code="unknown_flow")
        from pawabase_server.flows.execution import run_flow

        child = await run_flow(
            self.platform,
            self.state,
            flow,
            input,
            trigger="flow",
            auth=self.auth,
            credential={"is_service": True, "role": "service"},
            request_id=self.request_id,
            depth=self.depth + 1,
        )
        return child.result()

    # ── agents and knowledge ─────────────────────────────────────────────

    async def agent_run(self, agent, input, *, thread=None, wait=True, as_user=False):
        """Run an agent. A flow is trusted server code, so the agent's tools are too, unless the flow asks to act as its user."""
        from pawabase_server.ai.agents import engine
        from pawabase_server.ai.agents.tools import Caller

        credential = {
            "is_service": not as_user,
            "role": "user" if as_user else "service",
            "scopes": [],
        }
        try:
            run = await engine.start(
                self.platform,
                self.state,
                await engine.agent_named(self.state, agent),
                str(input),
                caller=Caller(auth=dict(self.auth), credential=credential),
                thread=thread,
                source="flow",
                background=not wait,
            )
        except engine.AgentError as error:
            raise FlowError(error.message, code="agent_error", status=error.status) from error
        return {
            "run_id": run.id,
            "thread_id": run.thread_id,
            "status": run.status,
            "output": run.output,
            "error": run.error,
            "pending": [item.get("name") for item in run.pending or []],
            "cost": run.cost,
        }

    async def knowledge_search(self, base, query, *, limit=5):
        from pawabase_server.ai.agents import knowledge

        try:
            found = await knowledge.find(self.state, base)
            return await knowledge.search(
                self.platform, self.state.env_name, found, str(query), limit=limit
            )
        except knowledge.KnowledgeError as error:
            raise FlowError(error.message, code="knowledge_error", status=error.status) from error

    async def knowledge_add(self, base, text, *, title="", source_ref="", owner_id=""):
        from pawabase_server.ai.agents import knowledge

        try:
            document = await knowledge.add_document(
                self.platform,
                self.state.env_name,
                await knowledge.find(self.state, base),
                text=str(text),
                title=title,
                source_ref=source_ref,
                owner_id=owner_id,
                created_by="flow",
            )
        except knowledge.KnowledgeError as error:
            raise FlowError(error.message, code="knowledge_error", status=error.status) from error
        return {"document_id": document.id, "status": document.status}

    async def publish(self, channel, event, payload):
        return await self.platform.publish(self.state, channel, event, payload)

    # ── storage and mail ─────────────────────────────────────────────────

    def _bucket(self, bucket):
        return self.platform.storage.bucket(
            self.state, bucket, credential={"is_service": True, "role": "service", "scopes": []}
        )

    async def storage_put(self, bucket, key, content, content_type=""):
        stored = await self._bucket(bucket).put(
            key, chunks(content), content_type=content_type, signed=True
        )
        return {
            "bucket": bucket,
            "key": stored.key,
            "size": stored.size,
            "content_type": stored.content_type,
            "url": self.platform.storage.object_url(self.state, bucket, stored.key),
        }

    async def storage_read(self, bucket, key, limit=1_048_576):
        return await collect(self._bucket(bucket).get(key, signed=True), limit=limit)

    async def storage_signed_url(self, bucket, key, method="GET", expires_in=300):
        return self.platform.storage.signed_url(
            self.state,
            bucket,
            key,
            method=method,
            expires_in=expires_in,
            credential={"is_service": True, "role": "service", "scopes": []},
        )

    async def storage_delete(self, bucket, key):
        return await self._bucket(bucket).delete(key, signed=True)

    async def send_mail(self, to, subject, *, text=None, html=None, template=None, data=None):
        from pawabase_server.automation.jobs.mail import SendMailJob

        job_id = await self.platform.dispatch(
            SendMailJob,
            env=self.state.env_name,
            target=",".join(to),
            to=list(to),
            subject=subject,
            text=text,
            html=html,
            template=template,
            data=dict(data or {}),
        )
        return {"queued": True, "job_id": job_id}

    # ── outbound ─────────────────────────────────────────────────────────

    async def http_request(
        self, method, url, *, headers=None, json=None, params=None, timeout=30.0, retries=0
    ):
        import httpx

        from pawabase_server.infra.outbound import request_with_retries

        try:
            return await request_with_retries(
                self.platform.outbound,
                method,
                url,
                headers=headers,
                json_body=json,
                params=params,
                timeout=timeout,
                retries=retries,
                allow_hosts=[
                    h.strip()
                    for h in self.platform.settings.outbound_allow_hosts.split(",")
                    if h.strip()
                ],
            )
        except httpx.TransportError as exc:
            # No answer at all (a timeout, a refused or dropped connection). The block's `failed` way out is for this too,
            # so a flow can say what to do when the other side is not there; status 0 marks it.
            return {
                "status": 0,
                "body": {"error": type(exc).__name__, "message": str(exc) or type(exc).__name__},
                "headers": {},
            }

    async def webhook_send(self, event, payload):
        from pawabase_server.automation.webhooks import queue_deliveries

        return await queue_deliveries(
            self.platform,
            self.state,
            event_id=f"manual-{int(time.time() * 1000)}",
            event=event,
            payload=payload,
        )

    # ── platform ─────────────────────────────────────────────────────────

    async def secret(self, name):
        return self.state.secret_values.get(name)

    async def identity_user(self, user_id):
        from pawabase_server.identity.accounts import get_user, user_view

        user = await get_user(self.state.env_name, user_id)
        return None if user is None else await user_view(user, admin=True)

    async def check_policy(self, ref, context):
        decision = await self.state.engine.check(ref, context)
        return decision.allowed

    async def log(self, level, message, data=None):
        from pawabase_server.core.telemetry import note

        entry = observable(
            data
            if isinstance(data, dict) and data.get("message") == message
            else {
                "timestamp": datetime.now(UTC).isoformat(),
                "level": level,
                "message": message,
                "data": data,
                "request_id": self.request_id,
            }
        )
        self.logs.append(entry)
        note("logs", entry, append=True)
        logger.log(
            {
                "debug": logging.DEBUG,
                "warning": logging.WARNING,
                "error": logging.ERROR,
            }.get(str(level).lower(), logging.INFO),
            message,
            extra={"pawabase": entry},
        )

    async def metric(self, name, value=1.0, tags=None):
        from pawabase_server.observability.metrics import increment

        await increment(self.state.env_name, name, value, tags or {})


__all__ = ["ApiRuntime", "NotAvailable", "json"]
