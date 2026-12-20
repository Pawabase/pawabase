"""The ``.pwa`` language: Pawabase written as code.

A file is a list of declarations (``resource orders { ... }``, ``flow pay { ... }``). There is no
code to run in it: logic is a flow's blocks, and the flow engine runs them. The short forms of
flows and conditions are in :mod:`~control.control.code.flowlang`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from control.control.code import flowlang

#: Declarations whose header is ``<keyword> <name>``.
NAMED = {
    "resource", "schema", "policy", "mail_template", "bucket", "subscription", "webhook", "inbound_hook", "schedule",
    "connection", "knowledge_base", "agent", "role", "org_role", "org_permission", "ai_provider", "ai_model",
    "realtime_channel", "alarm", "machine", "dashboard", "secret",
    "project", "variable", "seed",  # the app itself, see pwa/app.py
}  # fmt: skip
#: Declarations there is only one of: ``<keyword> { ... }``.
SINGLE = {"settings", "auth", "status_page", "mail_kit"}
KEYWORDS = NAMED | SINGLE | {"flow", "route"}
#: The property that holds a declaration's name, where it isn't ``name``.
NAME_PROPERTY = {
    "inbound_hook": "slug",
    "org_role": "key",
    "org_permission": "key",
    "ai_model": "alias",
    "realtime_channel": "pattern",
}
FIELD_KINDS = {"resource", "schema"}
FLOW_PROPERTIES = {"description", "enabled", "timeout", "record_runs", "tags"}
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
MAX_DEPTH = 60
FIELD_OPTION_ORDER = (
    "required",
    "unique",
    "indexed",
    "nullable",
    "default",
    "enum",
    "min_length",
    "max_length",
    "minimum",
    "maximum",
    "pattern",
)

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")


class PwaError(ValueError):
    def __init__(self, message: str, line: int = 1, column: int = 1, file: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column
        self.file = file

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": "error",
            "message": self.message,
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "end_line": self.line,
            "end_column": self.column + 1,
        }


@dataclass
class Item:
    kind: str  #: a keyword
    key: str
    data: dict[str, Any]
    start: int  #: includes the comment lines above
    body_start: int  #: where the keyword is
    end: int
    line: int


# ── scanning ────────────────────────────────────────────────────────────


def line_col(src: str, pos: int) -> tuple[int, int]:
    return src.count("\n", 0, pos) + 1, pos - (src.rfind("\n", 0, pos) + 1) + 1


# Spaces, commas and comments; and a quoted string on one line. Matched as patterns: walking a large
# project a character at a time cost most of the time spent reading it.
_SPACE = re.compile(r"(?:[ \t\r\n,]+|#[^\n]*)*")
_QUOTED = re.compile(r'"[^"\\\n]*(?:\\.[^"\\\n]*)*"')


def _skip_space(src: str, pos: int) -> int:
    return _SPACE.match(src, pos).end()


class _Reader:
    def __init__(self, src: str, blocks: dict[str, list[str]]) -> None:
        self.src = src
        self.pos = 0
        self.blocks = blocks
        self.refs = False  #: inside a flow, where a bare word names a step or a value
        self.depth = 0

    def enter(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.fail("this is nested too deeply: break it into smaller pieces")

    def leave(self) -> None:
        self.depth -= 1

    def fail(self, message: str, pos: int | None = None) -> PwaError:
        return PwaError(message, *line_col(self.src, self.pos if pos is None else pos))

    def space(self) -> None:
        self.pos = _skip_space(self.src, self.pos)

    def at(self, text: str) -> bool:
        self.space()
        return self.src.startswith(text, self.pos)

    def eat(self, text: str) -> bool:
        if self.at(text):
            self.pos += len(text)
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.eat(text):
            found = self.src[self.pos : self.pos + 12].split("\n")[0] or "the end of the file"
            raise self.fail(f"expected `{text}`, found `{found}`")

    def word(self) -> str | None:
        self.space()
        match = _IDENT.match(self.src, self.pos)
        if not match:
            return None
        self.pos = match.end()
        return match.group()

    def name(self, what: str = "a name") -> str:
        self.space()
        if self.src.startswith('"', self.pos):
            return self.string()
        found = self.word()
        if found is None:
            raise self.fail(f"expected {what}")
        return found

    def string(self) -> str:
        self.space()
        start = self.pos
        if self.src.startswith('"""', start):
            end = self.src.find('"""', start + 3)
            if end < 0:
                raise self.fail('this `"""` text is never closed', start)
            self.pos = end + 3
            text = self.src[start + 3 : end]
            return text[1:] if text.startswith("\n") else text
        match = _QUOTED.match(self.src, start)
        if not match:
            raise self.fail("this string is never closed", start)
        self.pos = match.end()
        try:
            return json.loads(match.group())
        except ValueError as exc:
            raise self.fail("this string has a bad escape", start) from exc

    def value(self) -> Any:
        self.enter()
        try:
            return self._value()
        finally:
            self.leave()

    def _value(self) -> Any:
        self.space()
        c = self.src[self.pos : self.pos + 1]
        if c == '"':
            return self.string()
        if c == "{":
            return self.object()
        if c == "[":
            self.pos += 1
            items = []
            while not self.eat("]"):
                items.append(self.value())
            return items
        number = _NUMBER.match(self.src, self.pos)
        if number:
            self.pos = number.end()
            return (
                float(number.group()) if number.group(1) or number.group(2) else int(number.group())
            )
        at = self.pos
        found = self.word()
        if found in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[found]
        if found is None:
            raise self.fail("expected a value")
        if self.refs and flowlang._PATH.fullmatch(found):
            return flowlang.Ref(found, at)
        raise self.fail(f"`{found}` isn't a value; write text in quotes", at)

    def condition_or_value(self) -> Any:
        """A condition written as a sentence (``role("staff") or …``), or any value."""
        self.space()
        rest = self.src[self.pos : self.pos + 40]
        if (
            rest[:1] in ('"', "{", "[")
            or re.match(r"(true|false|null)\b", rest)
            or _NUMBER.match(rest)
        ):
            return self.value()
        found = flowlang.condition(self)
        return found if self.refs else flowlang.resolve(found, None, self.fail)

    def pairs(self, close: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while not self.eat(close):
            at = self.pos
            key = self.name("a property name")
            if key in out:
                raise self.fail(f"`{key}` is written twice", at)
            self.expect(":")
            out[key] = self.condition_or_value() if flowlang.is_condition_key(key) else self.value()
        return out

    def object(self) -> dict[str, Any]:
        self.expect("{")
        return self.pairs("}")

    def fields(self) -> list[dict[str, Any]]:
        """``fields { name type flag key=value }``, one field to a line."""
        self.expect("{")
        out: list[dict[str, Any]] = []
        while not self.eat("}"):
            name = self.name("a field name")
            spec: dict[str, Any] = {"name": name, "type": self.name("a field type")}
            while True:
                i = self.pos
                while i < len(self.src) and self.src[i] in " \t":
                    i += 1
                if i >= len(self.src) or self.src[i] in "\n}#,":
                    self.pos = i
                    break
                self.pos = i
                key = self.name("a field option")
                # Look for `=` on this line only: skipping further would run into the next field.
                after = self.pos
                while self.src[after : after + 1] in (" ", "\t"):
                    after += 1
                if self.src[after : after + 1] == "=":
                    self.pos = after + 1
                    spec[key] = self.value()
                else:
                    spec[key] = True
            out.append(spec)
        return out

    def declaration(self, kind: str) -> dict[str, Any]:
        self.expect("{")
        data: dict[str, Any] = {}
        while not self.eat("}"):
            at = self.pos
            key = self.name("a property name")
            if kind in FIELD_KINDS and key == "fields" and self.at("{"):
                data["fields"] = self.fields()
                continue
            self.expect(":")
            if key in data:
                raise self.fail(f"`{key}` is written twice", at)
            data[key] = (
                self.condition_or_value() if flowlang.is_condition_key(key) else self.value()
            )
        return data

    # ── flows ───────────────────────────────────────────────────────────

    def flow(self, flow: str) -> dict[str, Any]:
        return flowlang.FlowReader(self, flow, FLOW_PROPERTIES, _edge, continuation).read()


def _edge(source: str, handle: str, target: str) -> dict[str, Any]:
    edge = {"source": source, "target": target}
    if handle != "next":
        edge["sourceHandle"] = handle
    return edge


def continuation(handles: list[str]) -> str | None:
    """The output the next written step follows."""
    if "next" in handles:
        return "next"
    return "done" if "done" in handles else None


def _comment_start(src: str, pos: int) -> int:
    """Where the comment block directly above *pos* begins."""
    start = src.rfind("\n", 0, pos) + 1
    if src[start:pos].strip():
        return pos
    while start > 0:
        previous = src.rfind("\n", 0, start - 1) + 1
        if not src[previous : start - 1].lstrip().startswith("#"):
            break
        start = previous
    return start


def parse(src: str, blocks: dict[str, list[str]], file: str = "") -> list[Item]:
    """The declarations of one file, in order. *blocks* maps each flow block to its outputs."""
    reader = _Reader(src, blocks)
    items: list[Item] = []
    try:
        while True:
            reader.space()
            if reader.pos >= len(src):
                return items
            at = reader.pos
            line = line_col(src, at)[0]
            word = reader.word()
            start = _comment_start(src, at)
            if word == "lang":
                end = src.find("\n", at)
                reader.pos = len(src) if end < 0 else end
                continue
            if word not in KEYWORDS:
                raise reader.fail(f"expected a declaration, found `{word or src[at]}`", at)
            if word == "flow":
                key = reader.name("a flow name")
                data = reader.flow(key)
                data["name"] = key
            elif word == "route":
                method = (reader.word() or "").upper()
                if method not in METHODS:
                    raise reader.fail('a route starts `route GET "/path"`', at)
                path = reader.string()
                data = {**reader.declaration(word), "method": method, "path": path}
                key = f"{method} {path}"
            elif word in SINGLE:
                data = reader.declaration(word)
                key = word
            else:
                key = reader.name(f"a {word} name")
                data = reader.declaration(word) if reader.at("{") else {}
                data[NAME_PROPERTY.get(word, "name")] = key
            items.append(Item(word, key, data, start, at, reader.pos, line))
    except PwaError as exc:
        exc.file = file
        raise
    except RecursionError:
        # Python stops itself long before the stack does: say so as a problem in the file.
        raise PwaError(
            "this is nested too deeply: break it into smaller pieces",
            *line_col(src, reader.pos),
            file=file,
        ) from None


# ── printing ────────────────────────────────────────────────────────────


def _key(name: str) -> str:
    return name if _IDENT.fullmatch(name) else json.dumps(name)


def _string(text: str) -> str:
    if "\n" in text and '"""' not in text and not text.endswith('"'):
        return f'"""\n{text}"""'
    return json.dumps(text, ensure_ascii=False)


def value(v: Any, indent: int = 0, ref=None, key: str = "") -> str:
    """*v* as written. *ref* writes paths bare inside a flow; *key* says when *v* is a condition."""
    if key and flowlang.is_condition_key(key) and isinstance(v, dict):
        sentence = flowlang.write_condition(v, ref or (lambda path: path))
        if sentence is not None and _reads_back(sentence, v, ref is not None):
            return sentence
    if isinstance(v, str):
        if ref is not None:
            path = flowlang.bare(v, ref)
            if path is not None:
                return path
        return _string(v)
    if v is None or isinstance(v, (bool, int, float)):
        return json.dumps(v)
    pad, inner = "    " * indent, "    " * (indent + 1)
    if isinstance(v, dict):
        parts = [f"{_key(str(k))}: {value(item, indent + 1, ref, str(k))}" for k, item in v.items()]
        flat = "{ " + ", ".join(parts) + " }" if parts else "{}"
        open_, close = "{", "}"
    else:
        parts = [value(item, indent + 1, ref) for item in v]
        flat = "[" + ", ".join(parts) + "]"
        open_, close = "[", "]"
    if "\n" not in flat and len(flat) + len(pad) <= 90:
        return flat
    return f"{open_}\n" + "".join(f"{inner}{part}\n" for part in parts) + f"{pad}{close}"


def _reads_back(sentence: str, wanted: Any, in_flow: bool) -> bool:
    reader = _Reader(sentence, {})
    reader.refs = in_flow
    try:
        found = flowlang.condition(reader)
        if in_flow:
            names = set(re.findall(r"steps\.(\w+)\.output", json.dumps(wanted, default=str)))
            found = flowlang.resolve(found, names, reader.fail)
        else:
            found = flowlang.resolve(found, None, reader.fail)
    except PwaError:
        return False
    return found == wanted and reader.pos >= len(sentence)


def _fields(fields: list[dict[str, Any]]) -> str | None:
    rows = []
    for spec in fields:
        if not isinstance(spec.get("name"), str) or not isinstance(spec.get("type", "string"), str):
            return None
        parts = [_key(spec["name"]), _key(spec.get("type", "string"))]
        # The database keeps no order of its own, so options are always written in the same one.
        order = {k: i for i, k in enumerate(FIELD_OPTION_ORDER)}
        for k, v in sorted(spec.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0])):
            if k in ("name", "type"):
                continue
            rendered = value(v, 2)
            if "\n" in rendered:
                return None
            parts.append(_key(k) if v is True else f"{_key(k)}={rendered}")
        rows.append(parts)
    widths = [max((len(r[i]) for r in rows), default=0) for i in (0, 1)]
    lines = [
        "        " + "  ".join([r[0].ljust(widths[0]), r[1].ljust(widths[1]), *r[2:]]).rstrip()
        for r in rows
    ]
    return "    fields {\n" + "".join(f"{line}\n" for line in lines) + "    }\n"


def _shape(definition: dict[str, Any]) -> Any:
    nodes = sorted(
        (
            str(n["id"]),
            str(n["data"]["block"]),
            json.dumps(n["data"].get("config") or {}, sort_keys=True, default=str),
        )
        for n in definition.get("nodes") or []
    )
    edges = sorted(
        (str(e["source"]), str(e.get("sourceHandle") or "next"), str(e["target"]))
        for e in definition.get("edges") or []
    )
    return nodes, edges


def print_flow(name: str, data: dict[str, Any], blocks: dict[str, list[str]]) -> str:
    """The short form when it reads back to exactly this flow, else the long one."""
    definition = data.get("definition") or {}
    for short in (True, False):
        text = _print_flow(name, data, blocks, short)
        try:
            again = parse(text, blocks)[0].data["definition"]
        except (PwaError, IndexError):
            continue
        if _shape(again) == _shape(definition):
            return text
    return text


def _print_flow(name: str, data: dict[str, Any], blocks: dict[str, list[str]], short: bool) -> str:
    definition = data.get("definition") or {}
    nodes = {n["id"]: n for n in definition.get("nodes") or []}
    out: dict[str, dict[str, list[str]]] = {}
    incoming: dict[str, int] = {node: 0 for node in nodes}
    for edge in definition.get("edges") or []:
        out.setdefault(edge["source"], {}).setdefault(
            edge.get("sourceHandle") or "next", []
        ).append(edge["target"])
        incoming[edge["target"]] = incoming.get(edge["target"], 0) + 1
    printed: set[str] = set()
    named: set[str] = set()  #: names used so far, in the order the reader will meet them
    connects: list[str] = []
    ref = flowlang.step_ref(set(nodes)) if short else None

    def block_of(node: str) -> str:
        data_ = nodes[node].get("data") or {}
        return str(data_.get("block") or nodes[node].get("type"))

    def inline(target: str) -> bool:
        return (
            target in nodes
            and target not in printed
            and incoming.get(target) == 1
            and not block_of(target).startswith("trigger.")
        )

    def connect(source: str, handle: str, target: str) -> None:
        dot = "" if handle == "next" else f".{_key(handle)}"
        connects.append(f"    connect {_key(source)}{dot} -> {_key(target)}\n")

    def head_of(node: str, depth: int, start: str) -> tuple[str, str]:
        """The step's line, and which statement it was written as."""
        block = block_of(node)
        config = (nodes[node].get("data") or {}).get("config") or {}
        word = ""
        statement = None
        if short:
            write = lambda v: value(v, depth, ref)  # noqa: E731
            keyword = {"control.if": "if", "control.while": "while", "control.foreach": "each"}.get(
                block
            )
            if keyword in ("if", "while") and set(config) == {"condition"}:
                sentence = flowlang.write_condition(config["condition"], ref)
                if sentence is not None:
                    statement, word = f"{keyword} {sentence}", keyword
            elif keyword == "each" and set(config) == {"items"}:
                statement, word = f"each {write(config['items'])}", keyword
            else:
                statement = flowlang.verb_head(block, config, write)
        label = f"{_key(node)} = "
        if statement is not None:
            if node == flowlang.auto_name(block, config, named):
                label = ""
            named.add(node)
            return f"{start}{label}{statement}", word
        named.add(node)
        pad = "    " * depth
        args = [f"{_key(k)}: {value(v, depth + 1, ref, k)}" for k, v in config.items()]
        flat = ", ".join(args)
        if "\n" in flat or len(flat) + len(pad) > 80:
            flat = "\n" + "".join(f"{pad}    {a}\n" for a in args) + pad
        return f"{start}{label}{block}({flat})", ""

    def chain(node: str, depth: int, detached: bool) -> tuple[list[str], bool]:
        """The steps from *node* on, and whether the last one leaves no output for a following step."""
        lines: list[str] = []
        pad = "    " * depth
        current: str | None = node
        closed = False
        while current is not None:
            printed.add(current)
            block = block_of(current)
            handles = blocks.get(block, ["next", "error"])
            follow = continuation(handles)
            edges = out.get(current, {})
            head, word = head_of(current, depth, "start " if detached else "")
            detached = False

            def branch(
                handle: str, extra: int, current: str = current, edges: dict = edges
            ) -> str | None:
                targets = edges.get(handle) or []
                if not targets:
                    return None
                rest = targets
                body = None
                if inline(targets[0]):
                    sub, _ = chain(targets[0], depth + extra, False)
                    body, rest = "".join(sub), targets[1:]
                for target in rest:
                    connect(current, handle, target)
                return body

            text = pad + head
            others = [h for h in edges if h != follow]
            if word:
                main = {"if": "true", "while": "body", "each": "each"}[word]
                text += " {\n" + (branch(main, 1) or "") + pad + "}"
                if word == "if" and "false" in others:
                    body = branch("false", 1)
                    if body is not None:
                        text += " else {\n" + body + pad + "}"
                for handle in others:
                    if handle not in (main, "false"):
                        connect_all = edges.get(handle) or []
                        for target in connect_all:
                            connect(current, handle, target)
            else:
                otherwise = next((h for h in flowlang.OTHERWISE if h in handles), "error")
                tail = None
                if short and otherwise in others:
                    body = branch(otherwise, 1)
                    if body is not None:
                        rows = body.strip("\n").split("\n")
                        # One short line reads best after `else`; more goes in braces.
                        tail = (
                            f" else {rows[0].strip()}"
                            if len(rows) == 1
                            else " else {\n" + body + pad + "}"
                        )
                    others = [h for h in others if h != otherwise]
                named_blocks = []
                for handle in others:
                    body = branch(handle, 2)
                    if body is not None:
                        named_blocks.append(f"{pad}    {_key(handle)} {{\n{body}{pad}    }}\n")
                if named_blocks:
                    text += " {\n" + "".join(named_blocks) + pad + "}"
                text += tail or ""
            lines.append(text + "\n")
            nxt = None
            targets = edges.get(follow, []) if follow else []
            for index, target in enumerate(targets):
                if index == 0 and inline(target):
                    nxt = target
                else:
                    connect(current, follow, target)
            closed = follow is None
            open_end = nxt is None and follow is not None
            current = nxt
        return lines, open_end or closed

    body: list[str] = [
        f"    {k}: {value(data[k], 1)}\n"
        for k in ("description", "enabled", "timeout", "record_runs", "tags")
        if k in data
    ]
    roots = [n for n in nodes if block_of(n).startswith("trigger.")]
    pending = False
    while True:
        if not roots:
            waiting = [n for n in nodes if n not in printed]
            if not waiting:
                break
            roots = [next((n for n in waiting if not incoming.get(n)), waiting[0])]
        root = roots.pop(0)
        if root in printed:
            continue
        if body:
            body.append("\n")
        lines, pending = chain(root, 1, pending and not block_of(root).startswith("trigger."))
        body.extend(lines)
    if connects:
        body.append("\n")
        body.extend(connects)
    return f"flow {_key(name)} {{\n" + "".join(body) + "}\n"


def print_declaration(kind: str, data: dict[str, Any], blocks: dict[str, list[str]]) -> str:
    data = dict(data)
    if kind == "flow":
        return print_flow(data.pop("name"), data, blocks)
    if kind == "route":
        header = f"route {data.pop('method', 'POST')} {json.dumps(data.pop('path'))}"
    elif kind in SINGLE:
        header = kind
    else:
        header = f"{kind} {_key(str(data.pop(NAME_PROPERTY.get(kind, 'name'))))}"
    if not data:
        return f"{header} {{}}\n"
    lines = []
    for k, v in data.items():
        if kind in FIELD_KINDS and k == "fields" and v:
            block = _fields(v)
            if block:
                lines.append(block)
                continue
        lines.append(f"    {_key(k)}: {value(v, 1, None, k)}\n")
    return f"{header} {{\n" + "".join(lines) + "}\n"
