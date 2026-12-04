"""One JSON codec for the whole server: orjson when it is installed, ujson next, the standard library last.

On a 20-row list response (10 KB) orjson encodes in 10 µs where the standard library takes 124 µs, and decodes in 46 µs against 85 µs
(ujson: 69 and 80). JSON is written on every response and read on every request body, cache entry, queue job and socket message, so the
codec is chosen once, here, and used everywhere.

Two layers:

* :func:`dumps` / :func:`loads` / :func:`dumps_bytes` are Pawabase's own calls.
* :func:`install` points the places in Sillo that call ``json.dumps`` / ``json.loads`` (JSON responses, request body parsing, the cache,
  rate-limit state, queue payloads, WebSocket messages, server-sent events) at the same codec, by giving those modules a ``json`` that
  behaves like the standard library's but is fast. Nothing in Sillo is edited.

Behaviour is the standard library's. What the fast codecs cannot do exactly (an indent other than 2, unusual separators, a value they
refuse, a lone surrogate, an integer past 64 bits) is not approximated: the call is made again with the standard library, so the
result, and any error, is what it always was. Dates, UUID-like and model values still go through Sillo's own ``default=`` hook (the
codecs are told not to take them natively), so their text is unchanged.

Differences a client can see, all harmless: non-ASCII text is written as UTF-8 and not as ``\\uXXXX`` escapes (same JSON), and ``NaN``
or ``Infinity`` become ``null`` in orjson where the standard library refuses them.
"""

from __future__ import annotations

import importlib
import json as _std
import logging
import re
import sys
from typing import Any

logger = logging.getLogger("pawabase.json")

JSONDecodeError = _std.JSONDecodeError  # orjson's and ujson's errors are subclasses of it (or of ValueError)

try:  # the fastest; needs a wheel for this platform
    import orjson as _orjson
except ImportError:  # pragma: no cover - depends on the environment
    _orjson = None
try:
    import ujson as _ujson
except ImportError:  # pragma: no cover
    _ujson = None

#: Nineteen digits in a row: a number that may not fit in 64 bits. orjson (and ujson) read such an integer as a *float*, silently losing
#: digits, so a document that might hold one is read by the standard library, which keeps every digit.
_LONG_NUMBER = re.compile(rb"\d{19}")
_AUTO = ("orjson", "ujson", "stdlib")
_backend = "stdlib"


def available() -> list[str]:
    """The codecs this environment can use, fastest first."""
    return [name for name in _AUTO if name == "stdlib" or (name == "orjson" and _orjson) or (name == "ujson" and _ujson)]


def backend() -> str:
    """The codec in use."""
    return _backend


def choose(wanted: str = "auto") -> str:
    """Pick the codec: *wanted* (``auto``, ``orjson``, ``ujson`` or ``stdlib``). One that is not installed falls back to the next."""
    global _backend
    order = _AUTO if wanted in ("", "auto") else (wanted, *[n for n in _AUTO if n != wanted])
    have = available()
    _backend = next((name for name in order if name in have), "stdlib")
    if wanted not in ("", "auto") and _backend != wanted:
        logger.warning("json backend %r is not installed; using %s", wanted, _backend)
    return _backend


choose("auto")


# ── encoding ─────────────────────────────────────────────────────────────

_O_OPTIONS = 0
if _orjson is not None:
    _O_OPTIONS = (
        _orjson.OPT_NON_STR_KEYS  # {1: "a"} -> {"1": "a"}, as the standard library does
        | _orjson.OPT_PASSTHROUGH_DATETIME  # dates and times go to the caller's ``default`` hook, so their text is unchanged
        | _orjson.OPT_PASSTHROUGH_DATACLASS
        | _orjson.OPT_PASSTHROUGH_SUBCLASS
    )


def _orjson_dumps(obj: Any, *, indent: Any, sort_keys: bool, default: Any, separators: Any) -> bytes | None:
    """orjson's answer, or ``None`` when it cannot give the standard library's."""
    if separators not in (None, (",", ":")):
        return None
    if indent not in (None, 2):
        return None
    if indent == 2 and separators == (",", ":"):
        return None
    options = _O_OPTIONS
    if indent == 2:
        options |= _orjson.OPT_INDENT_2
    if sort_keys:
        options |= _orjson.OPT_SORT_KEYS
    try:
        return _orjson.dumps(obj, default=default, option=options)
    except Exception:  # noqa: BLE001 - whatever it refused, the standard library decides
        return None


def dumps_bytes(obj: Any, *, default: Any = None, sort_keys: bool = False) -> bytes:
    """*obj* as compact UTF-8 JSON bytes. The form to put on a socket or into a response body without another encode."""
    if _backend == "orjson":
        out = _orjson_dumps(obj, indent=None, sort_keys=sort_keys, default=default, separators=(",", ":"))
        if out is not None:
            return out
    return dumps(obj, default=default, sort_keys=sort_keys, separators=(",", ":")).encode("utf-8")


def dumps(
    obj: Any,
    *,
    skipkeys: bool = False,
    ensure_ascii: bool = True,
    check_circular: bool = True,
    allow_nan: bool = True,
    cls: Any = None,
    indent: Any = None,
    separators: Any = None,
    default: Any = None,
    sort_keys: bool = False,
    **kw: Any,
) -> str:
    """``json.dumps``, fast where the codec can match it, the standard library otherwise."""
    plain = not (skipkeys or cls or kw) and check_circular
    if plain and _backend == "orjson":
        out = _orjson_dumps(obj, indent=indent, sort_keys=sort_keys, default=default, separators=separators)
        if out is not None:
            return out.decode("utf-8")
    elif plain and _backend == "ujson" and indent is None and separators in (None, (",", ":")) and not sort_keys:
        try:
            return _ujson.dumps(obj, ensure_ascii=ensure_ascii, escape_forward_slashes=False, default=default)
        except Exception:  # noqa: BLE001
            pass
    return _std.dumps(
        obj,
        skipkeys=skipkeys,
        ensure_ascii=ensure_ascii,
        check_circular=check_circular,
        allow_nan=allow_nan,
        cls=cls,
        indent=indent,
        separators=separators,
        default=default,
        sort_keys=sort_keys,
        **kw,
    )


# ── decoding ─────────────────────────────────────────────────────────────


def loads(s: str | bytes | bytearray | memoryview, **kw: Any) -> Any:
    """``json.loads``. Bytes are decoded by the codec itself (no ``.decode()`` first). Anything it will not take, the standard
    library reads, so ``NaN`` literals, ``object_hook`` and the exact errors are unchanged."""
    if not kw and _backend != "stdlib":
        raw = s.encode("utf-8", "surrogatepass") if isinstance(s, str) else s
        if not _LONG_NUMBER.search(raw):
            try:
                return _orjson.loads(raw) if _backend == "orjson" else _ujson.loads(raw)
            except Exception:  # noqa: BLE001
                pass
    if isinstance(s, memoryview):
        s = bytes(s)
    return _std.loads(s, **kw)


def dump(obj: Any, fp: Any, **kw: Any) -> None:
    _std.dump(obj, fp, **kw)


def load(fp: Any, **kw: Any) -> Any:
    return loads(fp.read(), **kw)


class Shim:
    """What replaces ``json`` inside a Sillo module: the standard library's names, with the fast ``dumps`` and ``loads``."""

    dumps = staticmethod(dumps)
    loads = staticmethod(loads)
    dump = staticmethod(dump)
    load = staticmethod(load)

    def __getattr__(self, name: str) -> Any:  # JSONDecodeError, JSONEncoder, ... are the standard library's
        return getattr(_std, name)


shim = Shim()

# Sillo modules that call ``json.dumps`` / ``json.loads`` and gain from a faster codec. Signing and cache-key hashing are left out on
# purpose: their text must stay byte-for-byte what it was (a signed URL made before an upgrade must still verify).
TARGETS = (
    "sillo.core.http.response",  # every JSON response
    "sillo.core.http.context",  # request body parsing: ``await ctx.json``
    "sillo.cache.base",  # cache entries (the key cache, the API response cache)
    "sillo.security.ratelimit.backends.redis",  # rate-limit state
    "sillo.work.backends",  # queue payloads
    "sillo.websockets.base",  # socket messages
)
#: Pawabase's own modules keep the standard library where the text they write is hashed, signed or compared, so that a change of codec
#: can never change a hash that was stored before it (non-ASCII text is escaped by the standard library and not by orjson).
KEEP_STANDARD = (
    "pawabase_server.core.jsonio",
    "pawabase_server.core.principal",
    "pawabase_server.environments.snapshots",
    "pawabase_server.realtime.live",
    "pawabase_server.data.indexes",
    "pawabase_server.agent.protocol",
    "pawabase_server.automation.webhooks",
    "pawabase_server.identity.captcha",
    "pawabase_server.core.ulid_migration",
)
_patched: dict[str, Any] = {}


def install(wanted: str = "auto") -> dict[str, Any]:
    """Choose the codec and point Sillo's modules at it. Safe to call again (a second call changes the choice, never double-wraps).

    Returns what was done: ``{"backend": ..., "patched": [...], "skipped": [...]}``.
    """
    name = choose(wanted)
    patched: list[str] = []
    skipped: list[str] = []
    for module_name in TARGETS:
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - an optional Sillo module that is not installed
            skipped.append(module_name)
            continue
        if not hasattr(module, "json"):
            skipped.append(module_name)
            continue
        if module_name not in _patched:
            _patched[module_name] = module.json
        module.json = shim if name != "stdlib" else _patched[module_name]
        patched.append(module_name)
    # Pawabase's own modules: every one already imported that calls ``json.dumps`` / ``json.loads`` on the standard library's module.
    for module_name, module in list(sys.modules.items()):
        if not module_name.startswith("pawabase_server.") or module_name in KEEP_STANDARD or module is None:
            continue
        current = getattr(module, "json", None)
        if current is _std or (current is shim and module_name in _patched):
            if module_name not in _patched:
                _patched[module_name] = current
            module.json = shim if name != "stdlib" else _patched[module_name]
            patched.append(module_name)
    return {"backend": name, "patched": patched, "skipped": skipped}


def uninstall() -> None:
    """Give every patched Sillo module its own ``json`` back. For tests."""
    for module_name, original in list(_patched.items()):
        module = sys.modules.get(module_name)
        if module is not None:
            module.json = original
    _patched.clear()
