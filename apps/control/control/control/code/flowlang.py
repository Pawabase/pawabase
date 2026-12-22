"""The friendly forms of ``.pwa``: flows that read as steps, and conditions that read as sentences.

Everything here is another way of writing the same graph and the same condition objects::

    order = orders.get(input.params.id) else fail 404 "No such order"
    if order.status == "pending" and order.total > 0 {
        orders.update(order.id, { status: "paid" })
        return 200 order
    } else {
        fail 409 "Already paid"
    }

The long form (``x = resource.get(resource: "orders", id: "{{ input.params.id }}")``) still works,
and the printer uses it whenever the short form would not read back to the same thing.
"""

from __future__ import annotations

import json
import re
from typing import Any

#: What a ``{{ path }}`` may start from, besides the name of a step.
ROOTS = (
    "input",
    "auth",
    "env",
    "vars",
    "steps",
    "run",
    "item",
    "index",
    "error",
    "credential",
    "record",
)
VERBS = ("get", "list", "create", "update", "delete", "increment")
STATEMENTS = ("if", "each", "while", "return", "fail", "emit", "set", "on")
#: The output `else` takes, by preference: a block's "didn't work out" way out. A block with none of these uses `error`.
OTHERWISE = ("missing", "failed", "false", "denied", "invalid", "miss", "anonymous")
LIST_KEYS = {"where": "filters", "sort": "sort", "limit": "limit", "offset": "offset"}
SHORTHANDS = (
    "authenticated",
    "role",
    "permission",
    "owner",
    "service",
    "kind",
    "scope",
    "aal",
    "org",
    "org_role",
    "org_permission",
    "team",
)
#: Comparisons as written, and as the condition object names them. Longest first.
COMPARISONS = (
    ("==", "eq"), ("!=", "ne"), (">=", "gte"), ("<=", "lte"), (">", "gt"), ("<", "lt"), ("not in", "not_in"), ("in", "in"),
    ("contains", "contains"), ("starts with", "starts_with"), ("ends with", "ends_with"), ("matches", "matches"),
)  # fmt: skip
WRITTEN = {op: text for text, op in COMPARISONS}

_PATH = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")
_TEMPLATE_PATH = re.compile(r"^\{\{ ([A-Za-z_]\w*(?:\.\w+)*) \}\}$")


def is_condition_key(key: str) -> bool:
    return key == "condition" or key == "policy" or key.endswith("_policy")


class Ref:
    """A path written bare (``order.status``), resolved once every step of the flow is known."""

    __slots__ = ("path", "pos", "operand")

    def __init__(self, path: str, pos: int, *, operand: bool = False) -> None:
        self.path = path
        self.pos = pos
        self.operand = operand  #: in a condition it is ``$path``, elsewhere ``{{ path }}``


def resolve(value: Any, steps: set[str] | None, fail) -> Any:
    """*value* with every :class:`Ref` written out. *steps* is ``None`` outside a flow."""
    if isinstance(value, Ref):
        path = value.path
        head, _, rest = path.partition(".")
        if steps is not None and head not in ROOTS:
            if head not in steps:
                raise fail(
                    f"there is no step or value called `{head}`; write text in quotes", value.pos
                )
            path = f"steps.{head}.output" + (f".{rest}" if rest else "")
        return f"${path}" if value.operand else f"{{{{ {path} }}}}"
    if isinstance(value, dict):
        return {key: resolve(item, steps, fail) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, steps, fail) for item in value]
    return value


# ── reading conditions ──────────────────────────────────────────────────


def _peek(reader, text: str) -> bool:
    reader.space()
    if not reader.src.startswith(text, reader.pos):
        return False
    after = reader.src[reader.pos + len(text) : reader.pos + len(text) + 1]
    return not (text[-1].isalpha() and (after.isalnum() or after == "_"))


def _word(reader, text: str) -> bool:
    if _peek(reader, text):
        reader.pos += len(text)
        return True
    return False


def condition(reader) -> Any:
    """``a == b and (c or not d)``, as a condition object."""
    parts = [_conjunction(reader)]
    while _word(reader, "or"):
        parts.append(_conjunction(reader))
    return parts[0] if len(parts) == 1 else {"any": parts}


def _conjunction(reader) -> Any:
    parts = [_negation(reader)]
    while _word(reader, "and"):
        parts.append(_negation(reader))
    return parts[0] if len(parts) == 1 else {"all": parts}


def _negation(reader) -> Any:
    reader.enter()
    try:
        if _word(reader, "not"):
            return {"not": _negation(reader)}
        if reader.eat("("):
            inner = condition(reader)
            reader.expect(")")
            return inner
        return _comparison(reader)
    finally:
        reader.leave()


def _operand(reader) -> Any:
    reader.space()
    at = reader.pos
    c = reader.src[at : at + 1]
    if c in ('"', "[") or _NUMBER.match(reader.src, at):
        value = reader.value()
        if isinstance(value, str) and value.startswith("$") and c == '"':
            return f"${value}"
        return value
    match = _PATH.match(reader.src, at)
    if not match:
        raise reader.fail('expected a value, such as `order.status`, `"paid"` or `10`')
    reader.pos = match.end()
    word = match.group()
    if word in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[word]
    return Ref(word, at, operand=True)


def _comparison(reader) -> Any:
    reader.space()
    match = _PATH.match(reader.src, reader.pos)
    if match and match.group() in SHORTHANDS:
        name = match.group()
        reader.pos = match.end()
        if reader.src[reader.pos : reader.pos + 1] == "(":
            reader.pos += 1
            args = []
            while not reader.eat(")"):
                args.append(reader.value())
            return {name: args[0] if len(args) == 1 else args}
        return {name: True}
    left = _operand(reader)
    for text, op in COMPARISONS:
        if _peek(reader, text):
            reader.pos += len(text)
            return {op: [left, _operand(reader)]}
    if _word(reader, "exists"):
        return {"exists": left}
    if _word(reader, "is"):
        negate = _word(reader, "not")
        if not _word(reader, "empty"):
            raise reader.fail("after `is` write `empty` or `not empty`")
        return {"not": {"empty": left}} if negate else {"empty": left}
    reader.space()
    if reader.src[reader.pos : reader.pos + 1] in ("+", "*", "/", "-", "%", "="):
        if reader.src[reader.pos] == "=":
            raise reader.fail("compare with `==`, not `=`")
        raise reader.fail(
            "conditions can't do arithmetic: work it out in a `math.calculate` step first"
        )
    if isinstance(left, bool):
        return left
    return {"truthy": left}


# ── reading statements ──────────────────────────────────────────────────


def _same_line(reader) -> str:
    """The next character on this line, or "" at the end of it."""
    at = reader.pos
    while reader.src[at : at + 1] in (" ", "\t"):
        at += 1
    c = reader.src[at : at + 1]
    return "" if c in ("\n", "#", "}", "\r") else c


def _unique(base: str, taken: set[str]) -> str:
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}_{n}"
    return name


class FlowReader:
    """Reads the inside of ``flow name { }`` into steps and connections."""

    def __init__(self, reader, flow: str, properties: set[str], edge, continuation) -> None:
        self.reader = reader
        self.flow = flow
        self.properties = properties
        self.edge = edge
        self.continuation = continuation
        self.nodes: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self.names: set[str] = set()
        self.data: dict[str, Any] = {}

    def read(self) -> dict[str, Any]:
        reader = self.reader
        reader.expect("{")
        reader.refs = True
        try:
            self.chain(None)
        finally:
            reader.refs = False
        for node in self.nodes:
            node["data"]["config"] = resolve(node["data"]["config"], self.names, reader.fail)
        for edge in self.edges:
            for end in ("source", "target"):
                if edge[end] not in self.names:
                    raise reader.fail(
                        f"flow `{self.flow}` connects `{edge[end]}`, which isn't one of its steps"
                    )
        self.data["definition"] = {"nodes": self.nodes, "edges": self.edges}
        return self.data

    def chain(self, entry: tuple[str, str] | None) -> None:
        """Steps until ``}``; each follows the one before. *entry* is the branch they start."""
        reader = self.reader
        reader.enter()
        state: dict[str, Any] = {"previous": entry, "closed": None}
        while not reader.eat("}"):
            self.statement(state)
        reader.leave()

    def statement(self, state: dict[str, Any]) -> str | None:
        reader = self.reader
        reader.space()
        at = reader.pos
        word = reader.word()
        if word is None:
            if reader.src[at : at + 1] == '"':
                word = reader.string()
            else:
                raise reader.fail("expected a step")
        if word == "connect":
            source = reader.name("a step")
            handle = "next"
            if "." in source:
                source, handle = source.split(".", 1)
            elif reader.eat("."):
                handle = reader.name("an output")
            reader.expect("->")
            self.edges.append(self.edge(source, handle, reader.name("a step")))
            return None
        detached = False
        if word == "start" and not reader.at("=") and not reader.at(":"):
            detached = True
            reader.space()
            at = reader.pos
            word = reader.word()
        if reader.eat(":"):
            if word not in self.properties:
                raise reader.fail(
                    f"`{word}` isn't a flow setting ({', '.join(sorted(self.properties))})", at
                )
            self.data[word] = reader.value()
            return None
        name = None
        if reader.at("=") and not reader.at("=="):
            reader.expect("=")
            name = word
            reader.space()
            at = reader.pos
            word = reader.word()
            if word is None:
                raise reader.fail("expected what this step does, such as `orders.get(id)`")
        return self.action(state, name, word, at, detached)

    def action(
        self, state: dict[str, Any], name: str | None, word: str, at: int, detached: bool
    ) -> str:
        reader = self.reader
        blocks = reader.blocks
        config: dict[str, Any] = {}

        if word == "on":
            kind = reader.word()
            triggers = {
                "request": "trigger.http",
                "event": "trigger.event",
                "webhook": "trigger.webhook",
                "schedule": "trigger.schedule",
                "manual": "trigger.manual",
            }
            if kind not in triggers:
                raise reader.fail(f"write `on {', '.join(triggers)}`", at)
            block, base = triggers[kind], "in"
            if _same_line(reader) == '"':
                config[
                    {"event": "event", "webhook": "hook", "schedule": "cron"}.get(kind, "path")
                ] = reader.value()
        elif word in ("if", "while"):
            block, base = f"control.{word}", word
            config["condition"] = reader.object() if reader.at("{") else condition(reader)
        elif word == "each":
            block, base = "control.foreach", "each"
            config["items"] = reader.value()
        elif word == "return":
            block, base = "response.return", "return"
            reader.space() if _same_line(reader) else None
            number = _NUMBER.match(reader.src, reader.pos)
            if number and _same_line(reader) and 100 <= float(number.group()) <= 599:
                reader.pos = number.end()
                config["status"] = int(number.group())
            if _same_line(reader) and not _peek(reader, "else"):
                config["body"] = reader.value()
        elif word == "fail":
            block, base = "error.raise", "fail"
            config["status"] = reader.value()
            config["message"] = reader.value()
            if _same_line(reader) and _word(reader, "code"):
                config["code"] = reader.value()
        elif word == "emit":
            block, base = "event.emit", "emit"
            config["event"] = reader.value()
            if _same_line(reader) == "{":
                config["payload"] = reader.object()
        elif word == "set":
            block, base = "control.set", "set"
            config["values"] = reader.object()
        elif word not in blocks and word.count(".") == 1 and word.split(".")[1] in VERBS:
            resource, verb = word.split(".")
            block, base = f"resource.{verb}", f"{verb}_{resource}"
            config["resource"] = resource
            reader.expect("(")
            if verb in ("get", "delete"):
                config["id"] = reader.value()
            elif verb == "create":
                config["data"] = reader.value()
            elif verb in ("update", "increment"):
                config["id"] = reader.value()
                config["data" if verb == "update" else "amounts"] = reader.value()
            else:
                while not reader.at(")"):
                    key_at = reader.pos
                    key = reader.name("`where`, `sort`, `limit` or `offset`")
                    if key not in LIST_KEYS:
                        raise reader.fail(
                            "a list takes `where`, `sort`, `limit` and `offset`", key_at
                        )
                    reader.expect(":")
                    config[LIST_KEYS[key]] = reader.value()
            reader.expect(")")
        else:
            if word not in blocks:
                known = ", ".join(f"`{word.split('.')[0]}.{v}(…)`" for v in VERBS[:3])
                raise reader.fail(
                    f"there is no step `{word}`: write a block, a statement such as `if` or `return`, or {known}",
                    at,
                )
            block, base = word, word.split(".")[-1]
            if reader.eat("("):
                config = reader.pairs(")")

        step = name if name is not None else _unique(base, self.names)
        if step in self.names:
            raise reader.fail(f"flow `{self.flow}` has two steps called `{step}`", at)
        self.names.add(step)
        self.nodes.append({"id": step, "data": {"block": block, "config": config}})

        previous = state["previous"]
        trigger = block.startswith("trigger.")
        if previous and not detached and not trigger:
            self.edges.append(self.edge(previous[0], previous[1], step))
        elif not previous and not detached and not trigger and state["closed"]:
            raise reader.fail(
                f"nothing comes after `{state['closed']}`: put this inside one of its branches, or begin it with `start`",
                at,
            )

        handles = blocks.get(block, ["next", "error"])
        # `if`, `each` and `while` carry their body straight after them.
        main = {"control.if": "true", "control.foreach": "each", "control.while": "body"}.get(block)
        if word in ("if", "each", "while"):
            reader.expect("{")
            # A brace that opens with an output name is the long form: `if x { true { … } }`.
            if self._outputs_follow(handles):
                self.outputs(step, block, handles)
            else:
                self.chain((step, main))
        elif reader.at("{") and _same_line(reader) == "{":
            reader.expect("{")
            self.outputs(step, block, handles)
        while reader.at("else") and _peek(reader, "else"):
            reader.pos += 4
            other = next((h for h in OTHERWISE if h in handles), "error")
            if reader.at("{"):
                reader.expect("{")
                self.chain((step, other))
            else:
                inner = {"previous": (step, other), "closed": None}
                self.statement(inner)
        follow = self.continuation(handles)
        state["previous"] = (step, follow) if follow else None
        state["closed"] = None if follow else step
        return step

    def _outputs_follow(self, handles: list[str]) -> bool:
        reader = self.reader
        reader.space()
        match = _PATH.match(reader.src, reader.pos)
        if not match or match.group() not in [*handles, "error"]:
            return False
        after = match.end()
        while reader.src[after : after + 1] in (" ", "\t", "\n"):
            after += 1
        return reader.src[after : after + 1] == "{"

    def outputs(self, step: str, block: str, handles: list[str]) -> None:
        reader = self.reader
        while not reader.eat("}"):
            handle = reader.name("an output")
            if handles != ["*"] and handle not in handles and handle != "error":
                raise reader.fail(
                    f"`{block}` has no `{handle}` output (it has {', '.join([*handles, 'error'])})"
                )
            reader.expect("{")
            self.chain((step, handle))


# ── writing ─────────────────────────────────────────────────────────────


def write_condition(node: Any, ref, *, inner: int = 0) -> str | None:
    """*node* as a sentence, or ``None`` when only the object form can say it."""

    def operand(v: Any) -> str | None:
        if isinstance(v, str):
            if v.startswith("$$"):
                return json.dumps(v[1:], ensure_ascii=False)
            if v.startswith("$"):
                return ref(v[1:])
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, list):
            items = [operand(item) for item in v]
            return None if None in items else "[" + ", ".join(items) + "]"
        return None if isinstance(v, dict) else json.dumps(v)

    if not isinstance(node, dict) or len(node) != 1:
        return None
    ((op, arg),) = node.items()
    if op in ("any", "all"):
        if not isinstance(arg, list) or len(arg) < 2:
            return None
        level = 1 if op == "any" else 2
        parts = [write_condition(item, ref, inner=level) for item in arg]
        if None in parts:
            return None
        text = (" or " if op == "any" else " and ").join(parts)
        return f"({text})" if inner >= level else text
    if op == "not":
        if isinstance(arg, dict) and list(arg) == ["empty"]:
            left = operand(arg["empty"])
            return None if left is None else f"{left} is not empty"
        text = write_condition(arg, ref, inner=3)
        return None if text is None else f"not {text}"
    if op in WRITTEN:
        if not isinstance(arg, list) or len(arg) != 2:
            return None
        left, right = operand(arg[0]), operand(arg[1])
        return None if left is None or right is None else f"{left} {WRITTEN[op]} {right}"
    if op in ("exists", "empty", "truthy"):
        left = operand(arg)
        if left is None:
            return None
        return left if op == "truthy" else f"{left} {'exists' if op == 'exists' else 'is empty'}"
    if op in SHORTHANDS:
        if arg is True:
            return op
        args = arg if isinstance(arg, list) else [arg]
        return f"{op}({', '.join(json.dumps(a, ensure_ascii=False) for a in args)})"
    return None


def step_ref(names: set[str]):
    """How a path is written inside a flow: ``steps.order.output.id`` is just ``order.id``."""

    def write(path: str) -> str | None:
        match = re.match(r"^steps\.(\w+)\.output(?:\.(.+))?$", path)
        if (
            match
            and match.group(1) in names
            and match.group(1) not in ROOTS
            and match.group(1) not in ("true", "false", "null")
        ):
            return match.group(1) + (f".{match.group(2)}" if match.group(2) else "")
        return path if path.split(".")[0] in ROOTS else None

    return write


def bare(text: str, ref) -> str | None:
    """A whole-string template as the bare path it names."""
    match = _TEMPLATE_PATH.match(text)
    return ref(match.group(1)) if match else None


def verb_head(block: str, config: dict[str, Any], value) -> str | None:
    """A step as a statement (``orders.get(…)``, ``return 201 order``), or ``None`` for the long form."""
    keys = set(config)
    if block.startswith("resource."):
        verb = block.split(".")[1]
        resource = config.get("resource")
        if (
            verb not in VERBS
            or not isinstance(resource, str)
            or not re.fullmatch(r"[A-Za-z_]\w*", resource)
        ):
            return None
        if verb in ("get", "delete") and keys == {"resource", "id"}:
            return f"{resource}.{verb}({value(config['id'])})"
        if verb == "create" and keys == {"resource", "data"}:
            return f"{resource}.create({value(config['data'])})"
        if verb == "update" and keys == {"resource", "id", "data"}:
            return f"{resource}.update({value(config['id'])}, {value(config['data'])})"
        if verb == "increment" and keys == {"resource", "id", "amounts"}:
            return f"{resource}.increment({value(config['id'])}, {value(config['amounts'])})"
        if verb == "list" and keys <= {"resource", *LIST_KEYS.values()}:
            args = [
                f"{word}: {value(config[key])}" for word, key in LIST_KEYS.items() if key in config
            ]
            return f"{resource}.list({', '.join(args)})"
        return None
    if block == "response.return" and keys <= {"status", "body"}:
        if "status" in keys and not isinstance(config["status"], int):
            return None
        parts = ["return"]
        if "status" in keys:
            parts.append(str(config["status"]))
        if "body" in keys:
            parts.append(value(config["body"]))
        return " ".join(parts)
    if block == "error.raise" and {"status", "message"} <= keys <= {"status", "message", "code"}:
        tail = f" code {value(config['code'])}" if "code" in keys else ""
        return f"fail {value(config['status'])} {value(config['message'])}{tail}"
    if block == "event.emit" and {"event"} <= keys <= {"event", "payload"}:
        if "payload" in keys and not isinstance(config["payload"], dict):
            return None
        return f"emit {value(config['event'])}" + (
            f" {value(config['payload'])}" if "payload" in keys else ""
        )
    if block == "control.set" and keys == {"values"} and isinstance(config["values"], dict):
        return f"set {value(config['values'])}"
    words = {
        "trigger.http": ("request", "path"),
        "trigger.event": ("event", "event"),
        "trigger.webhook": ("webhook", "hook"),
        "trigger.schedule": ("schedule", "cron"),
        "trigger.manual": ("manual", ""),
    }
    if block in words:
        word, key = words[block]
        if not keys:
            return f"on {word}"
        if keys == {key} and isinstance(config[key], str):
            return f"on {word} {value(config[key])}"
    return None


def auto_name(block: str, config: dict[str, Any], taken: set[str]) -> str:
    """The name the reader gives a step written without one."""
    if block.startswith("trigger."):
        base = "in"
    elif block.startswith("resource.") and isinstance(config.get("resource"), str):
        base = f"{block.split('.')[1]}_{config['resource']}"
    else:
        base = {
            "response.return": "return",
            "error.raise": "fail",
            "control.if": "if",
            "control.foreach": "each",
            "control.while": "while",
            "event.emit": "emit",
            "control.set": "set",
        }.get(block, block.split(".")[-1])
    return _unique(base, taken)
