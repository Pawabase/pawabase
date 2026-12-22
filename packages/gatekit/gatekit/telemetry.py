"""Request telemetry every service records, for Studio's request inspector.

:class:`Telemetry` is a Sillo installable. It adds Sillo's
:class:`~sillo.http.RequestIdMiddleware` (so every hop carries ``X-Request-ID``)
and a recorder that captures, per request: route, status, duration,
caller, credential role, the policy decision, and whatever the
handler noted along the way (cache hits, events emitted, jobs dispatched).

Records are kept in a bounded in-memory ring and handed to sinks. :func:`gatekit.wire` adds one that sends them to control on the Redis
stream ``pawabase:requests``.
"""

from __future__ import annotations

import contextvars
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl

from sillo.core.http import HttpContext
from sillo.http import RequestIdMiddleware, get_request_id_from_request

from gatekit.context import IP_KEY, PRINCIPAL_KEY, SCOPE_KEY
from gatekit.failures import report

Sink = Callable[["RequestRecord"], Awaitable[None]]

_trace: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "pawabase_trace", default=None
)

#: When the current request started (``perf_counter``), so spans record offsets from it.
_origin: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "pawabase_trace_origin", default=None
)
#: The innermost open span's id, so spans nest.
_open_span: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "pawabase_open_span", default=None
)

#: The request being served, so a log line written while it runs can name it.
_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("pawabase_request_id", default=None)


#: The scope of the request being served. The caller is worked out later than the request starts (the auth middleware is inside this one), so it is read from here when needed.
_scope: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("pawabase_scope", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def current_caller() -> tuple[str | None, str | None]:
    """Who is making the request being served, as ``(user id, role)``: no user id means nobody signed in. ``(None, None)`` outside a request."""
    scope = _scope.get()
    if scope is None:
        return None, None
    user = scope.get(PRINCIPAL_KEY)
    context = scope.get(SCOPE_KEY)
    who = getattr(user, "identity", None) if getattr(user, "is_authenticated", False) else None
    return who or None, getattr(context, "role", None) or getattr(user, "kind", None)


SKIP_PREFIXES = ("/internal/v1/telemetry",)
#: Caps that keep one runaway request (a loop of queries) from bloating its record.
MAX_SPANS = 200
MAX_LOGS = 200
MAX_TEXT = 2_000


#: Most headers kept per side of a request, and the longest value kept: one request with huge headers stays a small record.
MAX_HEADERS = 64
MAX_HEADER_VALUE = 512
#: Headers that carry a credential: their value is never stored, only its kind and first characters (enough to tell keys apart).
SECRET_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "apikey",
        "x-api-key",
        "x-pawabase-key",
        "x-service-key",
        "x-studio-token",
        "x-hub-signature",
        "x-hub-signature-256",
        "stripe-signature",
        "x-paystack-signature",
    }
)
#: Words that mark a header or query parameter as secret wherever they appear in its name.
SECRET_WORDS = ("secret", "token", "password", "passwd", "signature", "credential", "session")
#: Query parameters whose value is a credential (Studio's image links carry ``access_token``).
SECRET_PARAMS = frozenset(
    {
        "access_token",
        "token",
        "apikey",
        "api_key",
        "key",
        "code",
        "password",
        "secret",
        "signature",
        "sig",
    }
)


def is_secret(name: str, *, param: bool = False) -> bool:
    return _is_secret(name.lower(), param)


@lru_cache(maxsize=2048)  # a request has about a dozen header names and they repeat from request to request; this ran 12 times each
def _is_secret(lowered: str, param: bool) -> bool:
    if lowered in (SECRET_PARAMS if param else SECRET_HEADERS) or any(
        word in lowered for word in SECRET_WORDS
    ):
        return True
    if not param and lowered.startswith(
        "x-pawabase-"
    ):  # the platform's own hops (x-pawabase-context is a signed pass the API trusts)
        return True
    return not param and (lowered.endswith("-key") or lowered.endswith("_key"))


def redact(value: str) -> str:
    """``Bearer pb_sk_… (hidden, 48 characters)`` for a credential: its scheme and first characters, never the rest."""
    text = str(value or "").strip()
    first, _, rest = text.partition(" ")
    scheme, secret = (
        (first, rest.strip()) if rest and first.isalpha() and len(first) <= 10 else ("", text)
    )
    shown = secret[:6] if len(secret) > 12 else ""
    return f"{scheme + ' ' if scheme else ''}{shown}… (hidden, {len(secret)} characters)"


def header_pairs(raw: Any) -> list[list[str]]:
    """``[[name, value], …]`` in the order sent (a name can repeat), credentials hidden, long values cut."""
    pairs: list[list[str]] = []
    for item in list(raw or [])[:MAX_HEADERS]:
        try:
            name, value = item
            name = name.decode("latin-1") if isinstance(name, bytes) else str(name)
            value = value.decode("latin-1") if isinstance(value, bytes) else str(value)
        except (TypeError, ValueError):
            continue
        if is_secret(name):
            value = redact(value)
        elif len(value) > MAX_HEADER_VALUE:
            value = value[:MAX_HEADER_VALUE] + "…"
        pairs.append([name.lower(), value])
    return pairs


def query_pairs(query: bytes | str | None) -> list[list[str]]:
    """The query string as ``[[name, value], …]``, credentials hidden."""
    text = query.decode("latin-1") if isinstance(query, bytes) else str(query or "")
    pairs: list[list[str]] = []
    for name, value in parse_qsl(text, keep_blank_values=True)[:MAX_HEADERS]:
        pairs.append(
            [
                name,
                redact(value)
                if is_secret(name, param=True)
                else (value[:MAX_HEADER_VALUE] + "…" if len(value) > MAX_HEADER_VALUE else value),
            ]
        )
    return pairs


def should_skip(path: str) -> bool:
    """Skip service probes and telemetry's own reads, not application routes like /health/v1."""
    return path == "/health" or path.startswith(SKIP_PREFIXES)


@dataclass(slots=True)
class RequestRecord:
    """One served request."""

    service: str
    request_id: str | None
    method: str
    path: str
    route: str | None
    status: int
    duration_ms: float
    started_at: str
    role: str | None = None
    user: str | None = None
    ip: str | None = None
    #: ISO 3166-1 alpha-2 code of the country the request came from, when the server can tell.
    country: str | None = None
    user_agent: str | None = None
    error: str | None = None
    notes: dict[str, Any] = field(default_factory=dict)
    #: Bytes of request body received and of response body sent.
    bytes_in: int = 0
    bytes_out: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def note(key: str, value: Any = True, *, append: bool = False) -> None:
    """Attach *value* to the current request's record.

    ``note("cache", "hit")``; ``note("events", "order.created", append=True)``.
    Does nothing outside a request, so library code can call it freely.
    """
    trace = _trace.get()
    if trace is None:
        return
    if append:
        trace.setdefault(key, []).append(value)
    else:
        trace[key] = value


def current_notes() -> dict[str, Any] | None:
    return _trace.get()


class span:
    """Time one step of the current request: ``with span("db", "SELECT ...", rows=3): ...``.

    Spans land in the request record's ``notes["spans"]`` as a flat list with
    ``start_ms`` (offset from the request's start), ``duration_ms``, ``kind``,
    ``name``, ``status`` (``ok`` or ``error``), ``parent`` (an enclosing span's
    id) and free-form ``attrs``. Studio draws them as a waterfall. Outside a
    request it does nothing, so library code can use it freely. Works in sync
    and async code, since it never awaits.
    """

    __slots__ = ("kind", "name", "attrs", "_entry", "_started", "_token")

    def __init__(self, kind: str, name: str, **attrs: Any) -> None:
        self.kind = kind
        self.name = name[:MAX_TEXT]
        self.attrs = attrs
        self._entry: dict[str, Any] | None = None
        self._token: Any = None

    def set(self, **attrs: Any) -> None:
        """Add attributes once they are known (a row count, a status code)."""
        self.attrs.update(attrs)
        if self._entry is not None:
            self._entry["attrs"].update(attrs)

    def __enter__(self) -> span:
        trace = _trace.get()
        origin = _origin.get()
        if trace is None or origin is None:
            return self
        spans = trace.setdefault("spans", [])
        if len(spans) >= MAX_SPANS:
            trace["spans_dropped"] = trace.get("spans_dropped", 0) + 1
            return self
        self._started = time.perf_counter()
        self._entry = {
            "id": len(spans) + 1,
            "parent": _open_span.get(),
            "kind": self.kind,
            "name": self.name,
            "start_ms": round((self._started - origin) * 1000, 3),
            "duration_ms": 0.0,
            "status": "ok",
            "attrs": dict(self.attrs),
        }
        spans.append(self._entry)
        self._token = _open_span.set(self._entry["id"])
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        entry = self._entry
        if entry is None:
            return
        entry["duration_ms"] = round((time.perf_counter() - self._started) * 1000, 3)
        if exc_type is not None:
            entry["status"] = "error"
            entry["attrs"]["error"] = f"{exc_type.__name__}: {exc}"[:MAX_TEXT]
        _open_span.reset(self._token)


class RequestLogHandler(logging.Handler):
    """Copies log lines emitted while a request is running onto that request's record.

    Anything the platform or a user function logs through Python's ``logging``
    during a request (INFO and up) shows up in the request's trace, next to
    the spans, with no change to the code that logs. Errors logged with an
    exception also give the request its ``error`` and ``traceback``. Lines the
    runtime already notes itself (``extra={"pawabase": ...}``) are skipped.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)

    def emit(self, record: logging.LogRecord) -> None:
        trace = _trace.get()
        if (
            trace is None
            or hasattr(record, "pawabase")
            or record.name.startswith(
                ("pawabase.telemetry", "pawabase.api.metrics", "httpx", "httpcore")
            )
        ):
            return
        try:
            logs = trace.setdefault("logs", [])
            origin = _origin.get()
            if len(logs) < MAX_LOGS:
                logs.append(
                    {
                        "timestamp": datetime.now(UTC).isoformat(),
                        "level": record.levelname.lower(),
                        "message": record.getMessage()[:MAX_TEXT],
                        "logger": record.name,
                        "at_ms": round((time.perf_counter() - origin) * 1000, 3)
                        if origin
                        else None,
                    }
                )
            else:
                trace["logs_dropped"] = trace.get("logs_dropped", 0) + 1
            if record.exc_info and record.exc_info[0] is not None and "traceback" not in trace:
                failure = report(
                    record.exc_info[1]
                )  # the frames of your code, not the framework's thirty
                trace["traceback"] = failure.trace()[-4_000:]
                trace.setdefault("error", failure.summary[:MAX_TEXT])
        except Exception:  # logging must never fail a request
            pass


class TelemetryRecorder:
    """ASGI middleware that records each HTTP request."""

    def __init__(self, telemetry: Telemetry) -> None:
        self.telemetry = telemetry
        self.app: Any = None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or should_skip(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        started_at = datetime.now(UTC).isoformat()
        # The path as it arrived. Routers with a prefix (``/auth/v1``, ``/platform/v1``, ``/storage/v1``) rewrite ``scope["path"]`` in
        # place while they route, so read after the request it would be ``/token`` instead of ``/auth/v1/token``: the log would lose
        # which service a request went to.
        arrived = scope.get("path", "")
        status_holder: dict[str, Any] = {"status": 500, "headers": []}
        trace: dict[str, Any] = {}
        token = _trace.set(trace)
        origin_token = _origin.set(started)
        scope_token = _scope.set(scope)
        try:
            id_token = _request_id.set(get_request_id_from_request(HttpContext(scope, receive)))
        except Exception:  # telemetry must never fail a request
            id_token = _request_id.set(None)
        error: str | None = None
        traffic = {"in": 0, "out": 0}

        async def counted(message):
            if message["type"] == "http.request":
                traffic["in"] += len(message.get("body") or b"")
            return message

        async def count_receive():
            return await counted(await receive())

        async def capture(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                status_holder["headers"] = message.get("headers") or []
            elif message["type"] == "http.response.body":
                traffic["out"] += len(message.get("body") or b"")
            await send(message)

        try:
            await self.app(scope, count_receive, capture)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            trace.setdefault("traceback", report(exc).trace()[-4_000:])
            raise
        finally:
            _trace.reset(token)
            _origin.reset(origin_token)
            _scope.reset(scope_token)
            _request_id.reset(id_token)
            await self.telemetry.record(
                self._build(
                    scope,
                    receive,
                    status_holder["status"],
                    status_holder["headers"],
                    started,
                    started_at,
                    trace,
                    error,
                    traffic,
                    arrived,
                )
            )

    def _build(
        self, scope, receive, status, response_headers, started, started_at, trace, error, traffic, arrived=None
    ) -> RequestRecord:
        ctx = HttpContext(scope, receive)
        context = scope.get(SCOPE_KEY)
        user = scope.get(PRINCIPAL_KEY)
        route = scope.get("route")
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
        client = scope.get("client")
        ip, country = scope.get(IP_KEY) or (client[0] if client else None), None
        locator = self.telemetry.locator
        if locator is not None:
            try:
                ip = locator.client_ip(scope, headers) or ip
                country = locator.country(scope, headers, ip)
            except Exception:  # telemetry must never fail a request
                pass
        try:
            request_id = get_request_id_from_request(ctx)
        except Exception:
            request_id = headers.get("x-request-id")
        if trace.get("error") and not error:
            error = str(trace.pop("error"))
        try:  # what was sent and answered, for the request inspector: credentials hidden (see header_pairs)
            trace["http"] = {
                "scheme": scope.get("scheme"),
                "version": scope.get("http_version"),
                "host": headers.get("host"),
                "query": query_pairs(scope.get("query_string")),
                "request_headers": header_pairs(scope.get("headers")),
                "response_headers": header_pairs(response_headers),
            }
        except Exception:  # telemetry must never fail a request
            pass
        return RequestRecord(
            service=self.telemetry.service,
            request_id=request_id,
            method=scope.get("method", ""),
            path=arrived or scope.get("path", ""),
            route=getattr(route, "path", None) if route is not None else None,
            status=status,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
            started_at=started_at,
            role=getattr(context, "role", None) or getattr(user, "kind", None),
            user=getattr(user, "identity", None)
            if getattr(user, "is_authenticated", False)
            else None,
            ip=ip,
            country=country,
            user_agent=headers.get("user-agent"),
            error=error,
            notes=trace,
            bytes_in=traffic["in"],
            bytes_out=traffic["out"],
        )


class Telemetry:
    """Installable request telemetry.

    Args:
        service: This service's name.
        capacity: How many recent requests to keep in memory.
        locator: Finds each request's real address (through trusted proxies) and country.
    """

    name = "pawabase.telemetry"

    def __init__(self, service: str, *, capacity: int = 5_000, locator: Any = None) -> None:
        self.service = service
        #: Finds the real client address and its country (``observability.geo.CountryLocator``); without one the peer is recorded.
        self.locator = locator
        self.records: deque[RequestRecord] = deque(maxlen=capacity)
        self.sinks: list[Sink] = []
        self.started_at = time.time()
        self.total = 0
        self.errors = 0

    def install(self, app: Any) -> Telemetry:
        app.state[self.name] = self
        root = logging.getLogger()
        if not any(isinstance(handler, RequestLogHandler) for handler in root.handlers):
            root.addHandler(RequestLogHandler())
            if root.level == logging.NOTSET or root.level > logging.INFO:
                root.setLevel(logging.INFO)
        # Registered in this order so the request id middleware is outermost
        # and the recorder can read the id it assigned.
        app.use(TelemetryRecorder(self))
        app.use(RequestIdMiddleware())
        return self

    def add_sink(self, sink: Sink) -> Sink:
        self.sinks.append(sink)
        return sink

    async def record(self, record: RequestRecord) -> None:
        self.records.append(record)
        self.total += 1
        if record.status >= 500:
            self.errors += 1
        for sink in self.sinks:
            try:
                await sink(record)
            except Exception:  # telemetry must never fail a request
                pass

    def query(
        self,
        *,
        limit: int = 100,
        status_min: int | None = None,
        request_id: str | None = None,
        path_prefix: str | None = None,
    ) -> list[dict[str, Any]]:
        """Recent records, newest first, filtered."""
        results = []
        for item in reversed(self.records):
            if status_min and item.status < status_min:
                continue
            if request_id and item.request_id != request_id:
                continue
            if path_prefix and not item.path.startswith(path_prefix):
                continue
            results.append(item.to_dict())
            if len(results) >= limit:
                break
        return results

    def summary(self) -> dict[str, Any]:
        """Totals and latency percentiles over the in-memory window."""
        durations = sorted(r.duration_ms for r in self.records)

        def pct(p: float) -> float:
            if not durations:
                return 0.0
            index = min(len(durations) - 1, int(round(p * (len(durations) - 1))))
            return durations[index]

        by_status: dict[str, int] = {}
        for record in self.records:
            bucket = f"{record.status // 100}xx"
            by_status[bucket] = by_status.get(bucket, 0) + 1
        return {
            "service": self.service,
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "total": self.total,
            "errors": self.errors,
            "window": len(self.records),
            "by_status": by_status,
            "p50_ms": pct(0.5),
            "p95_ms": pct(0.95),
            "p99_ms": pct(0.99),
        }
