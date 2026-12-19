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
import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from gatekit import scopes as key_scopes

from pingr.connections.connection import Connection
from pingr.platform.definitions import Resource
from pingr.platform.errors import ServiceUnavailable
from pingr.platform.tablo import TabloRefused
from pingr.records.presentation import public_record
from pingr.usage.meter import MESSAGES

logger = logging.getLogger("pawabase.realtime.live")

MAX_ID = 64
DEFAULT_LIMIT = 20
MAX_PAGE_SIZE = 200
DEFAULT_POLICY = "authenticated"
#: Pauses before a re-run is tried again when the data API could not answer.
RETRY_AFTER = (1.0, 2.0, 5.0, 10.0)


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
    return key_scopes.allows(credential.get("scopes") or (), "GET", "/rest/v1/resource")


def check_fields(resource: Resource, params: Mapping[str, str], *, hidden: bool) -> None:
    """Refuse a filter, sort or select on a field the resource does not have, or (*hidden*) on one no caller may read."""
    filters = [key[7:-1] for key in params if key.startswith("filter[")]
    sort = [part.strip().lstrip("-+") for part in (params.get("sort") or "").split(",") if part.strip()]
    select = [part.strip() for part in (params.get("select") or "").split(",") if part.strip()]
    for verb, names in (("filter on", filters), ("sort on", sort), ("select", select)):
        for name in names:
            if name not in resource.field_map:
                raise QueryError(f"cannot {verb} unknown field {name!r}")
    secret = sorted(name for name in {*filters, *sort} if resource.field_map[name].get("write_only"))
    if hidden and secret:
        raise QueryError(f"cannot filter or sort on write-only field {secret[0]!r}")


def project(resource: Resource, rows: list[dict[str, Any]], select: str | None) -> list[dict[str, Any]]:
    """The selected columns and the key; without a selection, everything but vectors, which are for searching and not for reading."""
    chosen = {part.strip() for part in (select or "").split(",") if part.strip()}
    keep = chosen | {resource.primary_key} if chosen else {name for name, spec in resource.field_map.items() if spec.get("type") != "vector"}
    return [{name: value for name, value in row.items() if name in keep} for row in rows]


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
        failures = 0
        try:
            while True:
                live.dirty = False
                await asyncio.sleep(self.debounce)
                if self.queries.get(live.key) is not live:
                    return
                remaining = live.connection.expires_in()
                if remaining is not None and remaining <= 0:
                    return  # the token ran out: the connection is about to be demoted or sign in again, and either re-runs this
                try:
                    result = await self.evaluate(live)
                except (PermissionError, QueryError) as exc:
                    self.queries.pop(live.key, None)
                    with contextlib.suppress(Exception):
                        await live.connection.peer.send(
                            {"type": "query_closed", "id": live.id, "reason": str(exc)}
                        )
                    return
                except ServiceUnavailable:
                    if failures >= len(RETRY_AFTER):
                        raise
                    await asyncio.sleep(RETRY_AFTER[failures])
                    failures += 1
                    continue
                failures = 0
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
        await self.platform.usage.consume(await self.platform.limits(env), MESSAGES)

    # ── the read itself ──────────────────────────────────────────────────

    async def evaluate(self, live: LiveQuery) -> dict[str, Any]:
        """The query's result as its caller may see it: ``{"data": [...], "total": n | None}``.

        Tablo answers ``GET /rest/v1/<resource>`` with the caller's own key and token, so it enforces the list policy. What is checked here
        first needs no database and gives the answers a live query has always given.
        """
        connection, params = live.connection, live.params
        state = await self.platform.state(connection.env)
        resource = state.resources.get(live.resource)
        if resource is None:
            raise QueryError(f"there is no resource {live.resource!r}")
        if not resource.realtime:
            raise QueryError(f"{live.resource} does not broadcast its changes; turn on Broadcast changes (realtime) to query it live")
        credential = dict(connection.credential)
        service = bool(credential.get("is_service"))
        settings = resource.operation("list")
        if not settings and not service:
            raise PermissionError(f"{live.resource} has no list operation")
        if not service and not _allows_read(credential):
            raise PermissionError("This API key lacks the 'resource:read' scope")
        context = {
            "auth": dict(connection.auth),
            "credential": credential,
            "request": {},
            "env": connection.env,
            "settings": state.settings,
            "record": None,
            "input": None,
        }
        plan = state.engine.plan((settings or {}).get("policy") or DEFAULT_POLICY, context)
        if not plan.allowed:
            raise PermissionError(f"policy {plan.policy!r} refused")
        check_fields(resource, params, hidden=not service)
        if (params.get("q") or "").strip() and not ((settings or {}).get("search") or {}).get("fields"):
            raise QueryError(f"{resource.name} does not support search; set operations.list.search.fields")
        limit = _number(params, "limit", DEFAULT_LIMIT, 1, MAX_PAGE_SIZE)
        offset = _number(params, "offset", 0, 0, 1_000_000)
        wanted = {key: value for key, value in params.items() if key not in ("limit", "offset")}
        wanted.update({f"filter[{column}]": f"eq.{value}" for column, value in plan.filters.items()})
        read = partial(self.platform.tablo.browse, connection.env, resource.name)
        rows, total = await self._window(read, wanted, limit, offset, filtered=plan.residual is not None)
        if plan.residual is not None:
            rows = [row for row in rows if await state.engine.row_allowed(plan, {**context, "record": row})]
        rows = public_record(state, resource, project(resource, rows, wanted.get("select")))
        return {"data": rows, "total": None if plan.residual is not None else total}

    async def _window(
        self, read: Callable[..., Awaitable[dict[str, Any]]], params: dict[str, str], limit: int, offset: int, *, filtered: bool
    ) -> tuple[list[dict[str, Any]], int | None]:
        """Rows ``offset`` to ``offset + limit`` of the list, which REST serves by page.

        An offset that does not start a page takes the two pages around it. When the policy drops rows after the database paged them
        (*filtered*), positions inside a page are lost, so pages small enough to line up with the window are read instead.
        """
        if not filtered or offset % limit == 0:
            size, pages = limit, range(offset // limit, (offset + limit - 1) // limit + 1)
        else:
            size = math.gcd(offset, limit)
            pages = range(offset // size, (offset + limit) // size)
        found: list[dict[str, Any]] = []
        total = None
        for page in pages:
            try:
                body = await read({**params, "page": page + 1, "per_page": size})
            except TabloRefused as exc:
                raise (PermissionError if exc.status in (401, 403) else QueryError)(str(exc)) from exc
            found += body["data"]
            total = body.get("total")
            if total is not None and (page + 1) * size >= total:
                break
        if not filtered:
            start = offset - pages[0] * size
            found = found[start : start + limit]
        return found, total
