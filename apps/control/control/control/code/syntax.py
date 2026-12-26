"""The ``.pwa`` language: Pawabase written as code.

A file is a list of declarations (``resource orders { ... }``, ``policy staff { ... }``). There is no
code to run in it: what a project does is written as functions. The sentence form of conditions is in
:mod:`~control.control.code.conditions`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from control.control.code import conditions

#: Declarations whose header is ``<keyword> <name>``.
NAMED = {
    "resource", "schema", "policy", "mail_template", "bucket", "role", "org_role", "org_permission", "realtime_channel", "alarm", "machine", "dashboard", "secret",
    "project", "variable", "seed",  # the app itself, see pwa/app.py
}  # fmt: skip
#: Declarations there is only one of: ``<keyword> { ... }``.
SINGLE = {"settings", "auth", "status_page", "mail_kit"}
KEYWORDS = NAMED | SINGLE
#: Declarations Pawabase once had. Functions do this work now, and they are not written here.
RETIRED = {"flow", "route", "subscription", "webhook", "inbound_hook", "schedule"}
#: The property that holds a declaration's name, where it isn't ``name``.
NAME_PROPERTY = {
    "org_role": "key",
    "org_permission": "key",
    "realtime_channel": "pattern",
}
FIELD_KINDS = {"resource", "schema"}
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
    def __init__(self, src: str) -> None:
        self.src = src
        self.pos = 0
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
        return conditions.condition(self)

    def pairs(self, close: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while not self.eat(close):
            at = self.pos
            key = self.name("a property name")
            if key in out:
                raise self.fail(f"`{key}` is written twice", at)
            self.expect(":")
            out[key] = self.condition_or_value() if conditions.is_condition_key(key) else self.value()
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
                self.condition_or_value() if conditions.is_condition_key(key) else self.value()
            )
        return data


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


def parse(src: str, file: str = "") -> list[Item]:
    """The declarations of one file, in order."""
    reader = _Reader(src)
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
            if word in RETIRED:
                raise reader.fail(f"`{word}` isn't part of Pawabase any more: delete it, and do its work in a function", at)
            if word not in KEYWORDS:
                raise reader.fail(f"expected a declaration, found `{word or src[at]}`", at)
            if word in SINGLE:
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


def value(v: Any, indent: int = 0, key: str = "") -> str:
    """*v* as written; *key* says when *v* is a condition."""
    if key and conditions.is_condition_key(key) and isinstance(v, dict):
        sentence = conditions.write_condition(v)
        if sentence is not None and _reads_back(sentence, v):
            return sentence
    if isinstance(v, str):
        return _string(v)
    if v is None or isinstance(v, (bool, int, float)):
        return json.dumps(v)
    pad, inner = "    " * indent, "    " * (indent + 1)
    if isinstance(v, dict):
        parts = [f"{_key(str(k))}: {value(item, indent + 1, str(k))}" for k, item in v.items()]
        flat = "{ " + ", ".join(parts) + " }" if parts else "{}"
        open_, close = "{", "}"
    else:
        parts = [value(item, indent + 1) for item in v]
        flat = "[" + ", ".join(parts) + "]"
        open_, close = "[", "]"
    if "\n" not in flat and len(flat) + len(pad) <= 90:
        return flat
    return f"{open_}\n" + "".join(f"{inner}{part}\n" for part in parts) + f"{pad}{close}"


def _reads_back(sentence: str, wanted: Any) -> bool:
    reader = _Reader(sentence)
    try:
        found = conditions.condition(reader)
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


def print_declaration(kind: str, data: dict[str, Any]) -> str:
    data = dict(data)
    if kind in SINGLE:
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
        lines.append(f"    {_key(k)}: {value(v, 1, k)}\n")
    return f"{header} {{\n" + "".join(lines) + "}\n"
