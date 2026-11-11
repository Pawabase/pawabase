"""Live queries: a client subscribes to a query, not a channel, and is sent the query's result again whenever it changes.

A live query is the same read as ``GET /<resource>``: the same filters, sort, search, page and select, the same ``list`` policy (its SQL
part and its per-row part), the same API-key scope and the same field presentation. So a live query never shows a caller anything the REST
API would not.

It is re-run when its resource changes. Changes reach every realtime instance as ``resource:<name>`` messages (the resource's *Broadcast
changes* switch, ``realtime: true``), so a resource must have that switch on to be queried live; each instance re-runs only the live queries
its own connections hold. Writes that arrive close together are gathered (``live_query_debounce``) into one re-run, and a client is sent a
result only when it differs from the last one it was sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pawabase_server.ai import embedding
from pawabase_server.compiler.resources import DEFAULT_POLICY, operation_settings
from pawabase_server.data.presentation import present_record
from pawabase_server.data.sql import SqlError
from pawabase_server.data.store import MAX_PAGE_SIZE, Filter, parse_filters, parse_sort
from pawabase_server.realtime.connection import Connection

logger = logging.getLogger("pawabase.realtime.live")

MAX_ID = 64
DEFAULT_LIMIT = 20


class QueryError(Exception):
    """A live query that cannot be opened as asked (unknown field, bad limit, resource not live). Sent back as ``bad_request``."""


@dataclass
class LiveQuery:
    """One open live query: who holds it, what it asks, and the fingerprint of the last result they were sent."""

    id: str
    connection: Connection
    resource: str
    params: dict[str, str]
    digest: str | None = None
    dirty: bool = False
    task: asyncio.Task | None = field(default=None, repr=False)

    @property
    def key(self) -> tuple[str, str]:
        return (self.connection.id, self.id)


def query_params(query: Mapping[str, Any] | None) -> dict[str, str]:
    """The REST query string a live query stands for. ``{"filter": {"status": "eq.paid"}, "sort": "-created_at", "limit": 20}`` becomes
    ``{"filter[status]": "eq.paid", "sort": "-created_at", "limit": "20"}``; ``filter[status]`` keys are taken as they are."""
    params: dict[str, str] = {}
    for key, value in (query or {}).items():
        if value is None:
            continue
        if key == "filter":
            if not isinstance(value, Mapping):
                raise QueryError("filter must be an object of field: value")
            for column, condition in value.items():
                params[f"filter[{column}]"] = str(condition)
        elif key in ("sort", "select", "q", "limit", "offset") or (
            key.startswith("filter[") and key.endswith("]")
        ):
            params[key] = str(value)
        else:
            raise QueryError(
                f"unknown query option {key!r} (filter, sort, select, q, limit, offset)"
            )
    return params


def _number(params: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = params.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise QueryError(f"{name} must be a whole number") from exc
    if not low <= value <= high:
        raise QueryError(f"{name} must be between {low} and {high}")
    return value


def fingerprint(result: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()


def _allows_read(credential: Mapping[str, Any]) -> bool:
    scopes = credential.get("scopes") or []
    return not scopes or any(s in scopes for s in ("resource:read", "resource:*", "*"))


class LiveQueries:
    """Every live query this instance holds, by connection."""

    def __init__(
        self,
        platform: Any,
        *,
        max_per_connection: int = 25,
        debounce: float = 0.1,
        stats: Any = None,
    ) -> None:
        self.platform = platform
        self.stats = stats
        self.max_per_connection = max_per_connection
        self.debounce = debounce
        self.queries: dict[tuple[str, str], LiveQuery] = {}
        self.updates = 0

    # ── opening and closing ──────────────────────────────────────────────

    async def open(
        self, connection: Connection, query_id: str, resource: str, query: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """Open (or replace) the live query *query_id* on *connection* and return its first result.

        Raises :class:`QueryError` for a query that can't be run as asked and :class:`PermissionError` when the caller may not read it.
        """
        if not isinstance(query_id, str) or not query_id or len(query_id) > MAX_ID:
            raise QueryError(f"a live query needs an id of at most {MAX_ID} characters")
        if not isinstance(resource, str) or not resource:
            raise QueryError("a live query needs a resource")
        held = [
            q
            for q in self.queries.values()
            if q.connection.id == connection.id and q.id != query_id
        ]
        if len(held) >= self.max_per_connection:
            raise PermissionError(
                f"a connection may hold at most {self.max_per_connection} live queries"
            )
        live = LiveQuery(query_id, connection, resource, query_params(query))
        result = await self.evaluate(live)
        self.close(connection, query_id)
        live.digest = fingerprint(result)
        self.queries[live.key] = live
        return result

    def close(self, connection: Connection, query_id: str) -> bool:
        live = self.queries.pop((connection.id, query_id), None)
        if live is None:
            return False
        if live.task is not None and not live.task.done():
            live.task.cancel()
        return True

    def drop(self, connection: Connection) -> int:
        """Close every live query of a connection that went away."""
        mine = [q.id for q in self.queries.values() if q.connection.id == connection.id]
        for query_id in mine:
            self.close(connection, query_id)
        return len(mine)

    def held(self, connection: Connection) -> list[dict[str, Any]]:
        return [
            {"id": q.id, "resource": q.resource}
            for q in self.queries.values()
            if q.connection.id == connection.id
        ]

    # ── reacting to changes ──────────────────────────────────────────────

    def changed(self, env: str, resource: str) -> int:
        """*resource* in *env* changed: schedule a re-run of every live query on it. Returns how many were scheduled."""
        scheduled = 0
        for live in list(self.queries.values()):
            if live.connection.env == env and live.resource == resource:
                self.schedule(live)
                scheduled += 1
        return scheduled

    def refresh(self, connection: Connection) -> None:
        """Re-run a connection's live queries now (its caller changed: a new token, or the old one ran out)."""
        for live in [q for q in self.queries.values() if q.connection.id == connection.id]:
            self.schedule(live)

    def schedule(self, live: LiveQuery) -> None:
        if live.task is not None and not live.task.done():
            live.dirty = True  # the running re-run will go round once more
            return
        live.task = asyncio.create_task(
            self._rerun(live), name=f"live-query:{live.connection.id}:{live.id}"
        )

    async def _rerun(self, live: LiveQuery) -> None:
        try:
            while True:
                live.dirty = False
                await asyncio.sleep(self.debounce)
                if self.queries.get(live.key) is not live:
                    return
                try:
                    result = await self.evaluate(live)
                except (PermissionError, QueryError, SqlError) as exc:
                    self.queries.pop(live.key, None)
                    with contextlib.suppress(Exception):
                        await live.connection.peer.send(
                            {"type": "query_closed", "id": live.id, "reason": str(exc)}
                        )
                    return
                digest = fingerprint(result)
                if digest != live.digest:
                    live.digest = digest
                    self.updates += 1
                    if self.stats is not None:
                        self.stats.bump("live_query_updates", env=live.connection.env)
                    with contextlib.suppress(Exception):
                        await self._count(live.connection.env)
                    await live.connection.peer.send(
                        {"type": "query_result", "id": live.id, **result}
                    )
                if not live.dirty:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("live query %s on %s failed", live.id, live.resource)

    async def _count(self, env: str) -> None:
        """An update a client is sent counts as a realtime message on the plan, like any other."""
        usage = getattr(self.platform, "usage", None)
        if usage is not None:
            await usage.consume(await self.platform.state(env), "max_realtime_messages_per_month")

    # ── the read itself ──────────────────────────────────────────────────

    async def evaluate(self, live: LiveQuery) -> dict[str, Any]:
        """The query's result as its caller may see it: ``{"data": [...], "total": n | None}``. Mirrors ``GET /<resource>``."""
        connection, params = live.connection, live.params
        state = await self.platform.state(connection.env)
        resource = state.resources.get(live.resource)
        if resource is None:
            raise QueryError(f"there is no resource {live.resource!r}")
        if not resource.realtime:
            raise QueryError(
                f"{live.resource} does not broadcast its changes; turn on Broadcast changes (realtime) to query it live"
            )
        credential = dict(connection.credential)
        service = bool(credential.get("is_service"))
        settings = operation_settings(resource, "list")
        if not settings and not service:
            raise PermissionError(f"{live.resource} has no list operation")
        if not service and not _allows_read(credential):
            raise PermissionError("This API key lacks the 'resource:read' scope")
        spec = state.specs[resource.name]
        context = {
            "auth": dict(connection.auth),
            "credential": credential,
            "request": {},
            "env": connection.env,
            "settings": state.settings,
            "record": None,
            "input": None,
        }
        policy = (settings or {}).get("policy") or DEFAULT_POLICY
        plan = state.engine.plan(policy, context)
        if not plan.allowed:
            raise PermissionError(f"policy {plan.policy!r} refused")
        try:
            filters = parse_filters(params, spec)
            sort = params.get("sort")
            if not service:
                hidden = {name for name, f in spec.field_map.items() if f.get("write_only")}
                used = {f.column for f in filters} | {
                    p.strip().lstrip("-+") for p in (sort or "").split(",") if p.strip()
                }
                bad = sorted(used & hidden)
                if bad:
                    raise QueryError(f"cannot filter or sort on write-only field {bad[0]!r}")
            filters += [Filter(column, "eq", value) for column, value in plan.filters.items()]
            search = params.get("q")
            search_fields = ((settings or {}).get("search") or {}).get("fields") or ()
            if search and search.strip() and not search_fields:
                raise QueryError(
                    f"{resource.name} does not support search; set operations.list.search.fields"
                )
            limit = _number(params, "limit", DEFAULT_LIMIT, 1, MAX_PAGE_SIZE)
            offset = _number(params, "offset", 0, 0, 1_000_000)
            store = await state.store(resource.name)
            rows, total = await store.list(
                filters=filters,
                sort=parse_sort(sort, spec),
                limit=limit,
                offset=offset,
                select=None,
                search=search,
                search_fields=search_fields,
            )
        except SqlError as exc:
            raise QueryError(str(exc)) from exc
        if plan.residual is not None:
            rows = [
                row
                for row in rows
                if await state.engine.row_allowed(plan, {**context, "record": row})
            ]
            total = None  # a per-row policy makes the database total unreliable
        columns = [c.strip() for c in (params.get("select") or "").split(",") if c.strip()]
        if columns:
            if spec.primary_key not in columns:
                columns.append(spec.primary_key)
            for column in columns:
                if column not in spec.field_map and column != spec.primary_key:
                    raise QueryError(f"cannot select unknown field {column!r}")
            rows = [{k: v for k, v in row.items() if k in columns} for row in rows]
        else:
            embedding.strip(rows, spec)
        return {"data": await present_record(state, resource, rows, context), "total": total}
